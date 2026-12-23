"""Meeting 2026-12-18: no duplicate sign-off tasks, every triage task on the
care plan, vitals not asked twice, and the consultation / assessment fees
(entry_fees.py)."""

from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.tenancy.context import platform_admin_context

from . import entry_fees
from .models import BillingService, CarePlan, CareTask, ChargeItem, TriageEncounter
from .test_priority_actions import SAFETY, SIGN_OFF
from .tests import V5_BASE, CarePathwayApiTestCase

MEDICAL = {
    "h_concern": "yes",
    "h_flags": ["severe_pain"],
    "h_next": "urgent_medical_review",
    "h_referred_in": "no",
}


class MeetingTestCase(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)

    def arrive(self):
        registered = self.register(allergy_status="NONE")
        self.pid = registered.data["patient_id"]
        self.te_id = registered.data["triage_encounter_id"]

    def answers(self, **extra):
        return {**V5_BASE, **SAFETY, **SIGN_OFF, **extra}

    def sign(self, answers):
        return self.client.post(
            reverse("care-triage-sign", args=[self.te_id]),
            {"answers": answers, "task_assignees": self.assign_all()},
            format="json",
            **self.auth,
        )

    def register_tasks(self, *actions):
        return self.client.post(
            reverse("care-triage-tasks", args=[self.te_id]),
            {
                "schema": "v5",
                "tasks": [{"action": a, "assignee": str(self.nurse.pk)} for a in actions],
            },
            format="json",
            **self.auth,
        )

    def draft(self, answers):
        return self.client.put(
            reverse("care-triage-draft", args=[self.te_id]),
            {"answers": answers},
            format="json",
            **self.auth,
        )


class SignOffTaskTests(MeetingTestCase):
    def setUp(self):
        super().setUp()
        self.arrive()

    def test_a_medical_review_registered_in_n_is_not_raised_again_by_h(self):
        # A medical review is led by a prescriber (triage_care_plan.lead_error).
        self.make_clinical(role_name="Doctor")
        self.assertEqual(self.register_tasks("urgent_medical_review").status_code, 201)
        foci = [
            t["focus"]
            for t in self.draft(self.answers(**MEDICAL)).data["evaluation"]["signing_tasks"]
        ]
        self.assertNotIn("URGENT_MEDICAL_REVIEW", foci)
        self.assertEqual(self.sign(self.answers(**MEDICAL)).status_code, 201)
        with platform_admin_context():
            reviews = CareTask.objects.filter(
                triage_encounter_id=self.te_id, action_code="urgent_medical_review"
            )
            self.assertEqual(reviews.count(), 1)

    def test_tasks_raised_by_signing_join_the_care_plan(self):
        signed = self.sign(self.answers(**MEDICAL))
        self.assertEqual(signed.status_code, 201, signed.data)
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
            task = CareTask.objects.get(triage_encounter=te, focus_type="URGENT_MEDICAL_REVIEW")
            plan = CarePlan.objects.get(episode=te.episode)
            self.assertEqual(task.care_plan_activity.action_key, "medical_review")
            self.assertEqual(task.care_plan_activity.care_plan_id, plan.pk)

    def test_the_latest_vitals_are_shown_in_observation_and_safety(self):
        vitals = {"v_hr": "88", "v_measured_at": "2026-12-21T09:30", "v_source": "here"}
        self.assertEqual(self.sign(self.answers(**vitals)).status_code, 201)
        state = self.client.get(reverse("care-observation", args=[self.pid]), **self.auth).data
        self.assertEqual(state["latest_vitals"]["values"]["heart_rate"], "88")


