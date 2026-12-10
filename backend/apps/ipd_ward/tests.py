from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .models import Admission, Bed, MedicationAdministration, NursingNote, Ward


def signed_admission_decision(patient, user, episode):
    """A care plan signed with "Inpatient admission" accepted — what rule 8
    (care_pathway.admission_gate) asks for before a planned admission."""
    from apps.care_pathway.models import CarePlan, CarePlanActivity

    plan, _ = CarePlan.objects.get_or_create(
        episode=episode, defaults={"organization_id": patient.organization_id, "patient": patient}
    )
    plan.version = max(plan.version, 1)
    plan.confirmed_at = timezone.now()
    plan.confirmed_by = user
    plan.save()
    CarePlanActivity.objects.get_or_create(
        care_plan=plan,
        action_key="admission",
        defaults={
            "organization_id": patient.organization_id,
            "title": "Inpatient admission / residential care",
            "decision": "ADDED",
            "priority": "ORANGE",
            "status": "ACTIVE",
            "due_at": timezone.now(),
        },
    )


def active_legal_status(patient, user, category="VOLUNTARY"):
    """An Active legal admission status on the client's open episode — what the
    legal-status workflow leaves behind once the admitting officer decides."""
    from apps.care_pathway import legal_config
    from apps.care_pathway.legal_models import LegalStatus
    from apps.care_pathway.services import get_or_open_episode

    with platform_admin_context():
        episode = get_or_open_episode(patient, user)
        signed_admission_decision(patient, user, episode)
        return LegalStatus.objects.create(
            organization_id=patient.organization_id,
            patient=patient,
            episode=episode,
            config_version=legal_config.version(),
            category=category,
            statutory_basis=legal_config.statutory_basis(category),
            created_by=user,
            status="ACTIVE",
            decision="ADMITTED",
            decision_by=user,
            decision_at=timezone.now(),
            effective_from=timezone.now(),
        )


