import uuid
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.care_pathway import facility_time
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter, Prescription, PrescriptionItem
from apps.dha_interop.models import NationalDrugIndex
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .fefo import InsufficientStock, dispense_fefo
from .models import (
    DrugStockItem,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockTake,
    StockTransfer,
    Store,
    SupplierReturn,
)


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

    def test_a_batch_is_never_written_through_the_api(self):
        # Stock on hand, expiry, medicine and store change only through the ledger:
        # an expired batch given a new expiry would be dispensed (review 2026-12-03).
        detail = reverse("pharmacy-stock-item-detail", args=[self.batch_expiring_later.id])
        for body in ({"quantity_on_hand": 999}, {"expiry_date": "2099-01-01"}):
            self.assertEqual(
                self.client.patch(detail, body, format="json", **self.auth).status_code, 405
            )
        created = self.client.post(
            reverse("pharmacy-stock-item-list"),
            {
                "store": str(self.store.id),
                "drug": self.drug.code,
                "batch_number": "X9",
                "expiry_date": "2099-01-01",
                "quantity_on_hand": 500,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 405)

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
                "client_request_id": str(uuid.uuid4()),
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

    def test_dispensing_waits_for_payment_on_a_self_pay_order(self):
        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "client_request_id": str(uuid.uuid4()),
                "store": str(self.store.id),
                "quantity_dispensed": 3,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.data["error"]["code"], "PAYMENT_NOT_CLEARED")
        self.assertEqual(response.data["error"]["clearance"]["basis"], "NOT_ON_BILL")

    def test_dispensing_goes_ahead_once_the_payer_clears_the_order(self):
        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="WAIVER")

        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "client_request_id": str(uuid.uuid4()),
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

    def test_an_ingredient_is_not_received_as_stock(self):
        with platform_admin_context():
            NationalDrugIndex.objects.create(
                code="ING-RCV", generic_name="sertraline", kind="INGREDIENT"
            )
        response = self._post([self._line(drug="ING-RCV")])
        self.assertEqual(response.status_code, 400)
        self.assertIn("ingredient", response.data["lines"][0])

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
        tomorrow = str(facility_time.local_date() + timedelta(days=1))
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


