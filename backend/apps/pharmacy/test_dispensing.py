"""Dispensing against an order: active orders only, the prescriber's quantity,
idempotent retries, movements linked to their dispense, and reversal of a
dispense recorded in error (apps.pharmacy.dispensing)."""

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import PrescriptionItem
from apps.tenancy.context import platform_admin_context

from .models import DispenseRecord, StockMovement
from .tests import PharmacyFixture


class DispensingTests(PharmacyFixture, APITestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="WAIVER")

    def dispense(self, quantity, request_id="", auth=None):
        body = {
            "prescription_item": str(self.prescription_item.id),
            "store": str(self.store.id),
            "quantity_dispensed": quantity,
        }
        if request_id:
            body["client_request_id"] = request_id
        return self.client.post(
            reverse("pharmacy-dispense-list"), body, format="json", **(auth or self.auth)
        )

    def on_hand(self):
        with platform_admin_context():
            self.batch_expiring_soon.refresh_from_db()
            self.batch_expiring_later.refresh_from_db()
        return (
            self.batch_expiring_soon.quantity_on_hand + self.batch_expiring_later.quantity_on_hand
        )

    def set_order(self, **fields):
        with platform_admin_context():
            PrescriptionItem.objects.filter(pk=self.prescription_item.pk).update(**fields)

    def test_only_an_active_order_is_dispensed(self):
        for status, word in (("on-hold", "on hold"), ("stopped", "stopped")):
            self.set_order(status=status)
            response = self.dispense(1)
            self.assertEqual(response.status_code, 400, status)
            self.assertIn(word, str(response.data))
        self.assertEqual(self.on_hand(), 15)

    def test_never_more_than_the_prescriber_ordered(self):
        self.set_order(dispense_quantity=8)
        self.assertEqual(self.dispense(6).status_code, 201)
        over = self.dispense(3)
        self.assertEqual(over.status_code, 400)
        self.assertIn("2 remain", str(over.data))
        self.assertEqual(self.dispense(2).status_code, 201)
        self.assertEqual(self.on_hand(), 7)

    def test_a_retry_with_the_same_request_id_takes_stock_once(self):
        first = self.dispense(7, "press-1")
        self.assertEqual(first.status_code, 201, first.data)
        again = self.dispense(7, "press-1")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(sorted(r["id"] for r in again.data), sorted(r["id"] for r in first.data))
        self.assertEqual(self.on_hand(), 8)

    def test_every_batch_taken_is_a_movement_linked_to_its_dispense(self):
        records = self.dispense(7).data
        self.assertEqual(len(records), 2)  # 5 from the earlier batch, 2 from the later
        with platform_admin_context():
            for row in records:
                movement = StockMovement.objects.get(dispense_record_id=row["id"])
                self.assertEqual(movement.movement_type, "DISPENSE")
                self.assertEqual(movement.quantity, -row["quantity_dispensed"])

    def test_an_order_on_the_bill_covers_its_quantity_and_more_is_charged(self):
        """Audit 2026-12-07: every dispense after the bill line went uncharged."""
        from apps.care_pathway.models import BillingService, ChargeItem

        with platform_admin_context():
            line = BillingService.objects.create(
                organization=self.org, name="Fluoxetine", rate="10.00"
            )
            ChargeItem.objects.create(
                organization=self.org,
                patient=self.patient,
                service=line,
                quantity=2,
                unit_price="10.00",
                prescription_item=self.prescription_item,
            )
        self.assertEqual(self.dispense(2).status_code, 201)
        self.assertEqual(self.dispense(3).status_code, 201)
        with platform_admin_context():
            extra = ChargeItem.objects.filter(dispense_record__isnull=False)
            self.assertEqual([(c.quantity, c.service_id) for c in extra], [(3, line.id)])

    def test_a_dispense_in_error_goes_back_to_its_batch_and_its_charge_is_voided(self):
        from apps.care_pathway.models import BillingService, ChargeItem
        from apps.sysadmin_audit.models import AuditLogEntry

        with platform_admin_context():
            BillingService.objects.create(
                organization=self.org, name="Fluoxetine", rate="10.00", drug=self.drug
            )
        record = self.dispense(3).data[0]
        url = reverse("pharmacy-dispense-reverse", args=[record["id"]])
        self.assertEqual(
            self.client.post(url, {"reason": "x"}, format="json", **self.auth).status_code, 400
        )
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(
            self.client.post(url, {"reason": "Wrong client"}, format="json", **other).status_code,
            403,
        )
        done = self.client.post(
            url, {"reason": "Recorded against the wrong order"}, format="json", **self.auth
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertTrue(done.data["reversed_at"])
        self.assertEqual(self.on_hand(), 15)
        again = self.client.post(url, {"reason": "Again, by mistake"}, format="json", **self.auth)
        self.assertEqual(again.status_code, 400)
        with platform_admin_context():
            self.assertEqual(
                StockMovement.objects.get(
                    dispense_record_id=record["id"], movement_type="DISPENSE_REVERSAL"
                ).quantity,
                3,
            )
            self.assertIsNotNone(ChargeItem.objects.get(dispense_record_id=record["id"]).voided_at)
            self.assertTrue(DispenseRecord.objects.filter(pk=record["id"]).exists())
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    object_id=record["id"], field_diff__charge="voided"
                ).exists()
            )
        # A reversed dispense no longer counts against the ordered quantity.
        self.set_order(dispense_quantity=3)
        self.assertEqual(self.dispense(3).status_code, 201)

    def test_a_reversal_is_limited_to_a_day_and_a_controlled_drug_needs_a_second_person(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.accounts.models import Role, User

        late = self.dispense(1).data[0]
        with platform_admin_context():
            DispenseRecord.objects.filter(pk=late["id"]).update(
                dispensed_at=timezone.now() - timedelta(hours=25)
            )
        response = self.client.post(
            reverse("pharmacy-dispense-reverse", args=[late["id"]]),
            {"reason": "Found on the counter"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.set_order(controlled_drug=True)
        record = self.dispense(1).data[0]
        url = reverse("pharmacy-dispense-reverse", args=[record["id"]])
        body = {"reason": "Recorded against the wrong order"}
        self.assertEqual(self.client.post(url, body, format="json", **self.auth).status_code, 403)
        with platform_admin_context():
            second = User.objects.create_user(
                email="second@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            second.roles.add(Role.objects.get(name="Pharmacist", organization=None))
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(second)[0]}"}
        self.assertEqual(self.client.post(url, body, format="json", **other).status_code, 200)
