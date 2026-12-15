"""Medication order status after it is placed — hold, resume, stop, entered in
error, replace (apps.care_pathway.medication_orders), its effect on the MAR and
confirmation, and the R4 MedicationRequest / Provenance it maps to."""

import json
from datetime import time, timedelta
from pathlib import Path
from unittest import mock

from django.urls import reverse

from apps.client_registry.models import InsuranceCoverage
from apps.clinical_encounter.models import PrescriptionItem, PrescriptionStatusChange
from apps.dha_interop.fhir_validation.validator import validate_bundle
from apps.dha_interop.models import NationalDrugIndex
from apps.ipd_ward.models import Admission, Bed, Ward
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from . import facility_time
from .models import CosignRequest
from .test_modules_v4 import ModulesTestCase

EXAMPLES = Path(__file__).resolve().parent.parent / "dha_interop" / "fhir_examples"
ORDER_STATUS_EXAMPLES = (
    "medication-routine-national-product",
    "medication-edge-stopped-replaced",
    "medication-omission-entered-in-error",
    "medication-depot-every-4-weeks",
    "medication-edge-course-completed",
)


class MedicationOrderStatusTests(ModulesTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.drug = NationalDrugIndex.objects.create(
                code="TEST-DRUG-1", generic_name="Testamine"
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
        response = self.as_(auth or self.psych_auth, "care-prescribing", body)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["orders"][0]

    def change(self, item_id, action, auth=None, **body):
        return self.client.post(
            reverse("care-prescription-status", args=[item_id]),
            {"action": action, **body},
            format="json",
            **(auth or self.psych_auth),
        )

    def item(self, item_id):
        with platform_admin_context():
            return PrescriptionItem.objects.get(pk=item_id)

    def test_the_reasons_are_hl7s_served_value_set(self):
        served = self.client.get(
            reverse("care-valuesets") + "?ids=medication-order-status-reason", **self.auth
        ).data
        codes = [c["code"] for c in served["medication-order-status-reason"]["concepts"]]
        self.assertIn("sintol", codes)
        self.assertEqual(len(codes), 13)

    def test_a_prescriber_holds_resumes_and_stops_with_a_reason_and_each_change_is_kept(self):
        row = self.order()
        self.assertEqual((row["status"], row["dispense_quantity"]), ("active", None))
        self.assertEqual(
            self.change(row["id"], "hold", note="Awaiting lithium level").status_code, 400
        )
        self.assertEqual(
            self.change(row["id"], "hold", reason="made-up", note="Awaiting level").status_code,
            400,
        )
        self.assertEqual(self.change(row["id"], "hold", reason="drughigh").status_code, 400)
        held = self.change(row["id"], "hold", reason="drughigh", note="Awaiting lithium level")
        self.assertEqual(held.status_code, 200, held.data)
        self.assertEqual(held.data["orders"][0]["status"], "on-hold")
        self.assertEqual(held.data["orders"][0]["status_reason"], "Drug level too high")
        self.assertEqual(
            self.change(row["id"], "hold", reason="drughigh", note="again").status_code, 400
        )
        self.assertEqual(self.change(row["id"], "resume").status_code, 200)
        stopped = self.change(row["id"], "stop", reason="sintol", note="Tremor and nausea")
        self.assertEqual(stopped.data["orders"][0]["status"], "stopped")
        # Stopped is final.
        self.assertEqual(self.change(row["id"], "resume").status_code, 400)
        with platform_admin_context():
            changes = list(
                PrescriptionStatusChange.objects.filter(item_id=row["id"]).values_list(
                    "from_status", "to_status"
                )
            )
            self.assertEqual(
                changes,
                [("active", "on-hold"), ("on-hold", "active"), ("active", "stopped")],
            )
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    object_id=row["id"], field_diff__order_status__to="stopped"
                ).exists()
            )
            change = PrescriptionStatusChange.objects.filter(item_id=row["id"]).first()
        with self.assertRaises(ValueError):
            change.note = "edited"
            change.save()
        self.assertEqual(len(stopped.data["orders"][0]["history"]), 3)

    def test_only_a_prescriber_changes_status_and_only_the_placer_or_a_senior_voids(self):
        row = self.order()
        self.assertEqual(
            self.change(
                row["id"], "stop", self.auth, reason="sintol", note="Side effects"
            ).status_code,
            403,
        )
        # The junior doctor didn't place it and is not a senior.
        self.assertEqual(
            self.change(
                row["id"], "entered_in_error", self.doctor_auth, note="Wrong client"
            ).status_code,
            403,
        )
        self.assertEqual(self.change(row["id"], "entered_in_error", note="x").status_code, 400)
        voided = self.change(row["id"], "entered_in_error", note="Ordered for the wrong client")
        self.assertEqual(voided.status_code, 200, voided.data)
        self.assertEqual(self.item(row["id"]).status, "entered-in-error")

    def test_an_order_that_is_not_active_cannot_be_confirmed_and_its_request_is_withdrawn(self):
        placed = self.as_(
            self.auth,
            "care-prescribing",
            {
                "drug": self.drug.code,
                "dose": "5 mg",
                "route": "ORAL",
                "frequency": "BD",
                "order_type": "TELEPHONE",
                "authorised_by": str(self.psych.pk),
            },
        )
        row = placed.data["orders"][0]
        self.change(row["id"], "stop", reason="clarif", note="Order unclear, re-prescribing")
        with platform_admin_context():
            request = CosignRequest.objects.get(subject_id=row["id"])
        self.assertEqual(request.status, "WITHDRAWN")
        confirm = self.client.post(
            reverse("care-prescription-cosign", args=[row["id"]]), format="json", **self.psych_auth
        )
        self.assertEqual(confirm.status_code, 400)

    def test_a_replacement_stops_the_old_order_and_names_it(self):
        old = self.order()
        new = self.order(dose="10 mg", replaces=old["id"], dispense_quantity=28)
        self.assertEqual((new["replaces"], new["dispense_quantity"]), (old["id"], 28))
        previous = self.item(old["id"])
        self.assertEqual(
            (previous.status, previous.status_reason_code, previous.status_reason_text),
            ("stopped", "", "Replaced by a new order"),
        )
        # A stopped order can't be replaced again, and a bad quantity is refused.
        again = self.as_(
            self.psych_auth,
            "care-prescribing",
            {
                "drug": self.drug.code,
                "dose": "5",
                "route": "ORAL",
                "frequency": "BD",
                "replaces": old["id"],
            },
        )
        self.assertEqual(again.status_code, 400)
        bad = self.as_(
            self.psych_auth,
            "care-prescribing",
            {
                "drug": self.drug.code,
                "dose": "5",
                "route": "ORAL",
                "frequency": "BD",
                "dispense_quantity": 0,
            },
        )
        self.assertEqual(bad.status_code, 400)

    def test_a_held_order_has_no_doses_due_and_cannot_be_given(self):
        # Read the MAR at 05:00 tomorrow, before that day's first TDS dose: an
        # order placed after today's last slot has none today, which is not a hold.
        tomorrow = facility_time.local_date() + timedelta(days=1)
        early = facility_time.combine_local(tomorrow, time(5, 0))
        with mock.patch("django.utils.timezone.now", return_value=early):
            self._held_order_has_no_doses_due()

    def _held_order_has_no_doses_due(self):
        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Ward")
            bed = Bed.objects.create(organization=self.org, ward=ward, bed_number="1")
            Admission.objects.create(
                organization=self.org, patient=self.patient(), bed=bed, admitted_by=self.nurse
            )
        row = self.order(frequency="TDS")
        mar = self.client.get(reverse("care-mar", args=[self.pid]), **self.auth).data
        self.assertTrue(next(o for o in mar["orders"] if o["id"] == row["id"])["slots"])
        self.change(row["id"], "hold", reason="surg", note="Theatre in the morning")
        mar = self.client.get(reverse("care-mar", args=[self.pid]), **self.auth).data
        held = next(o for o in mar["orders"] if o["id"] == row["id"])
        self.assertEqual((held["status"], held["slots"]), ("on-hold", []))
        given = self.client.post(
            reverse("care-mar-order-administer", args=[self.pid, row["id"]]),
            {"outcome": "ADMINISTERED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(given.status_code, 400)
        self.assertIn("on hold", str(given.data))

    def test_the_record_copy_carries_status_reason_quantity_prior_order_and_provenance(self):
        from apps.compliance.export import _fhir_bundle

        old = self.order()
        new = self.order(dose="10 mg", replaces=old["id"], dispense_quantity=28)
        with platform_admin_context():
            bundle = _fhir_bundle(self.patient())
        validate_bundle(bundle)
        resources = [e["resource"] for e in bundle["entry"]]
        requests = {r["id"]: r for r in resources if r["resourceType"] == "MedicationRequest"}
        # Stopped before anything was given or dispensed: R4 "cancelled".
        self.assertEqual(requests[old["id"]]["status"], "cancelled")
        self.assertEqual(requests[old["id"]]["statusReason"], {"text": "Replaced by a new order"})
        self.assertEqual(requests[new["id"]]["dispenseRequest"]["quantity"]["value"], 28)
        self.assertTrue(requests[new["id"]]["priorPrescription"]["reference"].endswith(old["id"]))
        provenance = [r for r in resources if r["resourceType"] == "Provenance"]
        self.assertTrue(
            any(p["activity"]["text"] == "Medication order stopped" for p in provenance)
        )


class FhirR4ConformanceMedicationOrderExamplesTests(ModulesTestCase):
    """The published medication-order examples are valid R4, and every coded
    status reason is one of HL7's medicationrequest-status-reason codes."""

    def test_examples_are_valid_r4_with_hl7_reasons(self):
        import importlib

        from .medication_orders import STATUS_REASON_SYSTEM

        migration = importlib.import_module(
            "apps.care_pathway.migrations.0078_medication_order_status"
        )
        codes = dict(migration.STATUS_REASON[2])
        statuses = []
        for name in ORDER_STATUS_EXAMPLES:
            bundle = json.loads((EXAMPLES / f"{name}.json").read_text())
            validate_bundle(bundle)
            for entry in bundle["entry"]:
                resource = entry["resource"]
                if resource["resourceType"] != "MedicationRequest":
                    continue
                statuses.append(resource["status"])
                for coding in resource.get("statusReason", {}).get("coding", []):
                    self.assertEqual(coding["system"], STATUS_REASON_SYSTEM)
                    self.assertEqual(coding["display"], codes[coding["code"]])
        self.assertTrue({"active", "stopped", "entered-in-error", "completed"} <= set(statuses))