class StockAdjustmentTests(PharmacyFixture, APITestCase):
    """A correction to one batch: a reason, a signed quantity, an ADJUSTMENT movement."""

    def _post(self, auth=None, **overrides):
        body = {
            "stock_item": str(self.batch_expiring_later.id),
            "reason": "COUNT_CORRECTION",
            "quantity": -2,
            "note": "Counted 8 at month-end stock-take.",
            "client_request_id": str(uuid.uuid4()),
        }
        body.update(overrides)
        return self.client.post(
            reverse("pharmacy-adjustment-list"), body, format="json", **(auth or self.auth)
        )

    def _on_hand(self, batch):
        with platform_admin_context():
            batch.refresh_from_db()
        return batch.quantity_on_hand

    def test_a_count_correction_changes_stock_and_writes_the_movement(self):
        response = self._post()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["reason_label"], "Stock count correction")
        self.assertEqual(self._on_hand(self.batch_expiring_later), 8)
        with platform_admin_context():
            movement = StockMovement.objects.get(adjustment_id=response.data["id"])
        self.assertEqual((movement.movement_type, movement.quantity), ("ADJUSTMENT", -2))
        self.assertEqual(self._post(quantity=3).status_code, 201)
        self.assertEqual(self._on_hand(self.batch_expiring_later), 11)

    def test_stock_never_goes_below_zero(self):
        response = self._post(quantity=-11)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Only 10 on hand", str(response.data["quantity"]))
        self.assertEqual(self._on_hand(self.batch_expiring_later), 10)
        with platform_admin_context():
            self.assertFalse(StockAdjustment.objects.exists())

    def test_take_away_reasons_refuse_an_increase_and_zero_is_refused(self):
        for reason in ("DAMAGED", "LOST_OR_STOLEN"):
            self.assertEqual(self._post(reason=reason, quantity=1).status_code, 400)
        self.assertEqual(self._post(reason="DAMAGED", quantity=-1).status_code, 201)
        self.assertEqual(self._post(quantity=0).status_code, 400)
        self.assertEqual(self._post(note="  ").status_code, 400)

    def test_expired_and_destroyed_only_for_an_expired_batch(self):
        self.assertEqual(self._post(reason="EXPIRED_DESTROYED", quantity=-1).status_code, 400)
        with platform_admin_context():
            expired = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="OLD",
                expiry_date=timezone.localdate() - timedelta(days=1),
                quantity_on_hand=4,
            )
        response = self._post(stock_item=str(expired.id), reason="EXPIRED_DESTROYED", quantity=-4)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self._on_hand(expired), 0)

    def test_a_delivery_error_names_the_delivery_that_brought_the_batch_in(self):
        received = self.client.post(
            reverse("pharmacy-receipt-list"),
            {
                "store": str(self.store.id),
                "supplier": "KEMSA",
                "reference": "DN-7",
                "received_on": str(timezone.localdate()),
                "client_request_id": str(uuid.uuid4()),
                "lines": [
                    {
                        "drug": self.drug.code,
                        "batch_number": "R1",
                        "expiry_date": str(timezone.localdate() + timedelta(days=300)),
                        "quantity": 50,
                    }
                ],
            },
            format="json",
            **self.auth,
        )
        with platform_admin_context():
            r1 = DrugStockItem.objects.get(batch_number="R1")
        self.assertEqual(self._post(stock_item=str(r1.id), reason="RECEIPT_ERROR").status_code, 400)
        wrong_batch = self._post(reason="RECEIPT_ERROR", receipt=received.data["id"])
        self.assertEqual(wrong_batch.status_code, 400)
        self.assertEqual(
            self._post(receipt=received.data["id"]).status_code, 400
        )  # a delivery only for a delivery error
        response = self._post(
            stock_item=str(r1.id), reason="RECEIPT_ERROR", quantity=-5, receipt=received.data["id"]
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["receipt_reference"], "DN-7")
        self.assertEqual(self._on_hand(r1), 45)

    def test_a_retry_is_recorded_once_and_an_adjustment_is_never_edited(self):
        request_id = str(uuid.uuid4())
        first = self._post(client_request_id=request_id)
        second = self._post(client_request_id=request_id)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(self._on_hand(self.batch_expiring_later), 8)
        url = reverse("pharmacy-adjustment-detail", args=[first.data["id"]])
        self.assertEqual(
            self.client.patch(url, {"quantity": 1}, format="json", **self.auth).status_code, 405
        )
        self.assertEqual(self.client.delete(url, **self.auth).status_code, 405)

    def test_only_pharmacy_staff_adjust_and_the_list_filters_by_batch(self):
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._post(auth=other).status_code, 403)
        self._post()
        self._post(stock_item=str(self.batch_expiring_soon.id), quantity=-1)
        listed = self.client.get(
            reverse("pharmacy-adjustment-list"),
            {"stock_item": str(self.batch_expiring_soon.id)},
            **self.auth,
        )
        self.assertEqual(listed.data["count"], 1)
        self.assertEqual(listed.data["results"][0]["batch_number"], "A1")


