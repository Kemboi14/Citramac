"""Intervention modules v4: withdrawal chart series/history, structured prescribing
with allergy hard stop, MAR orders (slots, unscheduled doses, PRN maximum),
restrictive-practice co-sign/debrief/end time, therapy sessions and labs result entry."""

import uuid
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Permission, Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import AllergyRecord, InsuranceCoverage, Patient
from apps.clinical_encounter.models import Encounter, Prescription, PrescriptionItem
from apps.dha_interop.models import NationalDrugIndex
from apps.ipd_ward.models import Admission, Bed, MedicationAdministration, Ward
from apps.tenancy.context import platform_admin_context

from . import interventions as iv
from .models import CosignRequest, OutcomeScore
from .test_records import RecordsTestCase


class ModulesTestCase(RecordsTestCase):
    def setUp(self):
        super().setUp()
        self.doctor, self.doctor_auth = self.user_with_role("Doctor", "Junior", "Doctor")
        self.clerk, self.clerk_auth = self.user_with_role(None, "Front", "Desk")

    def user_with_role(self, role_name, first, last):
        with platform_admin_context():
            user = User.objects.create_user(
                email=f"{first.lower()}-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name=first,
                last_name=last,
            )
            if role_name:
                role, _ = Role.objects.get_or_create(
                    organization=None, name=role_name, defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
                )
                user.roles.add(role)
        return user, {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(user)[0]}"}

    def as_(self, auth, name, body=None, *args):
        url = reverse(name, args=args or [self.pid])
        if body is None:
            return self.client.get(url, **auth)
        return self.client.post(url, body, format="json", **auth)

    def patient(self):
        return Patient.objects.get(pk=self.pid)

    def other_client(self):
        registered = self.register(
            allergy_status="NONE",
            full_name="Otieno Baraka Mwangi",
            sex="MALE",
            date_of_birth="1985-07-02",
        )
        self.assertEqual(registered.status_code, 201, registered.data)
        return registered.data["patient_id"]


class WithdrawalChartTests(ModulesTestCase):
    def assess(self, answers):
        return self.post("care-client-assessments", {"instrument": "CIWA", "answers": answers})

    def test_series_history_and_threshold_line_come_from_the_record_and_protocol(self):
        self.assess([1] * 10)
        self.assess([2] * 9 + [1])
        self.post("care-client-withdrawal", {"instrument": "CIWA", "reason": "CONFUSED"})
        with override_settings(WITHDRAWAL_PROTOCOL={"CIWA": {"prn_threshold": 8}}):
            scale = self.get("care-client-withdrawal").data["scales"][0]
        self.assertEqual([p["score"] for p in scale["series"]], [10, 19])
        self.assertEqual(scale["prnThreshold"], 8)
        self.assertIsNone(scale["severeThreshold"])
        self.assertEqual(scale["history"][0]["unable"], "Confused — possible delirium")
        self.assertIsNone(scale["history"][0]["score"])
        self.assertEqual([h["score"] for h in scale["history"][1:]], [19, 10])
        self.assertEqual(scale["history"][1]["by"], "Jane Njoroge")

    def test_no_protocol_means_no_threshold_line(self):
        self.assess([1] * 10)
        scale = self.get("care-client-withdrawal").data["scales"][0]
        self.assertIsNone(scale["prnThreshold"])

    def test_the_main_substance_drives_the_suggested_scale_and_is_reported(self):
        data = self.get("care-client-withdrawal").data
        self.assertIsNone(data["recommended"])
        self.assertEqual(data["substance"], "")
        self.draft()
        self.save(sections={"subs": {"kind": "OPIOIDS"}})
        data = self.get("care-client-withdrawal").data
        self.assertEqual(data["recommended"], "COWS")
        self.assertTrue(data["substance"])


