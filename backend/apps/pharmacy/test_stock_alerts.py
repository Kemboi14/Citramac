"""Minimum levels, low stock, expiry, and the daily stock alert
(apps.pharmacy.stock_alerts, guide.md 2026-12-09)."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.tokens import issue_tokens
from apps.notifications.models import Notification, NotificationDelivery
from apps.tenancy.context import platform_admin_context

from . import stock_alerts
from .models import DrugStockItem, StockLevel, StockTake
from .tests import PharmacyFixture


class StockAlertTests(PharmacyFixture, APITestCase):
    def levels(self, body=None, auth=None):
        url = reverse("pharmacy-store-levels", args=[self.store.id])
        if body is None:
            return self.client.get(url, **(auth or self.auth))
        return self.client.post(url, body, format="json", **(auth or self.auth))

    def test_minimum_marks_low_stock_and_expired_stock_does_not_count(self):
        with platform_admin_context():
            DrugStockItem.objects.create(
                organization=self.org,
                store=self.store,
                drug=self.drug,
                batch_number="OLD",
                expiry_date=timezone.localdate() - timedelta(days=2),
                quantity_on_hand=50,
            )
        # In date: 5 + 10. The 50 expired units don't count.
        low = self.levels({"drug": self.drug.code, "minimum": 15})
        self.assertEqual(low.status_code, 200, low.data)
        [row] = low.data["low"]
        self.assertEqual((row["on_hand"], row["minimum"]), (15, 15))
        fine = self.levels({"drug": self.drug.code, "minimum": 14}).data
        self.assertEqual(fine["low"], [])
        self.assertEqual(fine["levels"][0]["minimum"], 14)
        with platform_admin_context():
            self.assertEqual(StockLevel.objects.filter(store=self.store).count(), 1)
        self.assertEqual([b["batch_number"] for b in fine["expiring"]], ["A1"])
        self.assertEqual([b["batch_number"] for b in fine["expired"]], ["OLD"])

    def test_only_pharmacy_staff_set_a_minimum_and_it_is_checked(self):
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(
            self.levels({"drug": self.drug.code, "minimum": 5}, other).status_code, 403
        )
        self.assertEqual(self.levels({"drug": self.drug.code, "minimum": -1}).status_code, 400)
        self.assertEqual(self.levels({"drug": "NOPE", "minimum": 5}).status_code, 400)

    def test_the_daily_alert_goes_once_per_list_and_names_no_client(self):
        self.levels({"drug": self.drug.code, "minimum": 20})
        with platform_admin_context():
            self.assertGreater(stock_alerts.alert_store(self.store), 0)
            notice = Notification.objects.get(recipient=self.clinician)
            self.assertIn("Fluoxetine", notice.body)
            self.assertNotIn(self.patient.first_name, notice.title + notice.body)
            self.assertTrue(
                NotificationDelivery.objects.filter(
                    notification=notice, channel=NotificationDelivery.CHANNEL_EMAIL
                ).exists()
            )
            # Same list: nothing new.
            self.assertEqual(stock_alerts.alert_store(self.store), 0)
            # The list changes: a new alert.
            DrugStockItem.objects.filter(pk=self.batch_expiring_later.pk).update(quantity_on_hand=3)
            self.assertGreater(stock_alerts.alert_store(self.store), 0)

    def test_nothing_to_report_sends_nothing(self):
        with platform_admin_context():
            DrugStockItem.objects.filter(pk=self.batch_expiring_soon.pk).update(
                expiry_date=timezone.localdate() + timedelta(days=200)
            )
            self.assertEqual(stock_alerts.alert_store(self.store), 0)
            self.assertFalse(Notification.objects.filter(recipient=self.clinician).exists())

    def test_an_open_stock_take_keeps_the_count_blind(self):
        self.levels({"drug": self.drug.code, "minimum": 20})
        with platform_admin_context():
            StockTake.objects.create(
                organization=self.org, store=self.store, started_by=self.clinician
            )
            self.assertEqual(stock_alerts.alert_store(self.store), 0)
        found = self.levels().data
        self.assertTrue(found["counting"])
        self.assertEqual(found["low"], [])
        self.assertIsNone(found["levels"][0]["on_hand"])
        self.assertIsNone(found["expiring"][0]["quantity_on_hand"])