class SupplierReturnTests(PharmacyFixture, APITestCase):
    """Stock sent back to a supplier: one return, a RETURN movement per line."""

    def _post(self, lines, auth=None, **overrides):
        body = {
            "store": str(self.store.id),
            "supplier": "KEMSA",
            "reference": "RN-55",
            "returned_on": str(timezone.localdate()),
            "reason": "DAMAGED",
            "client_request_id": str(uuid.uuid4()),
            "lines": lines,
        }
        body.update(overrides)
        return self.client.post(
            reverse("pharmacy-return-list"), body, format="json", **(auth or self.auth)
        )

    def _line(self, batch, quantity):
        return {"stock_item": str(batch.id), "quantity": quantity}

    def test_a_return_takes_each_line_from_its_batch(self):
        response = self._post(
            [self._line(self.batch_expiring_soon, 5), self._line(self.batch_expiring_later, 3)]
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual([line["quantity"] for line in response.data["lines"]], [5, 3])
        with platform_admin_context():
            self.batch_expiring_soon.refresh_from_db()
            self.batch_expiring_later.refresh_from_db()
            movements = StockMovement.objects.filter(supplier_return_id=response.data["id"])
            self.assertEqual(
                sorted(movements.values_list("movement_type", "quantity")),
                [("RETURN", -5), ("RETURN", -3)],
            )
        self.assertEqual(
            (self.batch_expiring_soon.quantity_on_hand, self.batch_expiring_later.quantity_on_hand),
            (0, 7),
        )

    def test_returning_more_than_on_hand_returns_nothing(self):
        response = self._post(
            [self._line(self.batch_expiring_later, 2), self._line(self.batch_expiring_soon, 6)]
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["lines"], ["Line 2: only 5 on hand in batch A1."])
        with platform_admin_context():
            self.assertFalse(SupplierReturn.objects.exists())
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 10)

    def test_lines_from_another_store_duplicates_and_bad_headers_are_refused(self):
        with platform_admin_context():
            ward = Store.objects.create(organization=self.org, name="Ward", store_type="WARD")
            ward_batch = DrugStockItem.objects.create(
                organization=self.org,
                store=ward,
                drug=self.drug,
                batch_number="W1",
                expiry_date=timezone.localdate() + timedelta(days=100),
                quantity_on_hand=3,
            )
        response = self._post(
            [
                self._line(ward_batch, 1),
                self._line(self.batch_expiring_later, 1),
                self._line(self.batch_expiring_later, 1),
            ]
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual([m.split(":")[0] for m in response.data["lines"]], ["Line 1", "Line 3"])
        line = [self._line(self.batch_expiring_later, 1)]
        tomorrow = str(facility_time.local_date() + timedelta(days=1))
        self.assertEqual(self._post(line, returned_on=tomorrow).status_code, 400)
        self.assertEqual(self._post(line, reason="OTHER").status_code, 400)
        self.assertEqual(self._post(line, reason="OTHER", note="Overstocked").status_code, 201)
        self.assertEqual(self._post([]).status_code, 400)
        zero = self._post([self._line(self.batch_expiring_later, 0)])
        self.assertTrue(zero.data["lines"][0].startswith("Line 1: quantity:"), zero.data)

    def test_an_expired_batch_can_go_back(self):
        with platform_admin_context():
            expired = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="OLD",
                expiry_date=timezone.localdate() - timedelta(days=10),
                quantity_on_hand=6,
            )
        response = self._post([self._line(expired, 6)], reason="EXPIRED")
        self.assertEqual(response.status_code, 201, response.data)

    def test_a_retry_is_returned_once_and_only_pharmacy_staff_return(self):
        request_id = str(uuid.uuid4())
        line = [self._line(self.batch_expiring_later, 4)]
        first = self._post(line, client_request_id=request_id)
        second = self._post(line, client_request_id=request_id)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        with platform_admin_context():
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 6)
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._post(line, auth=other).status_code, 403)
        url = reverse("pharmacy-return-detail", args=[first.data["id"]])
        self.assertEqual(self.client.delete(url, **self.auth).status_code, 405)


