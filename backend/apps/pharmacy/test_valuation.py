"""Pack sizes, unit cost and stock value (apps.pharmacy.valuation, guide.md 2026-12-09)."""

import uuid
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.catalogue import ROLE_KEY_ORG_ADMIN
from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.tenancy.context import platform_admin_context

from .models import DrugStockItem, Store
from .tests import PharmacyFixture


class ValuationTests(PharmacyFixture, APITestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.admin = User.objects.create_user(
                email="admin@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
            self.admin.roles.add(
                Role.objects.filter(system_key=ROLE_KEY_ORG_ADMIN, organization=None).first()
            )
        self.admin_auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.admin)[0]}"}

    def set_pack(self, size=30, auth=None):
        return self.client.post(
            reverse("pharmacy-pack-list"),
            {"drug": self.drug.code, "base_unit": "TABLET", "pack_size": size},
            format="json",
            **(auth or self.auth),
        )

    def receive(self, store=None, **line):
        body = {
            "store": str((store or self.store).id),
            "supplier": "KEMSA",
            "reference": "DN-1",
            "received_on": str(timezone.localdate()),
            "client_request_id": str(uuid.uuid4()),
            "lines": [
                {
                    "drug": self.drug.code,
                    "batch_number": "A2",
                    "expiry_date": str(self.batch_expiring_later.expiry_date),
                    "quantity": 10,
                    **line,
                }
            ],
        }
        return self.client.post(reverse("pharmacy-receipt-list"), body, format="json", **self.auth)

    def batch(self, pk=None):
        with platform_admin_context():
            return DrugStockItem.objects.get(pk=pk or self.batch_expiring_later.pk)

    def test_a_pack_is_set_by_pharmacy_staff_and_checked(self):
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self.set_pack(auth=other).status_code, 403)
        self.assertEqual(self.set_pack(size=0).status_code, 400)
        packs = self.set_pack().data["packs"]
        self.assertEqual((packs[0]["base_unit"], packs[0]["pack_size"]), ("TABLET", 30))
        self.assertEqual(self.set_pack(size=28).data["packs"][0]["pack_size"], 28)

    def test_packs_must_match_the_quantity(self):
        self.assertEqual(self.receive(packs=2, quantity=60).status_code, 400)  # no pack set
        self.set_pack()
        self.assertEqual(self.receive(packs=2, quantity=50).status_code, 400)
        ok = self.receive(packs=2, quantity=60)
        self.assertEqual(ok.status_code, 201, ok.data)
        self.assertEqual(ok.data["lines"][0]["packs"], 2)
        self.assertEqual(self.batch().quantity_on_hand, 70)

    def test_the_batch_cost_is_a_weighted_average_and_travels_on_transfer(self):
        self.assertEqual(self.receive(unit_cost="2.00").status_code, 201)
        # 10 units had no cost: the batch takes the new cost, it can't average the unknown.
        self.assertEqual(self.batch().unit_cost, Decimal("2.0000"))
        self.receive(unit_cost="5.00", quantity=20)
        # (20 x 2 + 20 x 5) / 40
        self.assertEqual(self.batch().unit_cost, Decimal("3.5000"))
        with platform_admin_context():
            ward = Store.objects.create(organization=self.org, name="Ward 1", store_type="WARD")
        moved = self.client.post(
            reverse("pharmacy-transfer-list"),
            {
                "from_store": str(self.store.id),
                "to_store": str(ward.id),
                "transferred_on": str(timezone.localdate()),
                "client_request_id": str(uuid.uuid4()),
                "lines": [{"stock_item": str(self.batch_expiring_later.id), "quantity": 4}],
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(moved.status_code, 201, moved.data)
        with platform_admin_context():
            target = DrugStockItem.objects.get(store=ward, batch_number="A2")
        self.assertEqual(target.unit_cost, Decimal("3.5000"))

    def test_stock_value_is_for_finance_and_the_org_admin(self):
        self.receive(unit_cost="2.50")
        url = reverse("pharmacy-store-value", args=[self.store.id])
        self.assertEqual(self.client.get(url, **self.auth).status_code, 403)
        value = self.client.get(url, **self.admin_auth).data
        # A2: 20 x 2.50; A1 (5 units) has no cost and is counted, not valued at zero.
        self.assertEqual(value["total"], Decimal("50.00"))
        self.assertEqual(value["uncosted"], 1)

    def test_a_line_without_a_cost_still_receives(self):
        response = self.receive(
            batch_number="N1",
            expiry_date=str(timezone.localdate() + timedelta(days=100)),
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data["lines"][0]["unit_cost"])
