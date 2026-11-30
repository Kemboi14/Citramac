import uuid
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter, Prescription, PrescriptionItem
from apps.dha_interop.models import NationalDrugIndex
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .fefo import InsufficientStock, dispense_fefo
from .models import DrugStockItem, StockMovement, StockReceipt, Store


class PharmacyFixture:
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
            self.clinician = User.objects.create_user(
                email="clinician@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            # Dispensing needs pharmacy.dispense (the Pharmacist role).
            self.clinician.roles.add(Role.objects.get(name="Pharmacist", organization=None))
            self.other_staff = User.objects.create_user(
                email="reception@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.drug = NationalDrugIndex.objects.create(
                code="TEST-001", generic_name="Fluoxetine", form="Tablet", strength="20mg"
            )
            self.store = Store.objects.create(
                organization=self.org, name="Main Pharmacy", store_type="OUTPATIENT"
            )
            self.batch_expiring_soon = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="A1",
                expiry_date=timezone.localdate() + timedelta(days=30),
                quantity_on_hand=5,
            )
            self.batch_expiring_later = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="A2",
                expiry_date=timezone.localdate() + timedelta(days=365),
                quantity_on_hand=10,
            )
            prescription = Prescription.objects.create(
                organization=self.org, encounter=self.encounter, prescribed_by=self.clinician
            )
            self.prescription_item = PrescriptionItem.objects.create(
                organization=self.org, prescription=prescription, drug=self.drug, dose="20mg"
            )
        self.access, _ = issue_tokens(self.clinician)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}


