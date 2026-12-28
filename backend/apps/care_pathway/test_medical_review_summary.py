"""Medical review summary: what the record already holds for a medical review,
read-only (care/clients/<id>/medical-review/summary/)."""

import uuid
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import AllergyRecord, Patient
from apps.clinical_encounter.models import DiagnosisCode, Prescription, PrescriptionItem
from apps.dha_interop.models import IcdCodeIndex, LoincCodeIndex, NationalDrugIndex
from apps.lims.models import LabOrder, LabResult
from apps.tenancy.context import platform_admin_context

from . import services
from .models import MedicationHistoryEntry
from .test_intake import IntakeTestCase

VITALS = {
    "v_sbp": "128",
    "v_dbp": "82",
    "v_hr": "88",
    "v_measured_at": "2026-11-13T08:15",
    "v_source": "here",
}


class MedicalReviewSummaryTests(IntakeTestCase):
    def summary(self, auth=None):
        return self.client.get(
            reverse("care-medical-review-summary", args=[self.pid]), **(auth or self.auth)
        )

    def test_before_intake_it_shows_triage_vitals_and_says_no_signed_intake(self):
        self.sign_triage(**VITALS)
        response = self.summary()
        self.assertEqual(response.status_code, 200, response.data)
        vitals = response.data["vitals"]
        self.assertEqual((vitals["systolic_bp"], vitals["heart_rate"]), (128, 88))
        self.assertIn("score", vitals["ews"])
        self.assertEqual(response.data["intake"], {"signed_at": None, "history": []})
        self.assertEqual(response.data["medicines"], [])

    def test_no_vitals_is_shown_as_none_not_an_empty_set(self):
        response = self.summary()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["vitals"])

    def test_signed_intake_history_allergies_and_reported_medicines(self):
        self.draft()
        self.complete_required()  # records Sertraline in the medication history
        self.save(
            sections={
                "pres": {"own": "Low mood for two months"},
                "mse": {"mood": "Low", "thought_content": "No abnormality"},
                "medical": {"history": "Appendicectomy 2015"},
            }
        )
        signed = self.sign_intake()
        self.assertEqual(signed.status_code, 200, signed.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            AllergyRecord.objects.create(
                organization=self.org, patient=patient, substance="Penicillin", reaction="Rash"
            )
            MedicationHistoryEntry.objects.create(
                organization=self.org,
                patient=patient,
                name="Old medicine",
                superseded_at=patient.registered_at,
            )

        data = self.summary().data
        self.assertIsNotNone(data["intake"]["signed_at"])
        self.assertIn(
            {
                "label": "Medical conditions, surgeries, hospitalisations",
                "value": "Appendicectomy 2015",
            },
            data["intake"]["history"],
        )
        self.assertEqual([a["substance"] for a in data["allergies"]], ["Penicillin"])
        # Current entries only: a superseded medication-history row is not shown.
        self.assertEqual([m["name"] for m in data["reported_medicines"]], ["Sertraline"])

    def encounter(self):
        patient = Patient.objects.get(pk=self.pid)
        episode = services.get_or_open_episode(patient, self.nurse)
        return services.clinical_encounter_for(patient, episode, self.nurse)

    def test_only_current_medicines_are_shown_with_their_status(self):
        with platform_admin_context():
            prescription = Prescription.objects.create(
                organization=self.org, encounter=self.encounter(), prescribed_by=self.nurse
            )
            past = timezone.now() - timedelta(days=1)
            for name, status, ends_at in (
                ("Runningamine", "active", None),
                ("Heldamine", "on-hold", None),
                ("Stoppedamine", "stopped", None),
                ("Erroramine", "entered-in-error", None),
                ("Donemine", "completed", past),
                # Ended, but not yet marked completed by the sweep.
                ("Endedamine", "active", past),
            ):
                PrescriptionItem.objects.create(
                    organization=self.org,
                    prescription=prescription,
                    drug=NationalDrugIndex.objects.create(code=f"T-{name}", generic_name=name),
                    dose="5 mg",
                    status=status,
                    ends_at=ends_at,
                )
        response = self.summary()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            {m["drug"]: m["status"] for m in response.data["medicines"]},
            {"Runningamine": "active", "Heldamine": "on-hold"},
        )

    def test_labs_show_validated_results_and_name_the_tests_still_awaited(self):
        with platform_admin_context():
            encounter = self.encounter()

            def order(name, status):
                code, _ = LoincCodeIndex.objects.get_or_create(
                    code=f"T-{name}", defaults={"description": name}
                )
                return LabOrder.objects.create(
                    organization=self.org, encounter=encounter, loinc_code=code, status=status
                )

            def result(name, days_ago, validated=True, abnormal=False):
                return LabResult.objects.create(
                    organization=self.org,
                    lab_order=order(name, "RESULT_VALIDATED" if validated else "RESULT_PENDING"),
                    result_value="1",
                    is_validated=validated,
                    is_abnormal=abnormal,
                    recorded_at=timezone.now() - timedelta(days=days_ago),
                )

            # Older than ten normal results, but nobody has acknowledged it.
            result("Old abnormal", 30, abnormal=True)
            for n in range(11):
                result(f"Normal {n}", n)
            result("Unvalidated", 0, validated=False)
            order("Cancelled test", "CANCELLED")
        response = self.summary()
        self.assertEqual(response.status_code, 200, response.data)
        labs = response.data["labs"]
        names = [r["name"] for r in labs["results"]]
        self.assertEqual(len(names), 10)
        self.assertEqual(names[0], "Old abnormal")
        self.assertTrue(labs["results"][0]["needs_acknowledging"])
        self.assertNotIn("Unvalidated", names)
        self.assertEqual([o["name"] for o in labs["pending"]], ["Unvalidated"])

    def test_diagnoses_are_primary_first_without_ruled_out_or_error(self):
        with platform_admin_context():
            encounter = self.encounter()
            for name, primary, certainty in (
                ("Main", True, "CONFIRMED"),
                ("Possible", False, "DIFFERENTIAL"),
                ("Excluded", False, "RULED_OUT"),
                ("Mistake", False, "ENTERED_IN_ERROR"),
            ):
                code, _ = IcdCodeIndex.objects.get_or_create(
                    code=f"T-{name}", defaults={"description": name}
                )
                DiagnosisCode.objects.create(
                    organization=self.org,
                    encounter=encounter,
                    icd11_code=code,
                    is_primary=primary,
                    verification_status=certainty,
                )
        rows = self.summary().data["diagnoses"]
        self.assertEqual(
            [(d["name"], d["primary"], d["certainty"], d["status"]) for d in rows],
            [
                ("Main", True, "Confirmed", "Active"),
                ("Possible", False, "Differential", "Active"),
            ],
        )

    def test_only_clinical_staff_may_read_it(self):
        with platform_admin_context():
            clerk = User.objects.create_user(
                email=f"clerk-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
        clerk_auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(clerk)[0]}"}
        self.assertEqual(self.summary(clerk_auth).status_code, 403)