class StockTransferTests(PharmacyFixture, APITestCase):
    """Stock moved between stores: TRANSFER_OUT at the source, TRANSFER_IN at the destination."""

    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.ward = Store.objects.create(organization=self.org, name="Ward", store_type="WARD")

    def _post(self, lines, auth=None, **overrides):
        body = {
            "from_store": str(self.store.id),
            "to_store": str(self.ward.id),
            "transferred_on": str(timezone.localdate()),
            "client_request_id": str(uuid.uuid4()),
            "lines": lines,
        }
        body.update(overrides)
        return self.client.post(
            reverse("pharmacy-transfer-list"), body, format="json", **(auth or self.auth)
        )

    def _line(self, batch, quantity):
        return {"stock_item": str(batch.id), "quantity": quantity}

    def test_a_transfer_opens_the_batch_at_the_destination_and_records_both_movements(self):
        response = self._post([self._line(self.batch_expiring_later, 4)])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["lines"][0]["quantity"], 4)
        with platform_admin_context():
            self.batch_expiring_later.refresh_from_db()
            moved = DrugStockItem.objects.get(store=self.ward, batch_number="A2")
            movements = StockMovement.objects.filter(transfer_id=response.data["id"])
            self.assertEqual(
                sorted(movements.values_list("movement_type", "quantity")),
                [("TRANSFER_IN", 4), ("TRANSFER_OUT", -4)],
            )
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 6)
        self.assertEqual(
            (moved.quantity_on_hand, moved.expiry_date, moved.drug_id),
            (4, self.batch_expiring_later.expiry_date, self.drug.code),
        )
        self.assertEqual(self._post([self._line(self.batch_expiring_later, 2)]).status_code, 201)
        with platform_admin_context():
            moved.refresh_from_db()
        self.assertEqual(moved.quantity_on_hand, 6)

    def test_more_than_on_hand_moves_nothing(self):
        response = self._post(
            [self._line(self.batch_expiring_later, 1), self._line(self.batch_expiring_soon, 6)]
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["lines"], ["Line 2: only 5 on hand in batch A1."])
        with platform_admin_context():
            self.assertFalse(StockTransfer.objects.exists())
            self.assertFalse(DrugStockItem.objects.filter(store=self.ward).exists())

    def test_refusals(self):
        with platform_admin_context():
            expired = DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="OLD",
                expiry_date=timezone.localdate() - timedelta(days=1),
                quantity_on_hand=3,
            )
            DrugStockItem.objects.create(
                organization=self.org,
                store=self.ward,
                drug=self.drug,
                batch_number="A1",
                expiry_date=timezone.localdate() + timedelta(days=999),
                quantity_on_hand=0,
            )
        line = [self._line(self.batch_expiring_later, 1)]
        self.assertEqual(self._post(line, to_store=str(self.store.id)).status_code, 400)
        tomorrow = str(facility_time.local_date() + timedelta(days=1))
        self.assertEqual(self._post(line, transferred_on=tomorrow).status_code, 400)
        response = self._post(
            [
                self._line(expired, 1),
                self._line(self.batch_expiring_later, 1),
                self._line(self.batch_expiring_later, 1),
            ]
        )
        self.assertEqual([m.split(":")[0] for m in response.data["lines"]], ["Line 1", "Line 3"])
        wrong_store = self._post(line, from_store=str(self.ward.id), to_store=str(self.store.id))
        self.assertTrue(wrong_store.data["lines"][0].startswith("Line 1: that batch"))
        mismatch = self._post([self._line(self.batch_expiring_soon, 1)])
        self.assertEqual(mismatch.status_code, 400)
        self.assertIn("already in Ward", mismatch.data["lines"][0])
        with platform_admin_context():
            self.batch_expiring_soon.refresh_from_db()
            self.assertFalse(StockTransfer.objects.exists())
        self.assertEqual(self.batch_expiring_soon.quantity_on_hand, 5)

    def test_a_retry_moves_once_both_stores_list_it_and_it_is_never_edited(self):
        request_id = str(uuid.uuid4())
        line = [self._line(self.batch_expiring_later, 3)]
        first = self._post(line, client_request_id=request_id)
        second = self._post(line, client_request_id=request_id)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        with platform_admin_context():
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 7)
        for store in (self.store, self.ward):
            listed = self.client.get(
                reverse("pharmacy-transfer-list"), {"store": str(store.id)}, **self.auth
            )
            self.assertEqual(listed.data["count"], 1)
        url = reverse("pharmacy-transfer-detail", args=[first.data["id"]])
        self.assertEqual(self.client.delete(url, **self.auth).status_code, 405)
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._post(line, auth=other).status_code, 403)


