"""Ward stock requests (apps.pharmacy.requests, guide.md 2026-12-09)."""

import uuid

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.tokens import issue_tokens
from apps.tenancy.context import platform_admin_context

from .models import StockRequest, Store
from .tests import PharmacyFixture


class StockRequestTests(PharmacyFixture, APITestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.ward = Store.objects.create(organization=self.org, name="Ward", store_type="WARD")

    def ask(self, quantity=6, auth=None, **overrides):
        body = {
            "requesting_store": str(self.ward.id),
            "supplying_store": str(self.store.id),
            "client_request_id": str(uuid.uuid4()),
            "lines": [{"drug": self.drug.code, "quantity": quantity}],
            **overrides,
        }
        return self.client.post(
            reverse("pharmacy-stock-request-list"), body, format="json", **(auth or self.auth)
        )

    def issue(self, request_id, quantity):
        return self.client.post(
            reverse("pharmacy-transfer-list"),
            {
                "from_store": str(self.store.id),
                "to_store": str(self.ward.id),
                "transferred_on": str(timezone.localdate()),
                "client_request_id": str(uuid.uuid4()),
                "stock_request": request_id,
                "lines": [{"stock_item": str(self.batch_expiring_later.id), "quantity": quantity}],
            },
            format="json",
            **self.auth,
        )

    def test_ask_is_idempotent_and_refused_to_non_staff(self):
        crid = str(uuid.uuid4())
        first = self.ask(client_request_id=crid)
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(self.ask(client_request_id=crid).status_code, 200)
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self.ask(auth=other).status_code, 403)
        self.assertEqual(self.ask(supplying_store=str(self.ward.id)).status_code, 400)

    def test_issued_in_parts_never_beyond_what_was_asked(self):
        req = self.ask().data["id"]
        self.assertEqual(self.issue(req, 7).status_code, 400)  # 6 asked
        self.assertEqual(self.issue(req, 4).status_code, 201)
        with platform_admin_context():
            self.assertEqual(
                StockRequest.objects.get(pk=req).status, StockRequest.STATUS_PART_ISSUED
            )
        self.assertEqual(self.issue(req, 2).status_code, 201)
        with platform_admin_context():
            self.assertEqual(StockRequest.objects.get(pk=req).status, StockRequest.STATUS_ISSUED)
            self.batch_expiring_later.refresh_from_db()
        self.assertEqual(self.batch_expiring_later.quantity_on_hand, 4)
        self.assertEqual(self.issue(req, 1).status_code, 400)  # already issued

    def test_cancel_needs_a_reason_and_stops_issuing(self):
        req = self.ask().data["id"]
        url = reverse("pharmacy-stock-request-cancel", args=[req])
        self.assertEqual(self.client.post(url, {}, format="json", **self.auth).status_code, 400)
        done = self.client.post(url, {"reason": "Not needed"}, format="json", **self.auth)
        self.assertEqual(done.data["status"], "CANCELLED")
        self.assertEqual(self.issue(req, 1).status_code, 400)