class PharmacyFefoTests(PharmacyFixture, APITestCase):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.6 — FEFO dispensing + POS gate."""

    def test_fefo_consumes_earliest_expiring_batch_first(self):
        with platform_admin_context():
            consumed = dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=3,
                user=self.clinician,
                organization=self.org,
            )
            self.batch_expiring_soon.refresh_from_db()
        self.assertEqual(len(consumed), 1)
        batch, taken = consumed[0]
        self.assertEqual(batch.id, self.batch_expiring_soon.id)
        self.assertEqual(taken, 3)
        self.assertEqual(self.batch_expiring_soon.quantity_on_hand, 2)

    def test_fefo_spills_into_next_batch_when_first_is_insufficient(self):
        with platform_admin_context():
            consumed = dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=8,
                user=self.clinician,
                organization=self.org,
            )
            self.batch_expiring_soon.refresh_from_db()
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(len(consumed), 2)
        self.assertEqual(self.batch_expiring_soon.quantity_on_hand, 0)
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 7)

    def test_fefo_never_dispenses_an_expired_batch(self):
        with platform_admin_context():
            expired = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="OLD",
                expiry_date=timezone.localdate() - timedelta(days=1),
                quantity_on_hand=50,
            )
            consumed = dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=3,
                user=self.clinician,
                organization=self.org,
            )
            expired.refresh_from_db()
        self.assertEqual(consumed[0][0].id, self.batch_expiring_soon.id)
        self.assertEqual(expired.quantity_on_hand, 50)

    def test_stock_on_hand_changes_only_through_movements(self):
        response = self.client.patch(
            reverse("pharmacy-stock-item-detail", args=[self.batch_expiring_later.id]),
            {"quantity_on_hand": 999},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)

    def test_fefo_raises_when_stock_is_insufficient(self):
        with platform_admin_context(), self.assertRaises(InsufficientStock):
            dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=100,
                user=self.clinician,
                organization=self.org,
            )

    def test_only_a_pharmacist_dispenses_and_a_dispense_is_never_edited(self):
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "quantity_dispensed": 1,
                "store": str(self.store.id),
            },
            format="json",
            **other,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.client.patch(
                reverse("pharmacy-dispense-detail", args=[self.prescription_item.id]),
                {"quantity_dispensed": 9},
                format="json",
                **self.auth,
            ).status_code,
            405,
        )

    def test_dispense_endpoint_blocked_by_pos_gate_with_no_cleared_billing(self):
        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "store": str(self.store.id),
                "quantity_dispensed": 3,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.data["error"]["code"], "BILLING_NOT_CLEARED")

    def test_dispense_endpoint_succeeds_once_billing_is_cleared(self):
        from apps.billing.models import Invoice, InvoiceLine, Payment

        with platform_admin_context():
            invoice = Invoice.objects.create(
                organization=self.org, patient=self.patient, encounter=self.encounter
            )
            InvoiceLine.objects.create(
                organization=self.org,
                invoice=invoice,
                description="Fluoxetine",
                quantity=3,
                unit_price="10.00",
            )
            Payment.objects.create(
                organization=self.org, invoice=invoice, amount="30.00", method="CASH"
            )

        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "store": str(self.store.id),
                "quantity_dispensed": 3,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            self.batch_expiring_soon.refresh_from_db()
        self.assertEqual(self.batch_expiring_soon.quantity_on_hand, 2)

    def test_store_list_endpoint_returns_this_orgs_stores(self):
        """
        Regression test: StoreViewSet must use get_queryset(), not a class-level
        `queryset = Store.objects.all()` — the latter binds the tenant-scoped
        manager's filter at import time (no request context yet), so it would
        return zero rows for every org, forever.
        """
        response = self.client.get(reverse("pharmacy-store-list"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], str(self.store.id))


class StockReceivingTests(PharmacyFixture, APITestCase):
    """Receiving a delivery into a store: one receipt, a RECEIPT movement per line."""

    def _post(self, lines, auth=None, **header):
        body = {
            "store": str(self.store.id),
            "supplier": "KEMSA",
            "reference": "DN-1001",
            "received_on": str(timezone.localdate()),
            "client_request_id": header.pop("client_request_id", str(uuid.uuid4())),
            "lines": lines,
        }
        body.update(header)
        return self.client.post(
            reverse("pharmacy-receipt-list"), body, format="json", **(auth or self.auth)
        )

    def _line(self, batch="B1", days=200, quantity=30, drug=None):
        return {
            "drug": drug or self.drug.code,
            "batch_number": batch,
            "expiry_date": str(timezone.localdate() + timedelta(days=days)),
            "quantity": quantity,
        }

    def test_receiving_opens_a_batch_and_records_the_movement(self):
        response = self._post([self._line()])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["supplier"], "KEMSA")
        self.assertEqual(len(response.data["lines"]), 1)
        with platform_admin_context():
            batch = DrugStockItem.objects.get(store=self.store, batch_number="B1")
            movement = StockMovement.objects.get(stock_item=batch)
        self.assertEqual(batch.quantity_on_hand, 30)
        self.assertEqual(movement.movement_type, "RECEIPT")
        self.assertEqual(str(movement.receipt_id), response.data["id"])

    def test_receiving_an_existing_batch_adds_to_it(self):
        expiry = (self.batch_expiring_later.expiry_date - timezone.localdate()).days
        response = self._post([self._line(batch="a2", days=expiry, quantity=4)])
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 14)

    def test_an_existing_batch_with_another_expiry_is_refused_and_nothing_is_received(self):
        response = self._post([self._line(batch="NEW"), self._line(batch="A2", days=3)])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(response.data["lines"]), 1)
        self.assertTrue(response.data["lines"][0].startswith("Line 2: batch A2"))
        with platform_admin_context():
            self.assertFalse(StockReceipt.objects.exists())
            self.assertFalse(DrugStockItem.objects.filter(batch_number="NEW").exists())
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 10)

    def test_expired_duplicate_and_unknown_lines_are_refused(self):
        response = self._post(
            [
                self._line(batch="X", days=-1),
                self._line(batch="D"),
                self._line(batch="d"),
                self._line(batch="U", drug="NOPE"),
            ]
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            [m.split(":")[0] for m in response.data["lines"]], ["Line 1", "Line 3", "Line 4"]
        )

    def test_a_future_delivery_date_and_bad_quantities_are_refused(self):
        tomorrow = str(timezone.localdate() + timedelta(days=1))
        self.assertEqual(self._post([self._line()], received_on=tomorrow).status_code, 400)
        zero = self._post([self._line(quantity=0)])
        self.assertEqual(zero.status_code, 400)
        self.assertTrue(zero.data["lines"][0].startswith("Line 1: quantity:"), zero.data)
        self.assertEqual(self._post([]).status_code, 400)

    def test_a_retried_submission_is_received_once(self):
        request_id = str(uuid.uuid4())
        first = self._post([self._line()], client_request_id=request_id)
        second = self._post([self._line()], client_request_id=request_id)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["id"], second.data["id"])
        with platform_admin_context():
            self.assertEqual(
                DrugStockItem.objects.get(store=self.store, batch_number="B1").quantity_on_hand,
                30,
            )

    def test_only_pharmacy_staff_receive_and_a_receipt_is_never_edited(self):
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._post([self._line()], auth=other).status_code, 403)
        created = self._post([self._line()])
        url = reverse("pharmacy-receipt-detail", args=[created.data["id"]])
        self.assertEqual(
            self.client.patch(url, {"supplier": "X"}, format="json", **self.auth).status_code,
            405,
        )
        self.assertEqual(self.client.delete(url, **self.auth).status_code, 405)

    def test_receipts_and_stock_filter_by_store(self):
        with platform_admin_context():
            other_store = Store.objects.create(
                organization=self.org, name="Ward store", store_type="WARD"
            )
        self._post([self._line()])
        receipts = self.client.get(
            reverse("pharmacy-receipt-list"), {"store": str(other_store.id)}, **self.auth
        )
        self.assertEqual(receipts.data["count"], 0)
        stock = self.client.get(
            reverse("pharmacy-stock-item-list"), {"store": str(self.store.id)}, **self.auth
        )
        self.assertEqual(stock.data["count"], 3)