class PrescribingOrderTests(ModulesTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.drug = NationalDrugIndex.objects.create(
                code="TEST-DRUG-1", generic_name="Testamine"
            )
            self.penicillin = NationalDrugIndex.objects.create(
                code="TEST-DRUG-2", generic_name="Penicillin V"
            )
            InsuranceCoverage.objects.create(
                organization=self.org,
                patient=self.patient(),
                scheme_type="SHA_SHIF",
                sha_verified=True,
                sha_premium_compliant=True,
            )

    def order(self, auth=None, **over):
        body = {"drug": self.drug.code, "dose": "5 mg", "route": "ORAL", "frequency": "BD", **over}
        return self.as_(auth or self.psych_auth, "care-prescribing", body)

    def test_the_route_list_is_a_served_value_set(self):
        served = self.client.get(
            reverse("care-valuesets") + "?ids=medication-route", **self.auth
        ).data
        codes = [c["code"] for c in served["medication-route"]["concepts"]]
        self.assertIn("ORAL", codes)

    def test_unknown_allergy_status_locks_prescribing(self):
        with platform_admin_context():
            Patient.objects.filter(pk=self.pid).update(allergy_status="UNKNOWN")
        self.assertTrue(self.as_(self.psych_auth, "care-prescribing").data["locked"])
        response = self.order()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Prescribing locked", str(response.data))

    # ── audit 2026-12-19: duplicate orders beyond this admission, by ingredient ──
    def test_an_outpatient_order_in_force_is_a_duplicate_until_stopped(self):
        placed = self.order()
        self.assertEqual(placed.status_code, 201, placed.data)
        with platform_admin_context():
            patient = self.patient()
            warnings = iv.duplicate_orders(patient, "testamine", self.drug)
            self.assertEqual(len(warnings), 1)
            self.assertIn("outpatient order", warnings[0])
            PrescriptionItem.objects.filter(drug=self.drug).update(status="stopped")
            self.assertEqual(iv.duplicate_orders(patient, "testamine", self.drug), [])

    def test_a_shared_ingredient_is_a_duplicate(self):
        from apps.pharmacy.models import ProductIngredient

        self.assertEqual(self.order().status_code, 201)
        with platform_admin_context():
            ingredient = NationalDrugIndex.objects.create(
                code="ING-TST", generic_name="testamine base", kind="INGREDIENT"
            )
            ProductIngredient.objects.create(
                organization=self.org, product=self.drug, ingredient=ingredient
            )
            warnings = iv.duplicate_orders(
                self.patient(), "testamine base", ingredient, {"ING-TST"}
            )
        self.assertEqual(len(warnings), 1)
        self.assertIn("same ingredient", warnings[0])

    def test_a_double_click_places_the_order_once(self):
        first = self.order(client_request_id="req-dbl-1")
        self.assertEqual(first.status_code, 201, first.data)
        again = self.order(client_request_id="req-dbl-1")
        self.assertEqual(again.status_code, 201, again.data)
        with platform_admin_context():
            self.assertEqual(
                PrescriptionItem.objects.filter(
                    prescription__client_request_id="req-dbl-1"
                ).count(),
                1,
            )

    def test_an_unconfirmed_or_declined_telephone_order_is_not_dispensed(self):
        from rest_framework.exceptions import ValidationError

        from apps.pharmacy import dispensing

        placed = self.order(order_type="TELEPHONE", authorised_by=str(self.doctor.pk))
        self.assertEqual(placed.status_code, 201, placed.data)
        with platform_admin_context():
            item = PrescriptionItem.objects.get(order_type="TELEPHONE")
            self.psych.is_superuser = True  # a dispenser, for this check only
            with self.assertRaises(ValidationError) as caught:
                dispensing.dispense(self.psych, item, None, 1)
        self.assertIn("confirmed", str(caught.exception.detail))

    def test_only_prescribers_place_orders_and_the_order_is_structured(self):
        state = self.as_(self.auth, "care-prescribing").data
        self.assertFalse(state["can_prescribe"])
        self.assertFalse(state["is_senior"])
        self.assertEqual(self.order(self.auth).status_code, 403)
        for over in (
            {"drug": "NOPE"},
            {"dose": ""},
            {"route": "EAR"},
            {"frequency": "hourly"},
            {"is_prn": True, "indication": "Agitation"},
            {"is_prn": True, "prn_max_per_24h": 2},
        ):
            self.assertEqual(self.order(**over).status_code, 400, over)
        placed = self.order(
            is_prn=True, prn_max_per_24h=2, indication="Acute agitation", frequency=""
        )
        self.assertEqual(placed.status_code, 201, placed.data)
        row = placed.data["orders"][0]
        self.assertEqual(
            (row["route"], row["is_prn"], row["prn_max_per_24h"], row["prescribed_by"]),
            ("Oral", True, 2, "Dr Senior"),
        )

    def test_warnings_must_be_acknowledged(self):
        with platform_admin_context():
            Patient.objects.filter(pk=self.pid).update(allergy_status="ACTIVE_ALLERGIES")
            AllergyRecord.objects.create(
                organization=self.org,
                patient=self.patient(),
                substance="Testamine",
                allergy_type="INTOLERANCE",
            )
        self.assertEqual(self.order().status_code, 400)
        placed = self.order(acknowledged_warnings=True)
        self.assertEqual(placed.status_code, 201, placed.data)
        self.assertEqual(placed.data["orders"][0]["findings"][0]["level"], "WARN")

    def test_a_true_allergy_hard_stops_and_an_override_by_a_junior_requests_cosign(self):
        with platform_admin_context():
            Patient.objects.filter(pk=self.pid).update(allergy_status="ACTIVE_ALLERGIES")
            AllergyRecord.objects.create(
                organization=self.org,
                patient=self.patient(),
                substance="Penicillin",
                verification_status="CONFIRMED",
            )
        body = {"drug": self.penicillin.code, "acknowledged_warnings": True}
        self.assertEqual(self.order(self.doctor_auth, **body).status_code, 400)
        placed = self.order(
            self.doctor_auth, override_reason="Desensitised under supervision", **body
        )
        self.assertEqual(placed.status_code, 201, placed.data)
        self.assertEqual(
            placed.data["orders"][0]["allergy_override_reason"], "Desensitised under supervision"
        )
        with platform_admin_context():
            item = PrescriptionItem.objects.get(pk=placed.data["orders"][0]["id"])
            self.assertFalse(item.allergy_check_passed)
            cosign = CosignRequest.objects.get(
                subject_type="PrescriptionItem", subject_id=str(item.pk)
            )
        self.assertEqual(cosign.kind, "PRESCRIBING_OVERRIDE")
        senior = self.order(override_reason="Senior decision, documented", **body)
        self.assertEqual(senior.status_code, 201)
        with platform_admin_context():
            self.assertEqual(CosignRequest.objects.filter(kind="PRESCRIBING_OVERRIDE").count(), 1)

    def phone_order(self, auth, **over):
        over.setdefault("authorised_by", str(self.psych.pk))
        return self.order(auth, order_type="TELEPHONE", **over)

    def confirm(self, auth, item_id):
        return self.client.post(
            reverse("care-prescription-cosign", args=[item_id]), format="json", **auth
        )

    def test_order_types_are_a_served_value_set(self):
        served = self.client.get(
            reverse("care-valuesets") + "?ids=medication-order-type", **self.auth
        ).data
        codes = [c["code"] for c in served["medication-order-type"]["concepts"]]
        self.assertEqual(codes, ["PRESCRIPTION", "PRN", "TELEPHONE"])
        self.assertEqual(self.order(order_type="VERBAL").status_code, 400)

    def test_a_telephone_order_is_confirmed_only_by_a_senior_who_did_not_place_it(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        placed = self.phone_order(self.auth)
        self.assertEqual(placed.status_code, 201, placed.data)
        row = placed.data["orders"][0]
        self.assertEqual(row["confirmation"]["state"], "AWAITING")
        self.assertFalse(row["can_confirm"])
        # Not the nurse who placed it, and not a clinician without co-sign rights.
        self.assertEqual(self.confirm(self.auth, row["id"]).status_code, 403)
        self.assertEqual(self.confirm(self.doctor_auth, row["id"]).status_code, 403)
        with platform_admin_context():
            self.assertIsNone(PrescriptionItem.objects.get(pk=row["id"]).cosigned_at)

        self.assertTrue(
            self.as_(self.psych_auth, "care-prescribing").data["orders"][0]["can_confirm"]
        )
        confirmed = self.confirm(self.psych_auth, row["id"])
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.assertEqual(confirmed.data["orders"][0]["confirmation"]["state"], "CONFIRMED")
        with platform_admin_context():
            request = CosignRequest.objects.get(subject_id=row["id"])
            self.assertEqual(request.status, "SIGNED")
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    object_id=row["id"], field_diff__order_confirmation="confirmed"
                ).exists()
            )

    def test_a_telephone_order_names_its_prescriber_and_only_they_confirm_it(self):
        state = self.as_(self.auth, "care-prescribing").data
        self.assertIn(str(self.psych.pk), [p["id"] for p in state["prescribers"]])
        self.assertEqual(self.phone_order(self.auth, authorised_by="").status_code, 400)
        # Not a non-prescriber, and not yourself.
        self.assertEqual(
            self.phone_order(self.auth, authorised_by=str(self.clerk.pk)).status_code, 400
        )
        other, other_auth = self.user_with_role("Psychiatrist", "Other", "Senior")
        placed = self.phone_order(self.auth, authorised_by=str(other.pk))
        self.assertEqual(placed.status_code, 201, placed.data)
        row = placed.data["orders"][0]
        self.assertEqual(row["authorised_by"], "Other Senior")
        # Dr Senior is a senior clinician but did not give this order.
        self.assertEqual(self.confirm(self.psych_auth, row["id"]).status_code, 403)
        # It waits in the named prescriber's "Needs my decision", not every senior's.
        kinds = lambda auth: [  # noqa: E731
            i.get("kind")
            for i in self.client.get(reverse("care-decisions"), **auth).data["results"]
        ]
        self.assertNotIn("TELEPHONE_ORDER", kinds(self.psych_auth))
        self.assertIn("TELEPHONE_ORDER", kinds(other_auth))
        self.assertEqual(self.confirm(other_auth, row["id"]).status_code, 200)

    def test_a_telephone_order_placed_before_prescribers_were_named_goes_to_a_senior(self):
        row = self.phone_order(self.auth).data["orders"][0]
        with platform_admin_context():
            PrescriptionItem.objects.filter(pk=row["id"]).update(authorised_by=None)
        self.assertEqual(self.confirm(self.psych_auth, row["id"]).status_code, 200)

    def test_signing_the_request_in_the_inbox_confirms_and_declining_stops_the_order(self):
        first = self.phone_order(self.auth).data["orders"][0]["id"]
        # The second is a duplicate of the first: its warning is acknowledged.
        second = self.phone_order(self.auth, acknowledged_warnings=True).data["orders"][0]["id"]
        with platform_admin_context():
            # Two identical orders are two requests, one per order.
            requests = {
                r.subject_id: r for r in CosignRequest.objects.filter(kind="TELEPHONE_ORDER")
            }
        self.assertEqual(set(requests), {first, second})

        signed = self.client.post(
            reverse("care-cosign-decide", args=[requests[first].pk]),
            {"action": "SIGN"},
            format="json",
            **self.psych_auth,
        )
        self.assertEqual(signed.status_code, 200, signed.data)
        declined = self.client.post(
            reverse("care-cosign-decide", args=[requests[second].pk]),
            {"action": "DECLINE", "note": "Dose too high for this client"},
            format="json",
            **self.psych_auth,
        )
        self.assertEqual(declined.status_code, 200, declined.data)

        orders = {o["id"]: o for o in self.as_(self.auth, "care-prescribing").data["orders"]}
        self.assertEqual(orders[first]["confirmation"]["state"], "CONFIRMED")
        self.assertEqual(
            orders[second]["confirmation"],
            {"state": "DECLINED", "reason": "Dose too high for this client"},
        )
        # Declined is stopped (audit 2026-12-19): off the MAR, pharmacy and FHIR.
        self.assertEqual(orders[second]["status"], "stopped")
        self.assertEqual(orders[first]["status"], "active")
        with platform_admin_context():
            from apps.dha_interop.fhir_mapper import medication_request_status

            self.assertEqual(
                medication_request_status(PrescriptionItem.objects.get(pk=second)), "cancelled"
            )
        refused = self.confirm(self.psych_auth, second)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("declined", str(refused.data))

    def test_a_prn_order_always_gets_the_prn_checks(self):
        response = self.order(self.auth, order_type="PRN", frequency="BD")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("prn_max_per_24h", response.data)
        placed = self.order(
            self.auth,
            order_type="PRN",
            frequency="",
            prn_max_per_24h=2,
            indication="Acute agitation",
        )
        self.assertEqual(placed.status_code, 201, placed.data)
        self.assertTrue(placed.data["orders"][0]["is_prn"])

    def test_payment_never_blocks_the_order_and_the_panel_says_how_it_is_paid(self):
        # Owner decision 2026-11-30: the pharmacy checks payment when it dispenses.
        with platform_admin_context():
            InsuranceCoverage.objects.filter(patient_id=self.pid).delete()
        placed = self.order()
        self.assertEqual(placed.status_code, 201, placed.data)
        self.assertEqual(placed.data["payment"]["basis"], "SELF_PAY")
        self.assertFalse(placed.data["orders"][0]["payment"]["cleared"])


