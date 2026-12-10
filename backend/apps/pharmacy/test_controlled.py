"""Controlled medicines: marking, second-person stock checks, Org Admin sign-off
on stock-take corrections, and the register (apps.pharmacy.controlled,
guide.md 2026-12-09)."""

import uuid
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.catalogue import ROLE_KEY_ORG_ADMIN
from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from . import controlled
from .models import ControlledStockCheck, DispenseRecord, DrugStockItem, StockMovement, StockTake
from .tests import PharmacyFixture


class ControlledTests(PharmacyFixture, APITestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            pharmacist = Role.objects.get(name="Pharmacist", organization=None)
            admin_role = Role.objects.filter(
                system_key=ROLE_KEY_ORG_ADMIN, organization=None
            ).first()
            self.second = User.objects.create_user(
                email="second@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
            self.second.roles.add(pharmacist)
            self.admin = User.objects.create_user(
                email="admin@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
            self.admin.roles.add(admin_role)
        self.second_auth = self._auth(self.second)
        self.admin_auth = self._auth(self.admin)

    def _auth(self, user):
        return {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(user)[0]}"}

    def mark(self, auth=None):
        return self.client.post(
            reverse("pharmacy-controlled-list"),
            {"drug": self.drug.code, "note": "Schedule check pending"},
            format="json",
            **(auth or self.auth),
        )

    def adjust(self, quantity=-2, request_id=None):
        return self.client.post(
            reverse("pharmacy-adjustment-list"),
            {
                "stock_item": str(self.batch_expiring_later.id),
                "reason": "DAMAGED",
                "quantity": quantity,
                "note": "Vial broken",
                "client_request_id": request_id or str(uuid.uuid4()),
            },
            format="json",
            **self.auth,
        )

    def on_hand(self):
        with platform_admin_context():
            return DrugStockItem.objects.get(pk=self.batch_expiring_later.pk).quantity_on_hand

    def act(self, check_id, verb, auth, **body):
        return self.client.post(
            reverse(f"pharmacy-controlled-check-{verb}", args=[check_id]),
            body,
            format="json",
            **auth,
        )

    def test_an_unmarked_medicine_moves_at_once(self):
        response = self.adjust()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.on_hand(), 8)

    def test_only_pharmacy_staff_mark_and_a_mark_is_removed_with_a_reason(self):
        other = self._auth(self.other_staff)
        self.assertEqual(self.mark(other).status_code, 403)
        marked = self.mark()
        self.assertEqual(marked.status_code, 201, marked.data)
        self.assertEqual(self.mark().status_code, 400)  # already marked
        url = reverse("pharmacy-controlled-remove", args=[marked.data["id"]])
        self.assertEqual(self.client.post(url, {}, format="json", **self.auth).status_code, 400)
        removed = self.client.post(url, {"reason": "Not scheduled"}, format="json", **self.auth)
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(controlled.controlled_ids(self.org.id), set())

    def test_a_controlled_adjustment_waits_for_a_second_person(self):
        self.mark()
        request_id = str(uuid.uuid4())
        held = self.adjust(request_id=request_id)
        self.assertEqual(held.status_code, 202, held.data)
        check = held.data["check"]
        self.assertEqual(check["status"], "PENDING")
        self.assertIn("Fluoxetine", check["summary"])
        self.assertEqual(self.on_hand(), 10)  # nothing moved
        # A retry is the same check, not a second one.
        self.assertEqual(self.adjust(request_id=request_id).data["check"]["id"], check["id"])
        # Never the person who asked.
        self.assertEqual(self.act(check["id"], "confirm", self.auth).status_code, 403)
        confirmed = self.act(check["id"], "confirm", self.second_auth)
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.assertEqual(self.on_hand(), 8)
        self.assertEqual(confirmed.data["decided_by_name"], self.second.email)
        with platform_admin_context():
            movement = StockMovement.objects.get(adjustment_id=confirmed.data["result_id"])
        self.assertEqual(movement.moved_by_id, self.clinician.pk)
        self.assertEqual(self.act(check["id"], "confirm", self.second_auth).status_code, 400)

    def test_declined_moves_nothing_and_needs_a_reason(self):
        self.mark()
        check = self.adjust().data["check"]
        self.assertEqual(self.act(check["id"], "decline", self.second_auth).status_code, 400)
        declined = self.act(check["id"], "decline", self.second_auth, reason="Count it again")
        self.assertEqual(declined.data["status"], "DECLINED")
        self.assertEqual(self.on_hand(), 10)

    def test_confirming_runs_the_usual_checks_again(self):
        self.mark()
        check = self.adjust(quantity=-9).data["check"]
        with platform_admin_context():
            DrugStockItem.objects.filter(pk=self.batch_expiring_later.pk).update(quantity_on_hand=3)
        refused = self.act(check["id"], "confirm", self.second_auth)
        self.assertEqual(refused.status_code, 400)
        with platform_admin_context():
            self.assertEqual(ControlledStockCheck.objects.get(pk=check["id"]).status, "PENDING")

    def test_a_controlled_receipt_is_held_and_others_go_through(self):
        self.mark()
        body = {
            "store": str(self.store.id),
            "supplier": "KEMSA",
            "reference": "DN-9",
            "received_on": str(timezone.localdate()),
            "client_request_id": str(uuid.uuid4()),
            "lines": [
                {
                    "drug": self.drug.code,
                    "batch_number": "C1",
                    "expiry_date": str(timezone.localdate() + timedelta(days=300)),
                    "quantity": 20,
                }
            ],
        }
        held = self.client.post(reverse("pharmacy-receipt-list"), body, format="json", **self.auth)
        self.assertEqual(held.status_code, 202, held.data)
        done = self.act(held.data["check"]["id"], "confirm", self.second_auth)
        self.assertEqual(done.status_code, 200, done.data)
        with platform_admin_context():
            self.assertTrue(DrugStockItem.objects.filter(batch_number="C1").exists())

    def test_stock_take_corrections_to_a_controlled_medicine_need_an_org_admin(self):
        self.mark()
        take = self.client.post(
            reverse("pharmacy-stock-take-start"),
            {"store": str(self.store.id)},
            format="json",
            **self.auth,
        ).data["id"]
        self.client.post(
            reverse("pharmacy-stock-take-count", args=[take]),
            {"stock_item": str(self.batch_expiring_later.id), "counted": 7},
            format="json",
            **self.auth,
        )
        held = self.client.post(
            reverse("pharmacy-stock-take-finalise", args=[take]), {}, format="json", **self.auth
        )
        self.assertEqual(held.status_code, 202, held.data)
        self.assertEqual(self.on_hand(), 10)
        check = held.data["check"]["id"]
        self.assertEqual(self.act(check, "confirm", self.second_auth).status_code, 403)
        done = self.act(check, "confirm", self.admin_auth)
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(self.on_hand(), 7)
        with platform_admin_context():
            self.assertEqual(StockTake.objects.get(pk=take).status, StockTake.STATUS_FINALISED)

    def test_a_declined_stock_take_is_recounted_and_asked_again(self):
        self.mark()
        take = self.client.post(
            reverse("pharmacy-stock-take-start"),
            {"store": str(self.store.id)},
            format="json",
            **self.auth,
        ).data["id"]

        def count(n):
            return self.client.post(
                reverse("pharmacy-stock-take-count", args=[take]),
                {"stock_item": str(self.batch_expiring_later.id), "counted": n},
                format="json",
                **self.auth,
            )

        def finalise():
            return self.client.post(
                reverse("pharmacy-stock-take-finalise", args=[take]), {}, format="json", **self.auth
            )

        count(7)
        first = finalise().data["check"]["id"]
        # No recount while the Org Admin is deciding on what they were shown.
        self.assertEqual(count(1).status_code, 400)
        declined = self.act(first, "decline", self.admin_auth, reason="Recount please")
        self.assertEqual(declined.status_code, 200, declined.data)
        self.assertEqual(count(8).status_code, 200)
        second = finalise()
        self.assertEqual(second.status_code, 202, second.data)
        self.assertNotEqual(second.data["check"]["id"], first)
        self.assertEqual(second.data["check"]["status"], "PENDING")

    def test_orders_for_a_marked_medicine_are_controlled(self):
        from apps.care_pathway import interventions as iv

        self.mark()
        with platform_admin_context():
            self.assertIn(self.drug.code, iv.controlled_ids(self.org.id))

    def test_the_register_runs_a_balance_and_names_who_checked(self):
        self.mark()
        check = self.adjust().data["check"]
        self.act(check["id"], "confirm", self.second_auth)
        with platform_admin_context():
            record = DispenseRecord.objects.create(
                organization=self.org,
                prescription_item=self.prescription_item,
                quantity_dispensed=1,
                dispensed_by=self.clinician,
            )
            StockMovement.objects.create(
                organization=self.org,
                stock_item=self.batch_expiring_later,
                movement_type="DISPENSE",
                quantity=-1,
                moved_by=self.clinician,
                dispense_record=record,
            )
            DrugStockItem.objects.filter(pk=self.batch_expiring_later.pk).update(quantity_on_hand=7)
        query = f"?store={self.store.id}&drug={self.drug.code}"
        response = self.client.get(
            reverse("pharmacy-controlled-register-list") + query, **self.auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data["rows"]
        # 15 on hand before the ledger (A1 5 + A2 10), then -2, then -1.
        self.assertEqual([r["balance"] for r in rows], [15, 13, 12])
        self.assertEqual(rows[1]["checked_by"], self.second.email)
        self.assertEqual(rows[2]["client"], "Faith Mwangi")
        with platform_admin_context():
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_VIEW, object_id=str(self.patient.pk)
                ).exists()
            )
        sheet = self.client.get(
            reverse("pharmacy-controlled-register-print") + query + "&output=csv", **self.auth
        )
        self.assertEqual(sheet.status_code, 400)
