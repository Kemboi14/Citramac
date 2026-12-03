from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter
from apps.dha_interop.models import LoincCodeIndex
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .models import LabOrder, LabResult, LabSpecimen


class LimsTests(APITestCase):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.4 — Module 4 QC gate."""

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
            self.encounter = Encounter.objects.create(organization=self.org, patient=self.patient)
            self.loinc = LoincCodeIndex.objects.get(code="2345-7")

            self.clinician = User.objects.create_user(
                email="clinician@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.clinician.roles.add(Role.objects.get(name="Doctor", organization__isnull=True))
            self.lab_tech = User.objects.create_user(
                email="labtech@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.lab_tech.roles.add(
                Role.objects.get(name="Lab Technician", organization__isnull=True)
            )

            self.lab_order = LabOrder.objects.create(
                organization=self.org,
                encounter=self.encounter,
                loinc_code=self.loinc,
                ordered_by=self.clinician,
            )
            self.specimen = LabSpecimen.objects.create(
                organization=self.org, lab_order=self.lab_order, collected_by=self.lab_tech
            )
            self.result = LabResult.objects.create(
                organization=self.org,
                lab_order=self.lab_order,
                specimen=self.specimen,
                result_value="98",
                unit="mg/dL",
                recorded_by=self.clinician,
            )

        self.access_clinician, _ = issue_tokens(self.clinician)
        self.access_lab_tech, _ = issue_tokens(self.lab_tech)

    def _auth(self, token):
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_specimen_barcode_is_auto_generated(self):
        self.assertTrue(self.specimen.barcode.startswith("SPEC-"))

    def test_clinician_cannot_see_unvalidated_result_value(self):
        response = self.client.get(
            reverse("lab-result-detail", args=[self.result.id]), **self._auth(self.access_clinician)
        )
        self.assertEqual(response.status_code, 404)  # filtered out of queryset entirely

    def test_clinician_list_excludes_unvalidated_results(self):
        response = self.client.get(reverse("lab-result-list"), **self._auth(self.access_clinician))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

    def test_lab_technician_sees_unvalidated_result_value(self):
        response = self.client.get(
            reverse("lab-result-detail", args=[self.result.id]), **self._auth(self.access_lab_tech)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["result_value"], "98")

    def test_validate_action_flips_result_and_order_status(self):
        response = self.client.post(
            reverse("lab-result-validate", args=[self.result.id]),
            **self._auth(self.access_lab_tech),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_validated"])
        with platform_admin_context():
            self.lab_order.refresh_from_db()
        self.assertEqual(self.lab_order.status, "RESULT_VALIDATED")

    def test_clinician_cannot_validate_a_result(self):
        response = self.client.post(
            reverse("lab-result-validate", args=[self.result.id]),
            **self._auth(self.access_clinician),
        )
        self.assertEqual(response.status_code, 403)
        with platform_admin_context():
            self.result.refresh_from_db()
        self.assertFalse(self.result.is_validated)

    def test_validated_result_and_order_status_cannot_be_rewritten(self):
        self.client.post(
            reverse("lab-result-validate", args=[self.result.id]),
            **self._auth(self.access_lab_tech),
        )
        edit = self.client.patch(
            reverse("lab-result-detail", args=[self.result.id]),
            {"result_value": "12"},
            format="json",
            **self._auth(self.access_lab_tech),
        )
        self.assertEqual(edit.status_code, 400)
        order = self.client.patch(
            reverse("lab-order-detail", args=[self.lab_order.id]),
            {"status": "ORDERED"},
            format="json",
            **self._auth(self.access_clinician),
        )
        with platform_admin_context():
            self.lab_order.refresh_from_db()
        self.assertEqual(self.lab_order.status, "RESULT_VALIDATED", order.status_code)

    def test_an_orders_client_and_test_are_fixed_and_only_lab_or_clinical_staff_read(self):
        with platform_admin_context():
            other = Encounter.objects.create(organization=self.org, patient=self.patient)
            clerk = User.objects.create_user(
                email="clerk@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        moved = self.client.patch(
            reverse("lab-order-detail", args=[self.lab_order.id]),
            {"encounter": str(other.id)},
            format="json",
            **self._auth(self.access_clinician),
        )
        self.assertEqual(moved.status_code, 400)
        clerk_auth = self._auth(issue_tokens(clerk)[0])
        for name in ("lab-order-list", "lab-specimen-list", "lab-result-list"):
            self.assertEqual(self.client.get(reverse(name), **clerk_auth).status_code, 403, name)

    def test_clinician_sees_result_after_validation(self):
        with platform_admin_context():
            self.result.is_validated = True
            self.result.save(update_fields=["is_validated"])
        response = self.client.get(
            reverse("lab-result-detail", args=[self.result.id]), **self._auth(self.access_clinician)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["result_value"], "98")

    def test_ordering_a_test_is_never_blocked_by_payment(self):
        # Owner decision 2026-11-30: payment is checked when the sample is
        # collected (apps.billing tests), never when the test is ordered.
        response = self.client.post(
            reverse("lab-order-list"),
            {"encounter": str(self.encounter.id), "loinc_code": self.loinc.code},
            format="json",
            **self._auth(self.access_clinician),
        )
        self.assertEqual(response.status_code, 201, response.data)


class LabWorkflowTests(LimsTests):
    """Owner decisions 2026-11-30: priority and reason, cancel, rejected samples,
    corrected results, four-eyes validation, abnormal / critical results notified."""

    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.patient.payer = "WAIVER"  # cleared: collection is never held for payment here
            self.patient.save(update_fields=["payer"])
            self.lab_tech2 = User.objects.create_user(
                email="labtech2@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.lab_tech2.roles.add(
                Role.objects.get(name="Lab Technician", organization__isnull=True)
            )
        self.access_lab_tech2, _ = issue_tokens(self.lab_tech2)

    def post(self, name, token, body=None, *args):
        return self.client.post(
            reverse(name, args=args), body or {}, format="json", **self._auth(token)
        )

    def new_order(self, **body):
        response = self.post(
            "lab-order-list",
            self.access_clinician,
            {"encounter": str(self.encounter.id), "loinc_code": self.loinc.code, **body},
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def collect(self, order_id, token=None):
        return self.post(
            "lab-specimen-list", token or self.access_lab_tech, {"lab_order": order_id}
        )

    def enter(self, order_id, specimen_id=None, token=None, **body):
        return self.post(
            "lab-result-list",
            token or self.access_lab_tech,
            {"lab_order": order_id, "specimen": specimen_id, "result_value": "5", **body},
        )

    def test_priority_and_reason_are_recorded_and_priority_is_served(self):
        order_id = self.new_order(priority="stat", reason="Suspected lithium toxicity")
        with platform_admin_context():
            order = LabOrder.objects.get(pk=order_id)
        self.assertEqual((order.priority, order.reason), ("stat", "Suspected lithium toxicity"))
        bad = self.post(
            "lab-order-list",
            self.access_clinician,
            {"encounter": str(self.encounter.id), "loinc_code": self.loinc.code, "priority": "now"},
        )
        self.assertEqual(bad.status_code, 400)
        default_id = self.new_order()
        with platform_admin_context():
            default = LabOrder.objects.get(pk=default_id)
        self.assertEqual(default.priority, "routine")

    def test_an_order_without_a_result_is_cancelled_with_a_reason(self):
        order_id = self.new_order()
        self.assertEqual(
            self.post("lab-order-cancel", self.access_clinician, {}, order_id).status_code, 400
        )
        done = self.post(
            "lab-order-cancel", self.access_clinician, {"reason": "Ordered in error"}, order_id
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(
            (done.data["status"], done.data["cancel_reason"]), ("CANCELLED", "Ordered in error")
        )
        self.assertEqual(self.collect(order_id).status_code, 400)
        self.assertEqual(
            self.post(
                "lab-order-cancel", self.access_clinician, {"reason": "again"}, order_id
            ).status_code,
            400,
        )
        # The fixture's order already has a result: it can't be cancelled.
        with_result = self.post(
            "lab-order-cancel", self.access_clinician, {"reason": "x"}, self.lab_order.id
        )
        self.assertEqual(with_result.status_code, 400)

    def test_cancelling_voids_a_charge_not_yet_invoiced(self):
        from apps.care_pathway.models import BillingService, ChargeItem

        order_id = self.new_order()
        with platform_admin_context():
            service = BillingService.objects.create(organization=self.org, name="Creatinine")
            charge = ChargeItem.objects.create(
                organization=self.org, patient=self.patient, service=service, lab_order_id=order_id
            )
        done = self.post(
            "lab-order-cancel", self.access_clinician, {"reason": "Not needed"}, order_id
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertFalse(done.data["charge_invoiced"])
        with platform_admin_context():
            charge.refresh_from_db()
        self.assertIsNotNone(charge.voided_at)

    def test_a_rejected_sample_is_recollected_and_charged_once(self):
        order_id = self.new_order()
        first = self.collect(order_id)
        self.assertEqual(first.status_code, 201, first.data)
        spec = first.data["id"]
        self.assertEqual(
            self.post(
                "lab-specimen-reject", self.access_lab_tech, {"reason": "ZZ"}, spec
            ).status_code,
            400,
        )
        rejected = self.post(
            "lab-specimen-reject",
            self.access_lab_tech,
            {"reason": "RH", "note": "Grossly haemolysed"},
            spec,
        )
        self.assertEqual(rejected.status_code, 200, rejected.data)
        self.assertEqual(rejected.data["rejected_reason"], "RH")
        with platform_admin_context():
            self.assertEqual(LabOrder.objects.get(pk=order_id).status, "SPECIMEN_REJECTED")
        self.assertEqual(self.enter(order_id, spec).status_code, 400)  # rejected sample
        self.assertEqual(self.enter(order_id).status_code, 400)  # order waits for a new sample
        second = self.collect(order_id)
        self.assertEqual(second.status_code, 201, second.data)
        with platform_admin_context():
            self.assertEqual(LabOrder.objects.get(pk=order_id).status, "SPECIMEN_COLLECTED")
        self.assertEqual(self.enter(order_id, second.data["id"]).status_code, 201)

    def test_whoever_entered_a_result_cannot_validate_it(self):
        order_id = self.new_order()
        spec = self.collect(order_id).data["id"]
        result = self.enter(order_id, spec)
        self.assertEqual(result.status_code, 201, result.data)
        own = self.post("lab-result-validate", self.access_lab_tech, {}, result.data["id"])
        self.assertEqual(own.status_code, 400)
        other = self.post("lab-result-validate", self.access_lab_tech2, {}, result.data["id"])
        self.assertEqual(other.status_code, 200, other.data)

    def test_a_critical_result_tells_the_orderer_once_validated(self):
        from apps.notifications.models import Notification

        order_id = self.new_order()
        spec = self.collect(order_id).data["id"]
        result = self.enter(order_id, spec, interpretation="CRITICAL")
        self.assertTrue(result.data["is_abnormal"])
        with platform_admin_context():
            self.assertFalse(Notification.objects.filter(recipient=self.clinician).exists())
        self.post("lab-result-validate", self.access_lab_tech2, {}, result.data["id"])
        with platform_admin_context():
            notice = Notification.objects.get(recipient=self.clinician)
        self.assertEqual(notice.category, "LAB_RESULT")
        self.assertEqual(notice.severity, "CRITICAL")
        # No test name in the preview: the client and module only.
        self.assertEqual(notice.title, "Critical lab result")
        self.assertEqual(notice.module, "Laboratory")
        self.assertEqual(notice.subject_label, self.patient.get_full_name())
        self.assertNotIn(
            "5", notice.title + notice.body.replace(str(self.patient.get_full_name()), "")
        )
        # A normal result tells no one.
        self.post("lab-result-validate", self.access_lab_tech, {}, self.result.id)
        with platform_admin_context():
            self.assertEqual(Notification.objects.filter(recipient=self.clinician).count(), 1)

    def test_a_validated_result_is_corrected_by_a_new_result(self):
        from apps.care_pathway import labs

        self.post("lab-result-validate", self.access_lab_tech, {}, self.result.id)
        unvalidated_fix = self.post(
            "lab-result-correct",
            self.access_lab_tech,
            {"result_value": "1", "reason": "x"},
            self.result.id,
        )
        self.assertEqual(unvalidated_fix.status_code, 201, unvalidated_fix.data)
        self.assertEqual(
            self.post(
                "lab-result-correct",
                self.access_lab_tech,
                {"result_value": "2", "reason": "y"},
                self.result.id,
            ).status_code,
            400,
        )  # already corrected: correct the latest one
        with platform_admin_context():
            self.assertEqual(LabOrder.objects.get(pk=self.lab_order.pk).status, "RESULT_PENDING")
            original = LabResult.objects.get(pk=self.result.pk)
        self.assertEqual(original.result_value, "98")  # never changed
        corrected_id = unvalidated_fix.data["id"]
        self.assertEqual(str(unvalidated_fix.data["supersedes"]), str(self.result.id))
        # Until the correction is validated, the original is shown, marked.
        with platform_admin_context():
            row = labs.lab_overview(self.patient)["results"][0]
        self.assertEqual((row["value"], row["correction_pending"]), ("98", True))
        self.post("lab-result-validate", self.access_lab_tech2, {}, corrected_id)
        with platform_admin_context():
            rows = labs.lab_overview(self.patient)["results"]
            awaiting = labs.awaiting_acknowledgement_ordered_by(self.clinician)
        self.assertEqual([r["value"] for r in rows], ["1"])
        self.assertEqual(rows[0]["corrects"]["value"], "98")
        self.assertTrue(rows[0]["needs_acknowledging"])  # a correction is always acknowledged
        self.assertEqual([str(r.pk) for r in awaiting], [corrected_id])