class IpdWardTests(APITestCase):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.7 — ADT + bed status transitions."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                gender="FEMALE",
                date_of_birth="1997-03-14",
            )
            self.nurse = User.objects.create_user(
                email="nurse@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.nurse.roles.add(Role.objects.get(name="Nurse", organization=None))
            self.ward = Ward.objects.create(organization=self.org, name="Stabilization Ward")
            self.bed_a = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="A1")
            self.bed_b = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="A2")
        self.access, _ = issue_tokens(self.nurse)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def admit(self, **body):
        return self.client.post(
            reverse("ipd-admission-list"),
            {"patient": str(self.patient.id), "bed": str(self.bed_a.id), **body},
            format="json",
            **self.auth,
        )

    def test_admission_marks_bed_occupied(self):
        active_legal_status(self.patient, self.nurse)
        response = self.admit()
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            self.bed_a.refresh_from_db()
        self.assertEqual(self.bed_a.status, "OCCUPIED")

    def test_an_occupied_bed_cannot_be_given_again(self):
        active_legal_status(self.patient, self.nurse)
        with platform_admin_context():
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
        response = self.admit()
        self.assertEqual(response.status_code, 400, response.data)
        with platform_admin_context():
            self.assertFalse(Admission.objects.filter(patient=self.patient).exists())

    def test_transfer_refuses_an_occupied_or_unknown_bed(self):
        with platform_admin_context():
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
            self.bed_b.status = "OCCUPIED"
            self.bed_b.save(update_fields=["status"])
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
        url = reverse("ipd-admission-transfer", args=[admission.id])
        for bed in (str(self.bed_b.id), "not-a-bed", None):
            response = self.client.post(url, {"bed": bed}, format="json", **self.auth)
            self.assertEqual(response.status_code, 400, (bed, response.data))
        with platform_admin_context():
            admission.refresh_from_db()
        self.assertEqual(admission.bed_id, self.bed_a.id)

    def test_legacy_discharge_endpoint_is_retired_and_changes_nothing(self):
        # Discharge is a signed record made in Discharge planning
        # (apps.care_pathway); the old free-text endpoint must not bypass it.
        with platform_admin_context():
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
        response = self.client.post(
            reverse("ipd-admission-discharge", args=[admission.id]),
            {"discharge_summary": "Stable, discharged to outpatient follow-up."},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        with platform_admin_context():
            self.bed_a.refresh_from_db()
            admission.refresh_from_db()
        self.assertEqual(self.bed_a.status, "OCCUPIED")
        self.assertEqual(admission.status, "ADMITTED")
        self.assertEqual(admission.discharge_summary, "")

    def test_discharge_fields_cannot_be_written_through_patch(self):
        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
        response = self.client.patch(
            reverse("ipd-admission-detail", args=[admission.id]),
            {"discharge_summary": "edited in place", "follow_up_date": "2030-01-01"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            admission.refresh_from_db()
        self.assertEqual(admission.discharge_summary, "")
        self.assertIsNone(admission.follow_up_date)

    def test_transfer_moves_occupancy_between_beds(self):
        with platform_admin_context():
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
        response = self.client.post(
            reverse("ipd-admission-transfer", args=[admission.id]),
            {"bed": str(self.bed_b.id)},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            self.bed_a.refresh_from_db()
            self.bed_b.refresh_from_db()
        self.assertEqual(self.bed_a.status, "AVAILABLE")
        self.assertEqual(self.bed_b.status, "OCCUPIED")

    def test_ward_list_endpoint_returns_this_orgs_wards(self):
        """
        Regression test: WardViewSet must use get_queryset(), not a class-level
        `queryset = Ward.objects.all()` — the latter binds the tenant-scoped
        manager's filter at import time (no request context yet), so it would
        return zero rows for every org, forever.
        """
        response = self.client.get(reverse("ipd-ward-list"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], str(self.ward.id))

    def test_no_admission_without_an_active_legal_status(self):
        """Owner decision 2026-10-22: legal status first — no free-text legal basis."""
        for body in (
            {},
            {
                "admission_type": "INVOLUNTARY",
                "legal_status": "Order",
                "legal_order_reference": "MHA-1",
                "legal_order_date": "2026-09-01",
                "authorizing_professional": "Dr. A",
            },
        ):
            response = self.admit(**body)
            self.assertEqual(response.status_code, 400)
            self.assertIn("legal_status_record", response.data)
        with platform_admin_context():
            self.assertFalse(Admission.objects.exists())

    def test_a_pending_legal_status_does_not_admit(self):
        status = active_legal_status(self.patient, self.nurse, "INVOLUNTARY")
        with platform_admin_context():
            status.status = "PENDING"
            status.save(update_fields=["status"])
        self.assertEqual(self.admit().status_code, 400)

    def test_voluntary_admission_links_the_legal_status_and_its_consent(self):
        status = active_legal_status(self.patient, self.nurse)
        response = self.admit(consent_status="")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["admission_type"], "VOLUNTARY")
        self.assertEqual(response.data["legal_status_record"], status.id)
        self.assertEqual(response.data["consent_status"], "OBTAINED")

    def test_involuntary_admission_takes_its_type_from_the_legal_status(self):
        status = active_legal_status(self.patient, self.nurse, "INVOLUNTARY")
        response = self.admit(legal_order_reference="typed-in", risk_self_harm=True)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["admission_type"], "INVOLUNTARY")
        self.assertEqual(response.data["legal_status_record"], status.id)
        self.assertEqual(response.data["legal_order_reference"], "")  # never a second store
        self.assertTrue(response.data["risk_self_harm"])
        self.assertEqual(
            self.admit(admission_type="VOLUNTARY", bed=str(self.bed_b.id)).status_code, 400
        )

    def test_legacy_legal_basis_is_frozen_except_a_current_inpatients_review_date(self):
        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_a,
                admitted_by=self.nurse,
                admission_type="INVOLUNTARY",
                legal_status="Order",
                legal_order_reference="MHA-1",
                authorizing_professional="Dr. A",
            )
        url = reverse("ipd-admission-detail", args=[admission.id])
        renewed = self.client.patch(
            url, {"legal_review_due_date": "2026-11-01"}, format="json", **self.auth
        )
        self.assertEqual(renewed.status_code, 200, renewed.data)
        blanked = self.client.patch(url, {"legal_order_reference": ""}, format="json", **self.auth)
        self.assertEqual(blanked.status_code, 400)
        # Frozen as recorded (2026-11-13): not even a non-blank change.
        for field, value in (
            ("legal_order_reference", "MHA-2"),
            ("legal_rationale", "rewritten"),
            ("oversight_notes", "added later"),
            ("admission_type", "VOLUNTARY"),
        ):
            refused = self.client.patch(url, {field: value}, format="json", **self.auth)
            self.assertEqual(refused.status_code, 400, field)
            self.assertIn(field, refused.data)
        self.assertEqual(
            self.client.patch(
                url, {"legal_review_due_date": None}, format="json", **self.auth
            ).status_code,
            400,
        )
        # Once the client is discharged, the review date is frozen too.
        with platform_admin_context():
            Admission.objects.filter(pk=admission.pk).update(status="DISCHARGED")
        self.assertEqual(
            self.client.patch(
                url, {"legal_review_due_date": "2026-12-01"}, format="json", **self.auth
            ).status_code,
            400,
        )

    def test_admission_list_filters_by_admission_type(self):
        with platform_admin_context():
            Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_a,
                admitted_by=self.nurse,
                admission_type="VOLUNTARY",
            )
            Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_b,
                admitted_by=self.nurse,
                admission_type="INVOLUNTARY",
            )
        response = self.client.get(
            reverse("ipd-admission-list") + "?admission_type=INVOLUNTARY", **self.auth
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["admission_type"], "INVOLUNTARY")

    def test_eligible_patients_excludes_already_admitted(self):
        with platform_admin_context():
            self.patient.patient_category = "INPATIENT"
            self.patient.save(update_fields=["patient_category"])
        response = self.client.get(reverse("ipd-admission-eligible-patients"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)

        with platform_admin_context():
            Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_a,
                admitted_by=self.nurse,
                status="ADMITTED",
            )
        response = self.client.get(reverse("ipd-admission-eligible-patients"), **self.auth)
        self.assertEqual(response.data, [])

    def test_fhir_action_returns_encounter_only_when_no_risk_was_recorded(self):
        """Treatment consent is the admission's VisitConsent, not part of this bundle;
        a routine observation level is the default, not a recorded risk."""
        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_a,
                admitted_by=self.nurse,
                admission_type="VOLUNTARY",
            )
        response = self.client.get(reverse("ipd-admission-fhir", args=[admission.id]), **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        resource_types = [entry["resource"]["resourceType"] for entry in response.data["entry"]]
        self.assertEqual(resource_types, ["Patient", "Encounter"])

    def test_fhir_action_returns_risk_assessment_for_involuntary_admission(self):
        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed_a,
                admitted_by=self.nurse,
                admission_type="INVOLUNTARY",
                risk_self_harm=True,
            )
        response = self.client.get(reverse("ipd-admission-fhir", args=[admission.id]), **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        resource_types = [entry["resource"]["resourceType"] for entry in response.data["entry"]]
        self.assertEqual(resource_types, ["Patient", "Encounter", "RiskAssessment"])

    def test_mar_and_nursing_notes_filter_by_admission(self):
        with platform_admin_context():
            admission_a = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            admission_b = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_b, admitted_by=self.nurse
            )
            MedicationAdministration.objects.create(
                organization=self.org,
                admission=admission_a,
                scheduled_time=timezone.now(),
            )
            MedicationAdministration.objects.create(
                organization=self.org,
                admission=admission_b,
                scheduled_time=timezone.now(),
            )
            NursingNote.objects.create(
                organization=self.org, admission=admission_a, shift="DAY", note="Settled overnight."
            )

        mar_response = self.client.get(
            reverse("ipd-mar-list") + f"?admission={admission_a.id}", **self.auth
        )
        self.assertEqual(mar_response.status_code, 200)
        self.assertEqual(mar_response.data["count"], 1)

        notes_response = self.client.get(
            reverse("ipd-nursing-note-list") + f"?admission={admission_a.id}", **self.auth
        )
        self.assertEqual(notes_response.status_code, 200)
        self.assertEqual(notes_response.data["count"], 1)