class StockTransferBranchTests(APITestCase):
    """A pharmacist assigned to one branch can't move stock into another branch's store."""

    def setUp(self):
        from apps.accounts.access import set_assignments
        from apps.tenancy.context import set_tenant_context
        from apps.tenancy.models import Branch

        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.thika = Branch.objects.create(
                organization=self.org, name="Thika", facility_level="L3"
            )
            self.ruiru = Branch.objects.create(
                organization=self.org, name="Ruiru", facility_level="L3"
            )
            drug = NationalDrugIndex.objects.create(code="TEST-002", generic_name="Olanzapine")
            self.thika_store = Store.objects.create(
                organization=self.org,
                name="Thika pharmacy",
                store_type="OUTPATIENT",
                branch=self.thika,
            )
            self.ruiru_store = Store.objects.create(
                organization=self.org,
                name="Ruiru pharmacy",
                store_type="OUTPATIENT",
                branch=self.ruiru,
            )
            self.batch = DrugStockItem.objects.create(
                organization=self.org,
                store=self.thika_store,
                drug=drug,
                batch_number="T1",
                expiry_date=timezone.localdate() + timedelta(days=200),
                quantity_on_hand=10,
            )
            self.pharmacist = User.objects.create_user(
                email="pharm@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            set_tenant_context(organization_id=self.org.id)
            set_assignments(
                self.pharmacist,
                [(Role.objects.get(name="Pharmacist", organization=None), self.thika)],
            )
            set_tenant_context(is_platform_admin=True)

    def test_the_other_branchs_store_is_not_a_destination(self):
        response = self.client.post(
            reverse("pharmacy-transfer-list"),
            {
                "from_store": str(self.thika_store.id),
                "to_store": str(self.ruiru_store.id),
                "transferred_on": str(timezone.localdate()),
                "client_request_id": str(uuid.uuid4()),
                "lines": [{"stock_item": str(self.batch.id), "quantity": 1}],
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {issue_tokens(self.pharmacist)[0]}",
            HTTP_X_BRANCH_ID=str(self.thika.id),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("to_store", response.data)
        with platform_admin_context():
            self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity_on_hand, 10)


class StockTakeTests(PharmacyFixture, APITestCase):
    """A blind count of a store, applied as stock count corrections when finalised."""

    def _start(self, auth=None):
        return self.client.post(
            reverse("pharmacy-stock-take-start"),
            {"store": str(self.store.id)},
            format="json",
            **(auth or self.auth),
        )

    def _count(self, take_id, batch, counted, **extra):
        return self.client.post(
            reverse("pharmacy-stock-take-count", args=[take_id]),
            {"stock_item": str(batch.id), "counted": counted, **extra},
            format="json",
            **self.auth,
        )

    def _finalise(self, take_id):
        return self.client.post(
            reverse("pharmacy-stock-take-finalise", args=[take_id]), {}, format="json", **self.auth
        )

    def _on_hand(self, batch):
        with platform_admin_context():
            batch.refresh_from_db()
        return batch.quantity_on_hand

    def test_the_count_is_blind_and_finalising_applies_the_differences(self):
        started = self._start()
        self.assertEqual(started.status_code, 201, started.data)
        self.assertEqual(self._start().data["id"], started.data["id"])  # one open per store
        to_count = started.data["to_count"]
        self.assertEqual({b["batch_number"] for b in to_count}, {"A1", "A2"})
        self.assertTrue(all("quantity_on_hand" not in b for b in to_count))
        take = started.data["id"]
        line = self._count(take, self.batch_expiring_later, 8)
        self.assertEqual((line.data["expected"], line.data["difference"]), (10, -2))
        self.assertEqual(self._count(take, self.batch_expiring_later, 7).data["difference"], -3)
        self._count(take, self.batch_expiring_soon, 5)
        done = self._finalise(take)
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(done.data["status"], "FINALISED")
        self.assertEqual(
            (done.data["result"]["corrected"], done.data["result"]["unchanged"]), (1, 1)
        )
        self.assertEqual(self._on_hand(self.batch_expiring_later), 7)
        with platform_admin_context():
            adjustment = StockAdjustment.objects.get(stock_take_id=take)
        self.assertEqual((adjustment.reason, adjustment.quantity), ("COUNT_CORRECTION", -3))
        self.assertIn("counted 7, expected 10", adjustment.note)
        self.assertEqual(self._finalise(take).status_code, 400)  # already finalised
        self.assertEqual(self._count(take, self.batch_expiring_soon, 1).status_code, 400)

    def test_stock_dispensed_after_counting_is_kept(self):
        take = self._start().data["id"]
        self._count(take, self.batch_expiring_later, 12)  # expected 10, two found
        with platform_admin_context():
            dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=7,
                user=self.clinician,
                organization=self.org,
            )  # takes all 5 of A1, then 2 of A2
        self.assertEqual(self._on_hand(self.batch_expiring_later), 8)
        self.assertEqual(self._finalise(take).status_code, 200)
        self.assertEqual(self._on_hand(self.batch_expiring_later), 10)

    def test_a_correction_that_would_go_below_zero_applies_nothing(self):
        take = self._start().data["id"]
        self._count(take, self.batch_expiring_soon, 4)  # -1 later
        self._count(take, self.batch_expiring_later, 2)  # -8
        with platform_admin_context():
            dispense_fefo(
                store=self.store,
                drug=self.drug,
                quantity=13,
                user=self.clinician,
                organization=self.org,
            )  # A1 empty, A2 down to 2
        response = self._finalise(take)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(response.data["lines"]), 2)
        self.assertIn("Recount this batch", response.data["lines"][0])
        with platform_admin_context():
            self.assertFalse(StockAdjustment.objects.exists())
            self.assertEqual(StockTake.objects.get(pk=take).status, "OPEN")
        self.assertEqual(self._on_hand(self.batch_expiring_later), 2)

    def test_uncounted_batches_are_left_and_listed(self):
        take = self._start().data["id"]
        self._count(take, self.batch_expiring_later, 10)
        done = self._finalise(take)
        self.assertEqual([b["batch_number"] for b in done.data["result"]["not_counted"]], ["A1"])
        self.assertEqual(self._on_hand(self.batch_expiring_soon), 5)

    def test_cancel_needs_a_reason_refusals_and_permissions(self):
        take = self._start().data["id"]
        cancel = reverse("pharmacy-stock-take-cancel", args=[take])
        self.assertEqual(self.client.post(cancel, {}, format="json", **self.auth).status_code, 400)
        self.assertEqual(self._finalise(take).status_code, 400)  # nothing counted
        self.assertEqual(self._count(take, self.batch_expiring_later, -1).status_code, 400)
        with platform_admin_context():
            ward = Store.objects.create(organization=self.org, name="Ward", store_type="WARD")
            elsewhere = DrugStockItem.objects.create(
                organization=self.org,
                store=ward,
                drug=self.drug,
                batch_number="W",
                expiry_date=timezone.localdate() + timedelta(days=90),
                quantity_on_hand=1,
            )
        self.assertEqual(self._count(take, elsewhere, 1).status_code, 400)
        cancelled = self.client.post(cancel, {"reason": "Wrong store"}, format="json", **self.auth)
        self.assertEqual(cancelled.data["status"], "CANCELLED")
        self.assertEqual(self._start().status_code, 201)  # a new one can start
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._start(auth=other).status_code, 403)
        detail = reverse("pharmacy-stock-take-detail", args=[take])
        self.assertEqual(self.client.delete(detail, **self.auth).status_code, 405)