class EntryFeeTests(MeetingTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            for name, rate in ((entry_fees.CONSULTATION, 1000), (entry_fees.ASSESSMENT, 5000)):
                BillingService.objects.create(organization=self.org, name=name, rate=rate)
        self.arrive()

    def charges(self, name):
        with platform_admin_context():
            return list(
                ChargeItem.objects.filter(patient_id=self.pid, service__name=name).order_by(
                    "delivered_at"
                )
            )

    def test_registration_charges_the_consultation_once_a_day(self):
        [charge] = self.charges(entry_fees.CONSULTATION)
        self.assertEqual(charge.unit_price, Decimal("1000"))
        self.register(patient_id=self.pid, allergy_status="NONE")
        self.assertEqual(len(self.charges(entry_fees.CONSULTATION)), 1)

    def test_agreed_assessment_is_charged_as_a_top_up(self):
        self.register_tasks("detox_assessment")
        self.assertEqual(self.sign(self.answers()).status_code, 201)
        [charge] = self.charges(entry_fees.ASSESSMENT)
        self.assertEqual(charge.unit_price, Decimal("4000"))

    def test_no_further_assessment_no_assessment_fee(self):
        self.assertEqual(self.sign(self.answers()).status_code, 201)
        self.assertEqual(self.charges(entry_fees.ASSESSMENT), [])

    def test_same_day_admission_waives_the_assessment(self):
        self.register_tasks("detox_assessment")
        self.sign(self.answers())
        with platform_admin_context():
            from apps.client_registry.models import Patient

            patient = Patient.objects.get(pk=self.pid)
            self.assertEqual(
                entry_fees.waive_assessment_for_admission(patient, self.nurse, timezone.now()),
                1,
            )
        [charge] = self.charges(entry_fees.ASSESSMENT)
        self.assertIsNotNone(charge.voided_at)


class FacilitySettingsTests(MeetingTestCase):
    """Item 33: the facility's own waiting areas and new-client default."""

    def make_org_admin(self):
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Org Admin", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)

    def locations(self):
        data = self.client.get(
            reverse("care-valuesets"), {"ids": "triage-v4-location"}, **self.auth
        ).data
        return {c["code"]: c["display"] for c in data["triage-v4-location"]["concepts"]}

    def test_only_an_org_admin_changes_the_settings(self):
        url = reverse("care-facility-settings")
        self.assertEqual(self.client.get(url, **self.auth).status_code, 200)
        self.assertEqual(
            self.client.put(
                url, {"default_patient_category": "INPATIENT"}, format="json", **self.auth
            ).status_code,
            403,
        )

    def test_waiting_areas_follow_the_facility_layout(self):
        self.make_org_admin()
        url = reverse("care-facility-settings")
        response = self.client.put(
            url,
            {
                "waiting_areas": [
                    {"code": "QUIET_ROOM", "display": "Sunflower room", "active": True},
                    {"code": "MEDICAL_BAY", "display": "Medical bay", "active": False},
                    {"display": "Garden bench (supervised)", "active": True},
                ]
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        offered = self.locations()
        self.assertEqual(offered["QUIET_ROOM"], "Sunflower room")
        self.assertNotIn("MEDICAL_BAY", offered)
        self.assertIn("WARD_BED", offered)  # standard areas not listed stay in use
        self.assertEqual(offered["AREA_GARDEN_BENCH_SUPERVISED"], "Garden bench (supervised)")
        bad = self.client.put(
            url,
            {"waiting_areas": [{"code": "MADE_UP", "display": "X"}]},
            format="json",
            **self.auth,
        )
        self.assertEqual(bad.status_code, 400)

    def test_new_clients_start_in_the_default_category(self):
        self.make_org_admin()
        self.client.put(
            reverse("care-facility-settings"),
            {"default_patient_category": "POSTTREATMENT_SUPPORT"},
            format="json",
            **self.auth,
        )
        self.arrive()
        with platform_admin_context():
            from apps.client_registry.models import Patient

            self.assertEqual(
                Patient.objects.get(pk=self.pid).patient_category, "POSTTREATMENT_SUPPORT"
            )


class ClientStatusTests(MeetingTestCase):
    """Item 5: one client status — Admitted, Outpatient, Follow-up, Discharged."""

    def test_status_terms(self):
        from types import SimpleNamespace as NS

        from apps.client_registry.care_status import care_status

        now = timezone.now()
        open_episode = NS(status="active")
        self.assertEqual(care_status(NS(), None, open_episode), "Admitted")
        self.assertEqual(care_status(None, None, open_episode), "Outpatient")
        discharged = NS(status="DISCHARGED", admitted_at=now)
        self.assertEqual(care_status(None, discharged, open_episode), "Follow-up")
        self.assertEqual(care_status(None, discharged, NS(status="finished")), "Discharged")
        self.assertEqual(care_status(None, None, None), "Discharged")

    def test_a_registered_client_is_an_outpatient(self):
        self.arrive()
        rows = self.client.get(reverse("patient-registry"), **self.auth).data["results"]
        row = next(r for r in rows if r["id"] == self.pid)
        self.assertIn(row["status"], ("Awaiting triage", "Outpatient"))


class GapFixTests(MeetingTestCase):
    """Gaps closed against the 2026-12-21 plan (meeting and address entries)."""

    STRUCTURED = [
        {"purpose": "RESIDENTIAL", "format": "LOCAL", "city": "Nairobi", "county": "Nairobi"},
        {
            "purpose": "POSTAL",
            "format": "LOCAL",
            "po_box_number": "123",
            "postal_code": "00100",
            "city": "Nairobi",
            "county": "Nairobi",
        },
    ]

    def edit(self, pid, **data):
        data = {"first_name": "Amina", "last_name": "Kamau", **data}
        return self.client.patch(
            reverse("care-registration-details", args=[pid]), data, format="json", **self.auth
        )

    def patient(self, pid=None):
        from apps.client_registry.models import Patient

        with platform_admin_context():
            return Patient.objects.get(pk=pid or self.pid)

    def test_a_returning_client_at_registration_pays_the_consultation(self):
        with platform_admin_context():
            BillingService.objects.create(
                organization=self.org, name=entry_fees.CONSULTATION, rate=1000
            )
        self.arrive()
        with platform_admin_context():
            # The first visit was yesterday, and its triage has ended.
            ChargeItem.objects.filter(patient_id=self.pid).update(
                delivered_at=timezone.now() - timezone.timedelta(days=1)
            )
            TriageEncounter.objects.filter(pk=self.te_id).update(
                status=TriageEncounter.STATUS_ENDED_UNSIGNED
            )
        url = reverse("care-registration-new-episode", args=[self.pid])
        for _ in range(2):
            response = self.client.post(
                url,
                {"client_request_id": str(timezone.now().timestamp())},
                format="json",
                **self.auth,
            )
            self.assertIn(response.status_code, (200, 201), response.data)
        with platform_admin_context():
            self.assertEqual(
                ChargeItem.objects.filter(
                    patient_id=self.pid, service__name=entry_fees.CONSULTATION
                ).count(),
                2,  # yesterday's and today's, once
            )

    def test_the_care_plan_completes_a_signature_raised_medical_review_only_when_open(self):
        from . import triage_care_plan

        self.arrive()
        self.assertEqual(self.sign(self.answers(**MEDICAL)).status_code, 201)
        with platform_admin_context():
            task = CareTask.objects.get(
                triage_encounter_id=self.te_id, focus_type="URGENT_MEDICAL_REVIEW"
            )
            cancelled = CareTask.objects.create(
                organization=self.org,
                patient_id=self.pid,
                action_code="safety_plan",
                status="CANCELLED",
            )
            self.assertEqual(triage_care_plan._complete([task, cancelled], self.nurse), 1)
            task.refresh_from_db()
            cancelled.refresh_from_db()
            self.assertEqual(task.status, "COMPLETED")
            self.assertEqual(cancelled.status, "CANCELLED")

    def test_a_flat_address_edit_replaces_the_structured_one(self):
        self.arrive()
        edited = self.edit(self.pid, addresses=self.STRUCTURED)
        self.assertEqual(edited.status_code, 200, edited.data)
        patient = self.patient()
        # The registration form reads the structured address back in its parts.
        self.assertEqual(
            (patient.address_format, patient.po_box, patient.town, patient.county),
            ("LOCAL", "123", "Nairobi", "Nairobi"),
        )
        same = {
            "address_format": "LOCAL",
            "po_box": "123",
            "postal_code": "00100",
            "town": "Nairobi",
            "county": "Nairobi",
        }
        self.assertEqual(self.edit(self.pid, **same).status_code, 200)
        with platform_admin_context():
            self.assertEqual(self.patient().addresses.filter(is_current=True).count(), 2)
        moved = {**same, "po_box": "456", "town": "Thika", "county": "Kiambu"}
        self.assertEqual(self.edit(self.pid, **moved).status_code, 200)
        patient = self.patient()
        with platform_admin_context():
            self.assertFalse(patient.addresses.filter(is_current=True).exists())
            self.assertEqual(patient.addresses.count(), 2)  # kept as history
            from apps.dha_interop.fhir_patient import build_patient_resource

            resource, _ = build_patient_resource(patient)
        self.assertEqual(resource.address[0].city, "Thika")

    def test_structured_po_box_line_reads_po_box(self):
        self.arrive()
        self.edit(self.pid, addresses=self.STRUCTURED)
        with platform_admin_context():
            from apps.dha_interop.fhir_patient import build_patient_resource

            resource, _ = build_patient_resource(self.patient())
        postal = next(a for a in resource.address if a.type == "postal")
        self.assertEqual(postal.line, ["P.O. Box 123"])

    def test_a_legacy_address_with_county_keeps_its_text_mapping(self):
        from apps.dha_interop.fhir_patient import build_patient_resource

        self.arrive()
        with platform_admin_context():
            patient = self.patient()
            patient.address, patient.county, patient.address_format = "Near the market", "Kisii", ""
            patient.save()
            resource, _ = build_patient_resource(patient)
        self.assertEqual(resource.address[0].text, "Near the market")
        self.assertEqual(resource.address[0].district, "Kisii")

    def test_other_relationship_must_be_described(self):
        response = self.register(next_of_kin_relationship="OTHER")
        self.assertEqual(response.status_code, 400)
        self.assertIn("next_of_kin_relationship_detail", response.data)

    def test_poa_verification_survives_a_new_phone_number(self):
        from apps.client_registry.models import Attachment

        self.pid = self.register(next_of_kin_is_power_of_attorney=True).data["patient_id"]
        with platform_admin_context():
            attachment = Attachment.objects.create(
                organization=self.org,
                patient_id=self.pid,
                file="attachments/poa.pdf",
                classification="CURRENT",
                category="OTHER",
                document_type="Power of Attorney",
                uploaded_by=self.nurse,
            )
        self.client.post(
            reverse("care-patient-power-of-attorney", args=[self.pid]),
            {"verified": True, "attachment_id": str(attachment.pk)},
            format="json",
            **self.auth,
        )
        self.edit(
            self.pid,
            next_of_kin_name="Grace Kamau",
            next_of_kin_phone="+254700999888",
            next_of_kin_is_power_of_attorney=True,
        )
        with platform_admin_context():
            contact = self.patient().next_of_kin
            self.assertEqual(contact.phone, "+254700999888")
            self.assertEqual(contact.power_of_attorney_attachment_id, attachment.pk)

    def test_belongings_none_with_items_and_an_unpicked_staff_observer_are_refused(self):
        from . import triage_v5

        answers = {
            **V5_BASE,
            "n_actions": ["admission_assessment"],
            "safety_belongings": "yes",
            "safety_belongings_by": "Nurse on duty",
            "safety_removed": ["none", "belt"],
            "safety_stored": "Locker 4",
        }
        fields = {f for _, f in triage_v5.belongings_problems(answers)}
        self.assertIn("safety_removed", fields)
        observer = {**V5_BASE, "safety_observer_role": "staff", "safety_observer": "Typed name"}
        fields = {f for _, f in triage_v5.safety_problems(observer, "RED")}
        self.assertIn("safety_observer_staff", fields)

    def test_registration_never_clears_a_known_allergy(self):
        pid = self.register(allergy_status="ACTIVE_ALLERGIES", allergy_details="Penicillin").data[
            "patient_id"
        ]
        self.assertEqual(self.patient(pid).allergy_status, "ACTIVE_ALLERGIES")
        # An edit, and a returning-client registration, saying "none" leave it alone.
        self.assertEqual(self.edit(pid, allergy_status="NONE").status_code, 200)
        self.assertEqual(self.patient(pid).allergy_status, "ACTIVE_ALLERGIES")
        self.register(patient_id=pid, allergy_status="NONE")
        self.assertEqual(self.patient(pid).allergy_status, "ACTIVE_ALLERGIES")
        # A newly reported allergy is still recorded, unconfirmed, beside the known one.
        self.edit(pid, allergy_status="ACTIVE_ALLERGIES", allergy_details="Latex")
        with platform_admin_context():
            records = set(self.patient(pid).allergy_records.values_list("substance", flat=True))
        self.assertEqual(records, {"Penicillin", "Latex"})

    def test_registration_records_none_only_when_nothing_is_known(self):
        pid = self.register(allergy_status="NONE").data["patient_id"]
        self.assertEqual(self.patient(pid).allergy_status, "NONE")
        self.edit(pid, allergy_status="ACTIVE_ALLERGIES", allergy_details="Sulfa")
        self.assertEqual(self.patient(pid).allergy_status, "ACTIVE_ALLERGIES")


class FacilitySettingsAuditTests(FacilitySettingsTests):
    def test_a_custom_area_left_out_is_hidden_and_the_change_audited(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        self.make_org_admin()
        url = reverse("care-facility-settings")
        self.client.put(
            url, {"waiting_areas": [{"display": "Garden bench"}]}, format="json", **self.auth
        )
        self.client.put(url, {"waiting_areas": []}, format="json", **self.auth)
        with platform_admin_context():
            from . import facility_settings

            self.org.refresh_from_db()
            areas = {a["code"]: a for a in facility_settings.waiting_areas(self.org, True)}
            self.assertFalse(areas["AREA_GARDEN_BENCH"]["active"])
            entry = (
                AuditLogEntry.objects.filter(
                    organization_id=self.org.id, field_diff__event="FACILITY_SETTINGS_CHANGED"
                )
                .order_by("-timestamp")
                .first()
            )
        change = entry.field_diff["changes"]["waiting_areas"]
        self.assertIn("AREA_GARDEN_BENCH", {a["code"] for a in change["from"] if a["active"]})


class RegistrationAddressTests(MeetingTestCase):
    """Registration writes structured addresses (2026-12-22)."""

    def test_no_fixed_abode_is_an_empty_list(self):
        response = self.register(addresses=[], address="No fixed abode")
        self.assertEqual(response.status_code, 201, response.data)
        from apps.client_registry.models import Patient

        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            self.assertEqual(patient.address, "No fixed abode")
            self.assertFalse(patient.addresses.exists())

    def test_a_postal_address_needs_a_residential_one(self):
        response = self.register(addresses=GapFixTests.STRUCTURED[1:])
        self.assertEqual(response.status_code, 400)

    def test_the_address_rules_name_the_countries(self):
        config = self.client.get(reverse("care-address-config"), **self.auth).data
        self.assertIn("GB", config["countries"])
        self.assertIn("Nairobi", config["counties"])
