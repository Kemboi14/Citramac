"""Course length (an order that ends) and depot injections (interval orders, the
depots-due list, recording a dose in clinic) — guide.md 2026-12-09."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.clinical_encounter.models import PrescriptionItem, PrescriptionStatusChange
from apps.dha_interop.fhir_validation.validator import validate_bundle
from apps.dha_interop.models import NationalDrugIndex
from apps.ipd_ward.models import Admission, Bed, MedicationAdministration, Ward
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from . import facility_time
from . import interventions as iv
from .medication_orders import complete_finished_courses
from .test_medication_orders import MedicationOrderStatusTests
from .test_modules_v4 import ModulesTestCase


class OrderTestCase(ModulesTestCase):
    """The order helpers of MedicationOrderStatusTests, without running its tests again."""

    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.drug = NationalDrugIndex.objects.create(
                code="TEST-DRUG-1", generic_name="Testamine"
            )

    order = MedicationOrderStatusTests.order
    change = MedicationOrderStatusTests.change
    item = MedicationOrderStatusTests.item


class CourseLengthTests(OrderTestCase):
    def test_a_course_ends_its_length_after_it_was_placed(self):
        row = self.order(duration_days=7)
        with platform_admin_context():
            item = PrescriptionItem.objects.select_related("prescription").get(pk=row["id"])
        self.assertEqual(item.ends_at, item.prescription.prescribed_at + timedelta(days=7))
        self.assertEqual(row["duration_days"], 7)
        # No dose time at or after the end.
        last_day = item.ends_at - timedelta(hours=1)
        self.assertTrue(all(t < item.ends_at for t in iv.slot_times(item, last_day)))
        self.assertEqual(iv.slot_times(item, item.ends_at + timedelta(days=1)), [])

    def test_course_length_is_checked(self):
        for bad in (0, 400, "seven"):
            response = self.as_(
                self.psych_auth,
                "care-prescribing",
                {
                    "drug": self.drug.code,
                    "dose": "5 mg",
                    "route": "ORAL",
                    "frequency": "BD",
                    "duration_days": bad,
                },
            )
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn("duration_days", response.data)
        stat = self.as_(
            self.psych_auth,
            "care-prescribing",
            {
                "drug": self.drug.code,
                "dose": "5 mg",
                "route": "ORAL",
                "frequency": "Stat (once)",
                "duration_days": 3,
            },
        )
        self.assertEqual(stat.status_code, 400)
        # Blank: runs until stopped, as before.
        self.assertIsNone(self.item(self.order()["id"]).ends_at)

    def test_an_ended_course_is_completed_and_refused_until_then(self):
        row = self.order(duration_days=3)
        item = self.item(row["id"])
        with platform_admin_context():
            PrescriptionItem.all_objects.filter(pk=item.pk).update(
                ends_at=timezone.now() - timedelta(minutes=1)
            )
        held = self.change(row["id"], "hold", reason="drughigh", note="Awaiting the level")
        self.assertEqual(held.status_code, 400)
        self.assertIn("course ended", str(held.data))
        with platform_admin_context():
            self.assertEqual(complete_finished_courses(), 1)
            self.assertEqual(complete_finished_courses(), 0)
            change = PrescriptionStatusChange.objects.get(item_id=row["id"], to_status="completed")
        self.assertEqual(self.item(row["id"]).status, "completed")
        self.assertIsNone(change.changed_by_id)
        self.assertEqual(change.reason_text, "Course complete")
        self.assertEqual(self.change(row["id"], "resume").status_code, 400)

    def test_the_record_copy_carries_the_course_and_its_completion(self):
        from apps.compliance.export import _fhir_bundle

        row = self.order(duration_days=5)
        with platform_admin_context():
            PrescriptionItem.all_objects.filter(pk=row["id"]).update(
                ends_at=timezone.now() - timedelta(minutes=1)
            )
            complete_finished_courses()
            bundle = _fhir_bundle(self.patient())
        validate_bundle(bundle)
        resources = [e["resource"] for e in bundle["entry"]]
        request = next(r for r in resources if r.get("id") == row["id"])
        self.assertEqual(request["status"], "completed")
        self.assertEqual(
            request["dosageInstruction"][0]["timing"]["repeat"]["boundsDuration"],
            {"value": 5, "unit": "d", "system": "http://unitsofmeasure.org", "code": "d"},
        )
        provenance = next(
            r
            for r in resources
            if r["resourceType"] == "Provenance"
            and r["activity"]["text"] == "Medication order course completed"
        )
        self.assertEqual(provenance["agent"][0]["who"]["display"], row["prescribed_by"])


class DepotTests(OrderTestCase):
    def depot(self, first_due_on=None, **over):
        due = first_due_on or facility_time.local_date()
        return self.order(
            frequency="Every 4 weeks", route="IM", first_due_on=due.isoformat(), **over
        )

    def due(self):
        response = self.client.get(reverse("care-depots-due"), **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["due"]

    def give(self, row, **body):
        return self.client.post(
            reverse("care-depot-administer", args=[self.pid, row["id"]]),
            {"outcome": "ADMINISTERED", **body},
            format="json",
            **self.auth,
        )

    def test_a_depot_needs_its_first_due_date(self):
        response = self.as_(
            self.psych_auth,
            "care-prescribing",
            {"drug": self.drug.code, "dose": "100 mg", "route": "IM", "frequency": "Every 4 weeks"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("first_due_on", response.data)
        far = facility_time.local_date() + timedelta(days=400)
        response = self.as_(
            self.psych_auth,
            "care-prescribing",
            {
                "drug": self.drug.code,
                "dose": "100 mg",
                "route": "IM",
                "frequency": "Every 4 weeks",
                "first_due_on": far.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_due_list_then_given_in_clinic_moves_the_next_due_date(self):
        today = facility_time.local_date()
        row = self.depot()
        self.assertEqual((row["interval_days"], row["next_due_on"]), (28, today))
        [due] = self.due()
        self.assertEqual((due["order"], due["days_overdue"]), (row["id"], 0))
        with platform_admin_context():
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_VIEW, object_id=str(self.pid)
                ).exists()
            )
        given = self.give(row)
        self.assertEqual(given.status_code, 201, given.data)
        self.assertEqual(given.data["next_due_on"], today + timedelta(days=28))
        with platform_admin_context():
            entry = MedicationAdministration.objects.get(pk=given.data["entry"])
        self.assertIsNone(entry.admission_id)
        self.assertEqual(str(entry.patient_id), str(self.pid))
        self.assertIsNotNone(entry.encounter_id)
        self.assertEqual(entry.status, "ADMINISTERED")
        self.assertEqual(self.due(), [])
        # A second "given" the same day is refused as a duplicate.
        again = self.give(row)
        self.assertEqual(again.status_code, 400)
        self.assertIn("already", str(again.data))

    def test_overdue_declined_then_given_later(self):
        row = self.depot(first_due_on=facility_time.local_date() - timedelta(days=3))
        [due] = self.due()
        self.assertEqual(due["days_overdue"], 3)
        self.assertEqual(self.give(row, outcome="REFUSED").status_code, 400)
        declined = self.give(row, outcome="REFUSED", notes="Wants to talk to the doctor first")
        self.assertEqual(declined.status_code, 201, declined.data)
        # Still due (nothing given), and a later dose is a new row.
        self.assertEqual(len(self.due()), 1)
        given = self.give(row)
        self.assertEqual(given.status_code, 201, given.data)
        self.assertNotEqual(given.data["entry"], declined.data["entry"])
        self.assertEqual(self.due(), [])

    def test_an_admitted_clients_depot_is_charted_on_the_ward_mar(self):
        row = self.depot()
        with platform_admin_context():
            item = self.item(row["id"])
            ward = Ward.objects.create(organization=self.org, name="Ward")
            bed = Bed.objects.create(organization=self.org, ward=ward, bed_number="1")
            Admission.objects.create(
                organization=self.org,
                patient=self.patient(),
                bed=bed,
                admitted_by=self.nurse,
                encounter=item.prescription.encounter,
                admitted_at=item.prescription.prescribed_at - timedelta(minutes=5),
            )
        refused = self.give(row)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("ward MAR", str(refused.data))
        mar = self.client.get(reverse("care-mar", args=[self.pid]), **self.auth).data
        order = next(o for o in mar["orders"] if o["id"] == row["id"])
        [slot] = order["slots"]
        charted = self.client.post(
            reverse("care-mar-order-administer", args=[self.pid, row["id"]]),
            {"outcome": "ADMINISTERED", "slot": slot["time"].isoformat()},
            format="json",
            **self.auth,
        )
        self.assertEqual(charted.status_code, 201, charted.data)
        order = next(o for o in charted.data["orders"] if o["id"] == row["id"])
        self.assertEqual([s["state"] for s in order["slots"]], ["given"])
        self.assertEqual(order["next_due_on"], facility_time.local_date() + timedelta(days=28))

    def test_only_clinical_staff_see_the_list(self):
        response = self.client.get(reverse("care-depots-due"), **self.clerk_auth)
        self.assertEqual(response.status_code, 403)


class StructuredDoseTests(OrderTestCase):
    def test_an_amount_and_ucum_unit_write_the_dose(self):
        row = self.order(dose="", dose_value="2.5", dose_unit="mg")
        self.assertEqual(row["dose"], "2.5 milligram")
        self.assertEqual((str(row["dose_value"]), row["dose_unit"]), ("2.500", "mg"))
        # Text alone still works (units outside the set: capsules, drops, puffs).
        # A second order of the same medicine is a duplicate warning to acknowledge.
        self.assertEqual(self.order(dose="2 capsules", acknowledged_warnings=True)["dose_unit"], "")

    def test_the_unit_and_amount_are_checked(self):
        for body in (
            {"dose_value": "5", "dose_unit": "capsule"},
            {"dose_value": "5"},
            {"dose_value": "0", "dose_unit": "mg"},
            {"dose_value": "abc", "dose_unit": "mg"},
            {"dose_value": "1.0005", "dose_unit": "mg"},
        ):
            response = self.as_(
                self.psych_auth,
                "care-prescribing",
                {"drug": self.drug.code, "route": "ORAL", "frequency": "BD", **body},
            )
            self.assertEqual(response.status_code, 400, body)

    def test_the_record_copy_carries_the_dose_quantity(self):
        from apps.compliance.export import _fhir_bundle

        row = self.order(dose="", dose_value="1", dose_unit="{tbl}")
        with platform_admin_context():
            bundle = _fhir_bundle(self.patient())
        validate_bundle(bundle)
        request = next(
            e["resource"] for e in bundle["entry"] if e["resource"].get("id") == row["id"]
        )
        self.assertEqual(
            request["dosageInstruction"][0]["doseAndRate"][0]["doseQuantity"],
            {"value": 1, "unit": "tablets", "system": "http://unitsofmeasure.org", "code": "{tbl}"},
        )