class WardBedEditTests(APITestCase):
    """Org Admin can correct ward and bed details; past admissions stay in
    the ward they happened in."""

    def setUp(self):
        from apps.accounts.models import Role

        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-edit", facility_type="MENTAL_HEALTH_MHP"
            )
            self.admin = User.objects.create_user(
                email="admin@org-edit.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.admin.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
            self.nurse = User.objects.create_user(
                email="nurse@org-edit.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.nurse.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                gender="FEMALE",
                date_of_birth="1997-03-14",
            )
            self.ward = Ward.objects.create(organization=self.org, name="SAWA 1")
            self.other_ward = Ward.objects.create(organization=self.org, name="SAWA 2")
            self.bed = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="S1")
            self.bed_2 = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="S2")
        self.admin_auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.admin)[0]}"}
        self.nurse_auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.nurse)[0]}"}

    def patch(self, name, pk, body, auth):
        return self.client.patch(reverse(name, args=[pk]), body, format="json", **auth)

    def test_org_admin_renames_ward_and_bed(self):
        response = self.patch(
            "ipd-ward-detail",
            self.ward.id,
            {"name": " Sawa One ", "ward_type": "ACUTE"},
            self.admin_auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["name"], "Sawa One")
        response = self.patch(
            "ipd-bed-detail", self.bed.id, {"bed_number": "B-12"}, self.admin_auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            self.bed.refresh_from_db()
        self.assertEqual(self.bed.bed_number, "B-12")

    def test_other_staff_cannot_rename_but_can_still_set_status(self):
        response = self.patch("ipd-ward-detail", self.ward.id, {"name": "X"}, self.nurse_auth)
        self.assertEqual(response.status_code, 403)
        self.assertIn("Org Admin", response.data["error"]["message"])
        response = self.patch("ipd-bed-detail", self.bed.id, {"bed_number": "X"}, self.nurse_auth)
        self.assertEqual(response.status_code, 403)
        response = self.patch(
            "ipd-bed-detail", self.bed.id, {"status": "MAINTENANCE"}, self.nurse_auth
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_duplicate_names_are_refused_in_plain_words(self):
        response = self.patch("ipd-ward-detail", self.ward.id, {"name": "sawa 2"}, self.admin_auth)
        self.assertEqual(response.status_code, 400)
        self.assertIn("already a ward", str(response.data["name"]))
        response = self.patch("ipd-bed-detail", self.bed.id, {"bed_number": "s2"}, self.admin_auth)
        self.assertEqual(response.status_code, 400)
        self.assertIn("already has a bed", str(response.data["bed_number"]))

    def test_bed_with_admission_history_cannot_move_ward(self):
        with platform_admin_context():
            Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=self.bed,
                admitted_by=self.admin,
                status="DISCHARGED",
            )
        response = self.patch(
            "ipd-bed-detail", self.bed.id, {"ward": str(self.other_ward.id)}, self.admin_auth
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("admission history", str(response.data["ward"]))
        response = self.patch(
            "ipd-bed-detail", self.bed_2.id, {"ward": str(self.other_ward.id)}, self.admin_auth
        )
        self.assertEqual(response.status_code, 200, response.data)


class AccommodationTests(APITestCase):
    """Accommodation types, rooms, bed stays and nightly bed-day charges
    (guide.md 2026-11-24)."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-accom", facility_type="MENTAL_HEALTH_MHP"
            )
            self.admin = User.objects.create_user(
                email="admin@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.nurse = User.objects.create_user(
                email="nurse@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.nurse.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
            self.admin.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                gender="FEMALE",
                date_of_birth="1997-03-14",
            )
            self.ward = Ward.objects.create(organization=self.org, name="Stabilization Ward")
            self.bed_a = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="A1")
            self.bed_b = Bed.objects.create(organization=self.org, ward=self.ward, bed_number="A2")
        self.admin_access, _ = issue_tokens(self.admin)
        self.nurse_access, _ = issue_tokens(self.nurse)
        self.admin_auth = {"HTTP_AUTHORIZATION": f"Bearer {self.admin_access}"}
        self.nurse_auth = {"HTTP_AUTHORIZATION": f"Bearer {self.nurse_access}"}

    def admit(self, **body):
        active_legal_status(self.patient, self.nurse)
        return self.client.post(
            reverse("ipd-admission-list"),
            {"patient": str(self.patient.id), "bed": str(self.bed_a.id), **body},
            format="json",
            **self.nurse_auth,
        )

    def test_seed_types_creates_unpriced_defaults(self):
        from . import accommodation
        from .models import AccommodationType

        with platform_admin_context():
            accommodation.seed_types(self.org.id)
            kinds = list(
                AccommodationType.objects.filter(organization=self.org)
                .select_related("billing_service")
                .order_by("order")
            )
            self.assertEqual([k.name for k in kinds], ["Shared bed", "Shared room", "Private room"])
            self.assertTrue(all(k.billing_service.rate is None for k in kinds))
            self.assertTrue(all(k.billing_service.name == f"Bed-day — {k.name}" for k in kinds))

    def test_accommodation_type_list_seeds_and_exposes_rate(self):
        response = self.client.get(reverse("ipd-accommodation-type-list"), **self.nurse_auth)
        self.assertEqual(response.status_code, 200, response.data)
        names = [row["name"] for row in response.data["results"]]
        self.assertEqual(names, ["Shared bed", "Shared room", "Private room"])
        self.assertIsNone(response.data["results"][0]["rate"])

    def test_only_org_admin_can_change_accommodation_type(self):
        with platform_admin_context():
            from . import accommodation

            accommodation.seed_types(self.org.id)
            kind = accommodation.types().get(name="Private room")
        url = reverse("ipd-accommodation-type-detail", args=[kind.id])
        refused = self.client.patch(url, {"name": "VIP room"}, format="json", **self.nurse_auth)
        self.assertEqual(refused.status_code, 403)
        ok = self.client.patch(url, {"name": "VIP room"}, format="json", **self.admin_auth)
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["name"], "VIP room")

    def test_admission_opens_stay_and_transfer_moves_it(self):
        response = self.admit()
        self.assertEqual(response.status_code, 201, response.data)
        admission_id = response.data["id"]
        with platform_admin_context():
            admission = Admission.objects.get(pk=admission_id)
            stays = list(admission.bed_stays.order_by("started_at"))
        self.assertEqual(len(stays), 1)
        self.assertEqual(stays[0].bed_id, self.bed_a.id)
        self.assertIsNone(stays[0].ended_at)

        transfer = self.client.post(
            reverse("ipd-admission-transfer", args=[admission_id]),
            {"bed": str(self.bed_b.id)},
            format="json",
            **self.nurse_auth,
        )
        self.assertEqual(transfer.status_code, 200, transfer.data)
        with platform_admin_context():
            stays = list(Admission.objects.get(pk=admission_id).bed_stays.order_by("started_at"))
        self.assertEqual(len(stays), 2)
        self.assertIsNotNone(stays[0].ended_at)
        self.assertEqual(stays[1].bed_id, self.bed_b.id)
        self.assertIsNone(stays[1].ended_at)

    def test_charge_nights_is_idempotent_and_prices_by_type(self):
        from datetime import timedelta
        from decimal import Decimal

        from apps.care_pathway import facility_time

        from . import accommodation
        from .models import AccommodationType, BedNight

        with platform_admin_context():
            accommodation.seed_types(self.org.id)
            private = AccommodationType.objects.get(organization=self.org, name="Private room")
            private.billing_service.rate = Decimal("5000.00")
            private.billing_service.save(update_fields=["rate"])
            self.bed_a.accommodation_type = private
            self.bed_a.save(update_fields=["accommodation_type"])
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
            start = facility_time.combine_local(facility_time.local_date() - timedelta(days=3))
            accommodation.open_stay(admission, self.bed_a, start)

            now = facility_time.combine_local(facility_time.local_date()) + timedelta(hours=8)
            raised = accommodation.charge_nights(now=now)
            raised_again = accommodation.charge_nights(now=now)
            nights = list(
                BedNight.objects.filter(admission=admission)
                .select_related("charge")
                .order_by("night")
            )

            self.assertEqual(raised, 3)
            self.assertEqual(raised_again, 0)
            self.assertEqual(len(nights), 3)
            self.assertTrue(all(n.charge_id is not None for n in nights))
            self.assertTrue(all(n.accommodation_type_id == private.id for n in nights))
            self.assertTrue(all(str(n.charge.unit_price) == "5000.00" for n in nights))

    def test_a_discharge_signed_during_the_run_stops_the_next_night_charge(self):
        """The run reads its stays once; a discharge signed after that read must
        still stop nights after it from being charged."""
        from datetime import timedelta
        from unittest import mock

        from apps.care_pathway import facility_time

        from . import accommodation
        from .models import BedNight, BedStay

        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            start = facility_time.combine_local(facility_time.local_date() - timedelta(days=3))
            accommodation.open_stay(admission, self.bed_a, start)
            discharged = start + timedelta(hours=30)  # after the first midnight only
            real_nights = accommodation._nights

            def discharge_mid_run(stay, now):
                BedStay.all_objects.filter(pk=stay.pk).update(ended_at=discharged)
                return real_nights(stay, now)

            now = facility_time.combine_local(facility_time.local_date()) + timedelta(hours=8)
            with mock.patch.object(accommodation, "_nights", discharge_mid_run):
                accommodation.charge_nights(now=now)
            self.assertEqual(BedNight.objects.filter(admission=admission).count(), 1)

    def test_beat_task_charges_nights_with_no_tenant_context(self):
        """The beat worker has no tenant set. RLS must not hide every stay from it."""
        from datetime import timedelta

        from apps.care_pathway import facility_time
        from apps.tenancy.context import clear_tenant_context

        from . import accommodation, tasks
        from .models import BedNight

        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            start = facility_time.combine_local(facility_time.local_date() - timedelta(days=2))
            accommodation.open_stay(admission, self.bed_a, start)

        clear_tenant_context()
        raised = tasks.charge_bed_nights()

        self.assertGreaterEqual(raised, 2)
        with platform_admin_context():
            self.assertGreaterEqual(BedNight.objects.filter(admission=admission).count(), 2)

    def test_unpriced_or_typeless_bed_records_night_without_charge(self):
        from datetime import timedelta

        from apps.care_pathway import facility_time

        from . import accommodation
        from .models import BedNight

        with platform_admin_context():
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            self.bed_a.status = "OCCUPIED"
            self.bed_a.save(update_fields=["status"])
            start = facility_time.combine_local(facility_time.local_date() - timedelta(days=1))
            accommodation.open_stay(admission, self.bed_a, start)
            now = facility_time.combine_local(facility_time.local_date()) + timedelta(hours=8)
            accommodation.charge_nights(now=now)
            night = BedNight.objects.get(admission=admission)
        self.assertIsNone(night.charge_id)
        self.assertIsNone(night.accommodation_type_id)

    def test_close_stay_voids_uncharged_invoice_nights_after_discharge(self):
        from datetime import timedelta
        from decimal import Decimal

        from apps.billing.models import Invoice, InvoiceLine
        from apps.care_pathway import facility_time

        from . import accommodation
        from .models import AccommodationType, BedNight

        with platform_admin_context():
            accommodation.seed_types(self.org.id)
            kind = AccommodationType.objects.get(organization=self.org, name="Shared room")
            kind.billing_service.rate = Decimal("2000.00")
            kind.billing_service.save(update_fields=["rate"])
            self.bed_a.accommodation_type = kind
            self.bed_a.save(update_fields=["accommodation_type"])
            admission = Admission.objects.create(
                organization=self.org, patient=self.patient, bed=self.bed_a, admitted_by=self.nurse
            )
            start = facility_time.combine_local(facility_time.local_date() - timedelta(days=3))
            accommodation.open_stay(admission, self.bed_a, start)
            now = facility_time.combine_local(facility_time.local_date()) + timedelta(hours=8)
            accommodation.charge_nights(now=now)
            nights = list(BedNight.objects.filter(admission=admission).order_by("night"))
            # Invoice the first night only.
            invoice = Invoice.objects.create(
                organization=self.org, patient=self.patient, encounter=None, created_by=self.nurse
            )
            InvoiceLine.objects.create(
                organization=self.org,
                invoice=invoice,
                charge_item=nights[0].charge,
                description="Bed-day — Shared room",
                quantity=1,
                unit_price=nights[0].charge.unit_price,
            )
            # Discharge after the first night was counted but before the
            # second midnight was due — nights 2 and 3 were never spent.
            early = facility_time.combine_local(nights[1].night + timedelta(days=1)) - timedelta(
                hours=1
            )
            accommodation.close_stay(admission, early)
            nights = list(
                BedNight.objects.filter(admission=admission)
                .select_related("charge")
                .order_by("night")
            )

        self.assertIsNone(nights[0].charge.voided_at)  # invoiced, kept
        self.assertIsNotNone(nights[1].charge.voided_at)
        self.assertIsNotNone(nights[2].charge.voided_at)