class MarOrderTests(ModulesTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            patient = self.patient()
            ward = Ward.objects.create(organization=self.org, name="Ward")
            bed = Bed.objects.create(
                organization=self.org, ward=ward, bed_number="1", status="OCCUPIED"
            )
            encounter = Encounter.objects.create(
                organization=self.org, patient=patient, opened_by=self.nurse
            )
            self.admission = Admission.objects.create(
                organization=self.org,
                patient=patient,
                bed=bed,
                admitted_by=self.nurse,
                encounter=encounter,
                admitted_at=timezone.now() - timedelta(days=3),
            )
            drug = NationalDrugIndex.objects.create(code="TEST-DRUG-3", generic_name="Calmazine")
            # Placed two days ago, so today's and yesterday's dose times are all after it.
            rx = Prescription.objects.create(
                organization=self.org,
                encounter=encounter,
                prescribed_by=self.psych,
                prescribed_at=timezone.now() - timedelta(days=2),
            )
            self.regular = PrescriptionItem.objects.create(
                organization=self.org,
                prescription=rx,
                drug=drug,
                dose="10 mg",
                route="Oral",
                frequency="QDS",
            )
            self.prn = PrescriptionItem.objects.create(
                organization=self.org,
                prescription=rx,
                drug=drug,
                dose="5 mg",
                route="Oral",
                is_prn=True,
                prn_max_per_24h=1,
                indication="Agitation",
                controlled_drug=True,
            )

    def give(self, item, **body):
        return self.post(
            "care-mar-order-administer", {"outcome": "ADMINISTERED", **body}, self.pid, item.pk
        )

    def order_row(self, data, item):
        return next(o for o in data["orders"] if o["id"] == str(item.pk))

    def test_regular_orders_show_todays_dose_times_and_a_slot_dose_is_charted_on_it(self):
        row = self.order_row(self.get("care-mar").data, self.regular)
        # Today's four QDS times, plus any of yesterday's still inside 24 h.
        self.assertTrue(set(iv.slot_times(self.regular)) <= {s["time"] for s in row["slots"]})
        self.assertTrue(all(s["entry"] is None for s in row["slots"]))
        first = row["slots"][0]["time"]
        done = self.give(self.regular, slot=first.isoformat())
        self.assertEqual(done.status_code, 201, done.data)
        slot = self.order_row(done.data, self.regular)["slots"][0]
        self.assertEqual(slot["state"], "given")
        self.assertEqual(
            self.give(self.regular, slot=first.isoformat()).status_code, 400
        )  # already recorded
        odd = (first + timedelta(minutes=7)).isoformat()
        self.assertEqual(self.give(self.regular, slot=odd).status_code, 400)

    def test_an_unscheduled_dose_is_charted_now(self):
        done = self.give(self.regular)
        self.assertEqual(done.status_code, 201, done.data)
        with platform_admin_context():
            entry = MedicationAdministration.objects.get(prescription_item=self.regular)
        self.assertEqual(entry.status, "ADMINISTERED")
        self.assertLess(abs((entry.scheduled_time - timezone.now()).total_seconds()), 60)

    def test_prn_maximum_per_24h_needs_an_override_reason_once_reached(self):
        self.assertEqual(
            self.give(self.prn, prn_indication="Agitation").status_code, 400
        )  # controlled: witness
        first = self.give(self.prn, prn_indication="Agitation", witness=str(self.psych.pk))
        self.assertEqual(first.status_code, 201, first.data)
        row = self.order_row(first.data, self.prn)
        self.assertEqual((row["given_24h"], row["at_max"]), (1, True))
        blocked = self.give(self.prn, prn_indication="Agitation", witness=str(self.psych.pk))
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("override_reason", blocked.data)
        over = self.give(
            self.prn,
            prn_indication="Agitation",
            witness=str(self.psych.pk),
            override_reason="Prescriber consulted by phone",
        )
        self.assertEqual(over.status_code, 201, over.data)
        self.assertTrue(any(e["prn_max_override_reason"] for e in over.data["entries"]))

    def test_the_prescriber_sees_prn_doses_given_with_reason_and_effect(self):
        self.give(self.regular)
        self.give(self.prn, prn_indication="Pacing, distressed", witness=str(self.psych.pk))
        rows = self.get("care-prescribing").data["prn_given"]
        self.assertEqual(len(rows), 1)  # the regular dose is not a PRN dose
        row = rows[0]
        self.assertEqual(
            (row["drug"], row["dose"], row["reason"], row["effect"]),
            ("Calmazine", "5 mg", "Pacing, distressed", ""),
        )
        self.assertEqual(row["order"], str(self.prn.pk))
        self.assertTrue(row["given_by"])

    # ── audit 2026-12-19: doses charted twice through the unscheduled route ──
    def _item(self, **over):
        with platform_admin_context():
            return PrescriptionItem.objects.create(
                organization=self.org,
                prescription=self.regular.prescription,
                drug=self.regular.drug,
                dose="2 mg",
                route="IM",
                **over,
            )

    def test_a_stat_dose_is_given_once(self):
        stat = self._item(frequency="Stat (once)")
        self.assertEqual(self.give(stat).status_code, 201)
        again = self.give(stat)
        self.assertEqual(again.status_code, 400)
        self.assertIn("new order", str(again.data))

    def test_a_depot_is_not_given_twice_within_24_hours(self):
        depot = self._item(frequency="Every 4 weeks", first_due_on=timezone.localdate())
        self.assertEqual(self.give(depot).status_code, 201)
        again = self.give(depot)
        self.assertEqual(again.status_code, 400)
        self.assertIn("already given", str(again.data))

    def test_an_early_regular_dose_needs_a_reason(self):
        self.assertEqual(self.give(self.regular).status_code, 201)
        early = self.give(self.regular)
        self.assertEqual(early.status_code, 400)
        self.assertIn("early_reason", early.data)
        given = self.give(self.regular, early_reason="Vomited the last dose; prescriber agreed")
        self.assertEqual(given.status_code, 201, given.data)
        self.assertTrue(any(e["early_dose_reason"] for e in given.data["entries"]))

    def test_a_round_dose_after_an_unscheduled_one_needs_a_reason(self):
        with platform_admin_context():
            MedicationAdministration.objects.create(
                organization=self.org,
                admission=self.admission,
                prescription_item=self.regular,
                scheduled_time=timezone.now() - timedelta(minutes=30, seconds=13),
                administered_at=timezone.now() - timedelta(minutes=30),
                status="ADMINISTERED",
            )
        slot = self.order_row(self.get("care-mar").data, self.regular)["slots"]
        due = [s for s in slot if s["state"] != "given"][0]["time"]
        blocked = self.give(self.regular, slot=due.isoformat())
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("early_reason", blocked.data)

    def test_consecutive_round_doses_need_no_reason(self):
        row = self.order_row(self.get("care-mar").data, self.regular)
        times = [s["time"] for s in row["slots"]][:2]
        for t in times:
            done = self.give(self.regular, slot=t.isoformat())
            self.assertEqual(done.status_code, 201, done.data)

    def test_the_shortest_gap_wraps_midnight(self):
        self.assertEqual(iv.shortest_dose_gap(self.regular), timedelta(hours=4))  # QDS 18→22
        self.assertEqual(iv.shortest_dose_gap(self._item(frequency="BD")), timedelta(hours=12))
        self.assertEqual(
            iv.shortest_dose_gap(self._item(frequency="Once daily")), timedelta(hours=24)
        )
        self.assertIsNone(iv.shortest_dose_gap(self.prn))

    def test_an_uncharted_due_dose_is_on_the_attention_list(self):
        from . import attention

        # Placed two days ago and never charted: the last 24 h of QDS times
        # include some already past.
        with platform_admin_context():
            items = attention.patient_items(Patient.objects.get(pk=self.pid))
        keys = {i["key"] for i in items}
        self.assertTrue(any(k.startswith(f"mar:slot:{self.regular.pk}:") for k in keys), keys)

    def test_a_dose_time_past_24_hours_with_nothing_charted_is_kept_as_missed(self):
        with platform_admin_context():
            written = iv.record_missed_doses()
            missed = MedicationAdministration.objects.filter(
                prescription_item=self.regular, status="MISSED"
            )
            self.assertEqual(written, missed.count())
            self.assertTrue(missed.exists())  # placed two days ago: yesterday's QDS times
            self.assertTrue(all(m.notes == iv.MISSED_NOTE for m in missed))
            self.assertFalse(
                MedicationAdministration.objects.filter(prescription_item=self.prn).exists()
            )
            self.assertEqual(iv.record_missed_doses(), 0)  # nothing written twice

    # ── audit 2026-12-23: late-charted doses, the sweep and the legacy route ──
    def test_a_missed_dose_charted_late_after_a_given_round_needs_a_reason(self):
        with platform_admin_context():
            iv.record_missed_doses()
            missed = (
                MedicationAdministration.objects.filter(
                    prescription_item=self.regular, status="MISSED"
                )
                .order_by("-scheduled_time")
                .first()
            )
        self.assertIsNotNone(missed)
        round_time = self.order_row(self.get("care-mar").data, self.regular)["slots"][0]["time"]
        self.assertEqual(self.give(self.regular, slot=round_time.isoformat()).status_code, 201)
        # The missed dose is a round time, but charting it now is a second dose.
        blocked = self.give(self.regular, slot=missed.scheduled_time.isoformat())
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("early_reason", blocked.data)
        given = self.give(
            self.regular,
            slot=missed.scheduled_time.isoformat(),
            early_reason="Found not given; prescriber agreed",
        )
        self.assertEqual(given.status_code, 201, given.data)

    def test_an_older_round_charted_after_a_later_one_needs_a_reason(self):
        times = [
            s["time"] for s in self.order_row(self.get("care-mar").data, self.regular)["slots"]
        ]
        self.assertEqual(self.give(self.regular, slot=times[1].isoformat()).status_code, 201)
        blocked = self.give(self.regular, slot=times[0].isoformat())
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("early_reason", blocked.data)

    def test_the_missed_sweep_skips_prn_depot_and_stopped_orders_and_keeps_notes(self):
        depot = self._item(frequency="Every 4 weeks", first_due_on=timezone.localdate())
        stopped = self._item(frequency="BD")
        old = timezone.now() - timedelta(hours=30)
        with platform_admin_context():
            PrescriptionItem.objects.filter(pk=stopped.pk).update(status="stopped")

            def row(item, notes=""):
                return MedicationAdministration.objects.create(
                    organization=self.org,
                    admission=self.admission,
                    prescription_item=item,
                    scheduled_time=old,
                    is_prn=item.is_prn,
                    notes=notes,
                )

            prn, dep, stop = row(self.prn), row(depot), row(stopped)
            regular = row(self.regular, notes="Client at court")
            iv.record_missed_doses()
            for entry in (prn, dep, stop):
                entry.refresh_from_db()
                self.assertEqual(entry.status, "SCHEDULED")
            regular.refresh_from_db()
        self.assertEqual(regular.status, "MISSED")
        self.assertEqual(regular.notes, "Client at court\n" + iv.MISSED_NOTE)

    def test_the_legacy_mar_route_refuses_a_stopped_order(self):
        with platform_admin_context():
            PrescriptionItem.objects.filter(pk=self.regular.pk).update(status="stopped")
        made = self.client.post(
            reverse("ipd-mar-list"),
            {
                "admission": str(self.admission.pk),
                "prescription_item": str(self.regular.pk),
                "scheduled_time": iv.open_slot_times(self.regular)[0].isoformat(),
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(made.status_code, 400)
        self.assertIn("stopped", str(made.data))

    def test_the_legacy_mar_list_shows_an_early_dose_reason(self):
        self.assertEqual(self.give(self.regular).status_code, 201)
        self.assertEqual(self.give(self.regular, early_reason="Prescriber agreed").status_code, 201)
        listed = self.client.get(
            reverse("ipd-mar-list"), {"admission": str(self.admission.pk)}, **self.auth
        )
        self.assertEqual(listed.status_code, 200)
        reasons = [e["early_dose_reason"] for e in listed.data["results"]]
        self.assertIn("Prescriber agreed", reasons)

    def test_recording_a_dose_locks_the_order_before_the_dose_row(self):
        # The same lock order as administer_order, so the two can't deadlock.
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with platform_admin_context():
            entry = MedicationAdministration.objects.create(
                organization=self.org,
                admission=self.admission,
                prescription_item=self.regular,
                scheduled_time=timezone.now(),
            )
            with CaptureQueriesContext(connection) as queries:
                iv.record_administration(entry, self.nurse, "REFUSED", notes="Declined")
        locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
        self.assertGreaterEqual(len(locks), 2, locks)
        self.assertIn(PrescriptionItem._meta.db_table, locks[0].split("FROM")[1].split()[0])
        self.assertIn(MedicationAdministration._meta.db_table, locks[1].split("FROM")[1].split()[0])

    def test_an_order_for_another_client_is_not_found(self):
        other = self.other_client()
        response = self.client.post(
            reverse("care-mar-order-administer", args=[other, self.regular.pk]),
            {"outcome": "ADMINISTERED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)  # the other client is not admitted

    # ── audit 2026-12-07 ──
    def test_a_dose_missed_before_midnight_stays_chartable_after_it(self):
        from datetime import time

        from . import facility_time

        today = facility_time.local_date()
        yesterday_22 = facility_time.combine_local(today - timedelta(days=1), time(22, 0))
        just_after_midnight = facility_time.combine_local(today, time(0, 30))
        slots = iv.open_slot_times(self.regular, now=just_after_midnight)
        self.assertIn(yesterday_22, slots)  # QDS 22:00, not recorded yesterday
        # A day later it has left the MAR (older than 24 h).
        late_tonight = facility_time.combine_local(today, time(23, 0))
        self.assertNotIn(yesterday_22, iv.open_slot_times(self.regular, now=late_tonight))

    def test_no_dose_time_is_offered_from_before_the_order_was_placed(self):
        from datetime import time

        from . import facility_time

        today = facility_time.local_date()
        placed = facility_time.combine_local(today, time(15, 0))
        rx = self.regular.prescription
        rx.prescribed_at = placed
        with platform_admin_context():
            rx.save(update_fields=["prescribed_at"])
        late_tonight = facility_time.combine_local(today, time(23, 0))
        slots = iv.open_slot_times(self.regular, now=late_tonight)
        self.assertTrue(slots)
        self.assertTrue(all(t >= placed for t in slots))

    def test_the_legacy_mar_route_refuses_a_dose_with_no_order(self):
        made = self.client.post(
            reverse("ipd-mar-list"),
            {"admission": str(self.admission.pk), "scheduled_time": timezone.now().isoformat()},
            format="json",
            **self.auth,
        )
        self.assertEqual(made.status_code, 400)
        self.assertIn("prescription_item", made.data)

    def test_the_legacy_mar_route_cannot_skip_the_witness_or_prn_checks(self):
        made = self.client.post(
            reverse("ipd-mar-list"),
            {
                "admission": str(self.admission.pk),
                "prescription_item": str(self.prn.pk),
                "scheduled_time": timezone.now().isoformat(),
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(made.status_code, 201, made.data)
        given = self.client.post(
            reverse("ipd-mar-administer", args=[made.data["id"]]),
            {"status": "ADMINISTERED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(given.status_code, 400)  # controlled drug: witness required
        with platform_admin_context():
            entry = MedicationAdministration.objects.get(pk=made.data["id"])
        self.assertEqual(
            (entry.status, entry.controlled_drug, entry.is_prn), ("SCHEDULED", True, True)
        )

    def test_the_legacy_mar_route_takes_each_dose_time_once_and_only_dose_times(self):
        slot = iv.open_slot_times(self.regular)[0]

        def post(when):
            return self.client.post(
                reverse("ipd-mar-list"),
                {
                    "admission": str(self.admission.pk),
                    "prescription_item": str(self.regular.pk),
                    "scheduled_time": when.isoformat(),
                },
                format="json",
                **self.auth,
            )

        self.assertEqual(post(slot).status_code, 201)
        self.assertEqual(post(slot).status_code, 400)  # a double click
        self.assertEqual(post(slot + timedelta(minutes=7)).status_code, 400)

    def test_the_legacy_mar_route_refuses_another_clients_order(self):
        other_id = self.other_client()
        with platform_admin_context():
            other = Patient.objects.get(pk=other_id)
            enc = Encounter.objects.create(
                organization=self.org, patient=other, opened_by=self.nurse
            )
            rx = Prescription.objects.create(
                organization=self.org, encounter=enc, prescribed_by=self.psych
            )
            theirs = PrescriptionItem.objects.create(
                organization=self.org,
                prescription=rx,
                drug=self.regular.drug,
                dose="1 mg",
                route="Oral",
                frequency="BD",
            )
        made = self.client.post(
            reverse("ipd-mar-list"),
            {
                "admission": str(self.admission.pk),
                "prescription_item": str(theirs.pk),
                "scheduled_time": timezone.now().isoformat(),
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(made.status_code, 400)

    def test_an_unconfirmed_telephone_order_is_not_given_through_either_route(self):
        with platform_admin_context():
            PrescriptionItem.objects.filter(pk=self.regular.pk).update(order_type="TELEPHONE")
            entry = MedicationAdministration.objects.create(
                organization=self.org,
                admission=self.admission,
                prescription_item=self.regular,
                scheduled_time=timezone.now(),
            )
        self.assertEqual(self.give(self.regular).status_code, 400)
        legacy = self.client.post(
            reverse("ipd-mar-administer", args=[entry.pk]),
            {"status": "ADMINISTERED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(legacy.status_code, 400)
        self.assertIn("confirmed", str(legacy.data))

    def test_an_allergy_recorded_after_the_order_needs_a_reason_to_give_it(self):
        self.assertEqual(
            self.order_row(self.get("care-mar").data, self.regular)["allergy_alerts"], []
        )
        with platform_admin_context():
            AllergyRecord.objects.create(
                organization=self.org,
                patient=self.patient(),
                substance="Calmazine",
                allergy_type="ALLERGY",
            )
        row = self.order_row(self.get("care-mar").data, self.regular)
        self.assertEqual(len(row["allergy_alerts"]), 1)
        refused = self.give(self.regular)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("allergy_override_reason", refused.data)
        given = self.give(
            self.regular, allergy_override_reason="Prescriber reviewed: not a true allergy"
        )
        self.assertEqual(given.status_code, 201, given.data)
        with platform_admin_context():
            entry = MedicationAdministration.objects.get(prescription_item=self.regular)
        self.assertTrue(entry.allergy_override_reason)

    def test_the_prn_maximum_counts_doses_given_under_the_order_it_replaced(self):
        first = self.give(self.prn, prn_indication="Agitation", witness=str(self.psych.pk))
        self.assertEqual(first.status_code, 201, first.data)
        with platform_admin_context():
            replacement = PrescriptionItem.objects.create(
                organization=self.org,
                prescription=self.prn.prescription,
                drug=self.prn.drug,
                dose="2.5 mg",
                route="Oral",
                is_prn=True,
                prn_max_per_24h=1,
                indication="Agitation",
                replaces=self.prn,
            )
            self.assertEqual(iv.prn_given_24h(replacement), 1)


class RestrictivePracticeV4Tests(ModulesTestCase):
    def body(self, **over):
        return {
            "kind": "RESTRAINT",
            "de_escalation": ["Verbal de-escalation"],
            "authorised_by": str(self.psych.pk),
            "start_at": (timezone.now() - timedelta(minutes=30)).isoformat(),
            "injury_check": "NONE",
            **over,
        }

    def test_authorisers_are_served_with_their_seniority(self):
        listed = {a["name"]: a["senior"] for a in self.get("care-restrictive").data["authorisers"]}
        self.assertEqual(listed, {"Dr Senior": True, "Junior Doctor": False})
        self.assertEqual(
            self.post("care-restrictive", self.body(authorised_by=str(self.clerk.pk))).status_code,
            400,
        )

    def test_a_non_senior_authoriser_raises_a_cosign_request(self):
        senior = self.post("care-restrictive", self.body())
        self.assertIsNone(senior.data["cosign_status"])
        junior = self.post("care-restrictive", self.body(authorised_by=str(self.doctor.pk)))
        self.assertEqual(junior.status_code, 201, junior.data)
        self.assertEqual(junior.data["cosign_status"], "REQUESTED")

    def test_client_debrief_can_be_done_at_creation(self):
        self.assertEqual(
            self.post("care-restrictive", self.body(client_debrief="MAYBE")).status_code, 400
        )
        self.assertIsNone(
            self.post("care-restrictive", self.body(client_debrief="PENDING")).data[
                "client_debrief_at"
            ]
        )
        self.assertIsNotNone(
            self.post("care-restrictive", self.body(client_debrief="DONE")).data[
                "client_debrief_at"
            ]
        )

    def test_the_recorded_end_time_is_kept_and_checked(self):
        eid = self.post("care-restrictive", self.body()).data["id"]
        future = (timezone.now() + timedelta(hours=1)).isoformat()
        self.assertEqual(
            self.post("care-restrictive-end", {"end_at": future}, eid).status_code, 400
        )
        before = (timezone.now() - timedelta(hours=2)).isoformat()
        self.assertEqual(
            self.post("care-restrictive-end", {"end_at": before}, eid).status_code, 400
        )
        end = timezone.now() - timedelta(minutes=10)
        ended = self.post("care-restrictive-end", {"end_at": end.isoformat()}, eid)
        self.assertEqual(ended.status_code, 200, ended.data)
        self.assertLess(abs((ended.data["end_at"] - end).total_seconds()), 1)


class TherapyV4Tests(ModulesTestCase):
    def setUp(self):
        super().setUp()
        self.make_therapist()

    def start(self, auth=None, **over):
        return self.as_(
            auth or self.auth,
            "care-client-therapy",
            {
                "modality": "INDIVIDUAL",
                "planned_sessions": 8,
                "frequency": "Weekly",
                "trauma_phase": 1,
                "consent_to_record": True,
                "under_supervision": True,
                **over,
            },
        )

    def session(self, eid, auth=None, **body):
        return self.as_(
            auth or self.auth,
            "care-client-therapy-session",
            {"episode": eid, "session_notes": "Grounding", **body},
        )

    def test_contract_fields_sessions_and_measure_are_kept_in_one_store(self):
        eid = self.start().data["id"]
        self.post("care-therapy-confidentiality", {}, eid)
        self.assertEqual(self.session(eid, session_notes=" ").status_code, 400)
        score = self.post(
            "care-client-assessments",
            {"instrument": "GAD7", "answers": [1] * 7, "context": "THERAPY"},
        ).data
        self.assertEqual(
            self.session(eid, homework="Breathing practice", score_id=score["id"]).status_code, 201
        )
        self.session(eid, process_notes="Restricted reflection")
        data = self.get("care-client-therapy").data
        episode = data["results"][0]
        self.assertEqual(
            (
                episode["frequency"],
                episode["trauma_phase"],
                episode["consent_to_record"],
                episode["under_supervision"],
            ),
            ("Weekly", 1, True, True),
        )
        first, second = episode["sessions"]
        self.assertEqual(
            (first["n"], first["homework"], first["measure"]["total"]), (1, "Breathing practice", 7)
        )
        self.assertEqual(second["process_notes"], "Restricted reflection")
        self.assertTrue(data["can_view_process_notes"])
        with platform_admin_context():
            self.assertEqual(
                OutcomeScore.objects.filter(patient_id=self.pid, instrument="GAD7").count(), 1
            )

    def test_process_notes_are_hidden_from_and_refused_for_roles_without_restricted_access(self):
        eid = self.start().data["id"]
        self.post("care-therapy-confidentiality", {}, eid)
        self.session(eid, process_notes="Restricted reflection")
        with platform_admin_context():
            # A clinician who records care, without restricted-content access or the
            # deliver permission (Front Desk no longer opens the record, 2026-12-03).
            role = Role.objects.create(organization=self.org, name="Care only")
            role.permissions.add(Permission.objects.get(codename="clinical.care.record"))
            self.clerk.roles.add(role)
        data = self.as_(self.clerk_auth, "care-client-therapy").data
        self.assertFalse(data["can_view_process_notes"])
        row = data["results"][0]["sessions"][0]
        self.assertNotIn("process_notes", row)
        self.assertTrue(row["has_process_notes"])
        self.assertEqual(self.session(eid, self.clerk_auth, process_notes="x").status_code, 403)

    def test_a_score_or_care_plan_action_from_another_client_is_refused(self):
        other = self.other_client()
        foreign = self.as_(
            self.auth, "care-client-assessments", {"instrument": "GAD7", "answers": [0] * 7}, other
        ).data
        eid = self.start().data["id"]
        self.post("care-therapy-confidentiality", {}, eid)
        self.assertEqual(self.session(eid, score_id=foreign["id"]).status_code, 400)
        self.assertEqual(self.start(activity=str(uuid.uuid4())).status_code, 400)


class TherapyPlannedSessionsSyncTests(ModulesTestCase):
    """The care plan's session count is the one number: a course of therapy
    takes it when it starts, and changing it in either place changes both."""

    def setUp(self):
        super().setUp()
        self.make_therapist()
        from . import services
        from .models import CarePlan

        with platform_admin_context():
            patient = self.patient()
            episode = services.get_or_open_episode(patient, self.nurse)
            plan, _ = CarePlan.objects.get_or_create(
                episode=episode, defaults={"organization": self.org, "patient": patient}
            )
            self.activity = plan.activities.create(
                organization=self.org,
                action_key="therapy",
                module="THERAPY",
                title="Psychological therapy",
                decision="ACCEPTED",
                status="ACTIVE",
                planned_sessions=8,
            )

    def start(self, **over):
        return self.as_(self.auth, "care-client-therapy", {**over})

    def refresh(self):
        with platform_admin_context():
            self.activity.refresh_from_db()
        return self.activity

    def test_a_new_course_takes_the_care_plan_count_and_links_the_action(self):
        response = self.start()
        self.assertEqual(response.status_code, 201, response.data)
        episode = self.get("care-client-therapy").data["results"][0]
        self.assertEqual(episode["planned_sessions"], 8)
        self.assertEqual(episode["activity"], str(self.activity.pk))
        option = next(
            o
            for o in self.get("care-client-therapy").data["link_options"]
            if o["id"] == str(self.activity.pk)
        )
        self.assertEqual(option["planned_sessions"], 8)

    def test_the_course_type_is_set_by_where_therapy_is_delivered(self):
        self.assertEqual(self.start(modality="CBT").status_code, 400)
        self.assertEqual(self.start().status_code, 201)
        with platform_admin_context():
            self.activity.action_key = "family"
            self.activity.save(update_fields=["action_key"])
        self.assertEqual(self.start(activity=str(self.activity.pk)).status_code, 201)
        types = sorted(e["modality"] for e in self.get("care-client-therapy").data["results"])
        self.assertEqual(types, ["FAMILY", "INDIVIDUAL"])

    def test_the_next_session_is_suggested_from_the_plan_frequency(self):
        with platform_admin_context():
            self.activity.frequency = "WEEKLY"
            self.activity.save(update_fields=["frequency"])
        data = self.get("care-psychotherapy-schedule").data
        suggested = data["suggested_next"]
        self.assertEqual(suggested["care_plan_activity_id"], str(self.activity.pk))
        self.assertIn("Weekly", suggested["reason"])
        self.assertIn("session 1 of 8", suggested["reason"])
        with platform_admin_context():
            self.activity.frequency = "AS_NEEDED"
            self.activity.save(update_fields=["frequency"])
        self.assertIsNone(self.get("care-psychotherapy-schedule").data["suggested_next"])

    def test_the_actions_open_care_plan_goals_are_served_for_a_new_session(self):
        from .models import CarePlanGoal

        with platform_admin_context():
            plan = self.activity.care_plan
            kept, ended = (
                CarePlanGoal.objects.create(
                    organization=self.org,
                    care_plan=plan,
                    patient=plan.patient,
                    category="SYMPTOMS",
                    description=text,
                )
                for text in ("Sleep 6 hours", "Old goal")
            )
            CarePlanGoal.objects.filter(pk=ended.pk).update(ended_at=timezone.now())
            self.activity.goals.add(kept, ended)
        option = next(
            o
            for o in self.get("care-client-therapy").data["link_options"]
            if o["id"] == str(self.activity.pk)
        )
        self.assertEqual(option["goals"], ["Sleep 6 hours"])

    def test_a_count_given_at_the_start_updates_the_care_plan(self):
        self.start(planned_sessions=10)
        self.assertEqual(self.refresh().planned_sessions, 10)

    def test_changing_the_course_count_changes_the_care_plan(self):
        eid = self.start().data["id"]
        response = self.client.patch(
            reverse("care-therapy-plan", args=[eid]),
            {"planned_sessions": 12},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.refresh().planned_sessions, 12)

    def test_changing_the_care_plan_count_changes_the_open_course(self):
        from . import care_plan_delivery

        self.start()
        with platform_admin_context():
            care_plan_delivery.assign(
                self.activity.care_plan, self.nurse, self.activity, {"planned_sessions": 6}
            )
        episode = self.get("care-client-therapy").data["results"][0]
        self.assertEqual(episode["planned_sessions"], 6)


class LabResultEntryTests(ModulesTestCase):
    def setUp(self):
        super().setUp()
        from apps.dha_interop.models import LoincCodeIndex

        with platform_admin_context():
            LoincCodeIndex.objects.get_or_create(
                code="TEST-1", defaults={"description": "Test analyte"}
            )
        self.post("care-client-labs", {"codes": ["TEST-1"]})
        self.order_id = self.get("care-client-labs").data["orders"][0]["id"]

    def enter(self, **body):
        return self.post(
            "care-lab-result", {"value": "6.9", "interpretation": "CRITICAL", **body}, self.order_id
        )

    def validate(self):
        from apps.lims.models import LabResult

        with platform_admin_context():
            LabResult.objects.filter(lab_order_id=self.order_id).update(
                is_validated=True, validated_at=timezone.now()
            )

    def test_an_entered_result_waits_for_validation_then_shows_flagged_with_who_ordered_it(self):
        self.assertEqual(self.enter(value="").status_code, 400)
        self.assertEqual(self.enter(interpretation="HIGHISH").status_code, 400)
        entered = self.enter(unit="mmol/L")
        self.assertEqual(entered.status_code, 201, entered.data)
        self.assertEqual(entered.data["orders"][0]["status"], "RESULT_PENDING")
        self.assertEqual(entered.data["orders"][0]["ordered_by"], "Jane Njoroge")
        self.assertEqual(entered.data["results"], [])  # not visible until validated
        self.assertEqual(self.enter().status_code, 400)  # one result per order here
        self.validate()
        result = self.get("care-client-labs").data["results"][0]
        self.assertEqual(
            (result["value"], result["abnormal"], result["critical"]), ("6.9", True, True)
        )

    def test_only_prescribers_acknowledge(self):
        self.enter()
        self.validate()
        data = self.get("care-client-labs").data
        self.assertFalse(data["can_acknowledge"])
        rid = data["results"][0]["id"]
        self.assertEqual(self.post("care-lab-acknowledge", {}, rid).status_code, 403)
        self.assertEqual(
            self.as_(self.psych_auth, "care-lab-acknowledge", {}, rid).status_code, 200
        )
        result = self.as_(self.psych_auth, "care-client-labs").data["results"][0]
        self.assertEqual(result["acknowledged_by"], "Dr Senior")


class SlotTimesTests(ModulesTestCase):
    def test_prn_and_stat_orders_have_no_scheduled_times(self):
        prn = PrescriptionItem(is_prn=True, frequency="BD")
        stat = PrescriptionItem(frequency="Stat (once)")
        bd = PrescriptionItem(frequency="BD")
        self.assertEqual(
            (iv.slot_times(prn), iv.slot_times(stat), len(iv.slot_times(bd))), ([], [], 2)
        )