class StockPrintTests(PharmacyFixture, APITestCase):
    def test_stock_on_hand_downloads_in_every_format(self):
        url = reverse("pharmacy-stock-item-print-stock")
        csv = self.client.get(url, {"store": str(self.store.id), "output": "csv"}, **self.auth)
        self.assertEqual(csv.status_code, 200, csv.content[:200])
        lines = csv.content.decode("utf-8").lstrip("\ufeff").splitlines()
        self.assertEqual(lines[0].split(",")[:2], ["Store", "Medicine"])
        self.assertEqual(len(lines), 3)  # two batches
        self.assertEqual(
            self.client.get(
                url, {"store": str(self.store.id), "output": "xlsx"}, **self.auth
            ).status_code,
            200,
        )
        pdf = self.client.get(url, {"store": str(self.store.id), "output": "pdf"}, **self.auth)
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(
            self.client.get(url, {"store": str(self.store.id)}, **other).status_code, 403
        )


class DispenseChargeTests(PharmacyFixture, APITestCase):
    def test_each_dispense_of_a_cleared_order_is_charged_at_the_linked_line(self):
        from apps.care_pathway.models import BillingService, ChargeItem

        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="WAIVER")
            line = BillingService.objects.create(
                organization=self.org,
                name="Fluoxetine 20mg",
                category="Medication",
                rate="10.00",
                drug=self.drug,
            )
        response = self.client.post(
            reverse("pharmacy-dispense-list"),
            {
                "prescription_item": str(self.prescription_item.id),
                "client_request_id": str(uuid.uuid4()),
                "store": str(self.store.id),
                "quantity_dispensed": 7,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            charges = list(ChargeItem.objects.filter(patient=self.patient))
        self.assertEqual(sorted(c.quantity for c in charges), [2, 5])  # one per batch taken
        self.assertTrue(all(c.service_id == line.id and c.dispense_record_id for c in charges))
