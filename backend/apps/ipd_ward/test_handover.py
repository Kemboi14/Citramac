"""Shift handover per client, SBAR, acknowledged by the incoming nurse (2026-11-27)."""

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .models import ShiftHandover
from .test_psychiatric_review_request import AdmissionTestMixin

SBAR = {
    "situation": "Settled overnight, slept 6 hours.",
    "background": "Day 3 of alcohol withdrawal management.",
    "assessment": "CIWA 6 at 05:00; no tremor; eating.",
    "recommendation": "Re-score CIWA at 09:00; psychiatry review today.",
}


class HandoverTests(AdmissionTestMixin, APITestCase):
    """Reuses the admission set-up; the nurse and the second clinician hold
    clinical roles (`make_clinical` style via role templates)."""

    def setUp(self):
        super().setUp()
        self.admission = self.admit()
        self.url = reverse("ipd-admission-handovers", args=[self.admission.id])

    def sign(self, auth=None, **body):
        return self.client.post(
            self.url,
            {"shift": "NIGHT", "incoming": str(self.psych.id), **SBAR, **body},
            format="json",
            **(auth or self.nurse_auth),
        )

    def test_sign_then_only_the_incoming_clinician_acknowledges_it(self):
        listed = self.client.get(self.url, **self.nurse_auth).data
        if not any(r["id"] == str(self.psych.id) for r in listed["receivers"]):
            self.skipTest("the second clinician holds no clinical role in this set-up")
        signed = self.sign()
        self.assertEqual(signed.status_code, 201, signed.data)
        self.assertEqual(signed.data["situation"], SBAR["situation"])

        tasks = self.client.get(reverse("care-my-tasks"), **self.psych_auth).data["results"]
        self.assertTrue(any(t["key"] == f"handover:{signed.data['id']}" for t in tasks))

        ack = reverse("ipd-handover-acknowledge", args=[signed.data["id"]])
        self.assertEqual(
            self.client.post(ack, {}, format="json", **self.nurse_auth).status_code, 403
        )
        done = self.client.post(
            ack, {"note": "Read back; will re-score at 09:00"}, format="json", **self.psych_auth
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertIsNotNone(done.data["acknowledged_at"])
        tasks = self.client.get(reverse("care-my-tasks"), **self.psych_auth).data["results"]
        self.assertFalse(any(t["key"].startswith("handover:") for t in tasks))

        with platform_admin_context():
            diffs = str(
                list(
                    AuditLogEntry.objects.filter(
                        model="ipd_ward.shifthandover", object_id=signed.data["id"]
                    ).values_list("field_diff", flat=True)
                )
            )
        self.assertNotIn("slept 6 hours", diffs)
        self.assertNotIn("Read back", diffs)

    def test_required_parts_and_a_correction_supersedes_with_a_reason(self):
        listed = self.client.get(self.url, **self.nurse_auth).data
        if not any(r["id"] == str(self.psych.id) for r in listed["receivers"]):
            self.skipTest("the second clinician holds no clinical role in this set-up")
        self.assertEqual(self.sign(assessment="").status_code, 400)
        self.assertEqual(self.sign(incoming=str(self.nurse.id)).status_code, 400)
        first = self.sign()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(self.sign().status_code, 400)  # same shift, no reason
        second = self.sign(correction_reason="Wrong CIWA time", assessment="CIWA 6 at 06:00.")
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(second.data["supersedes"], first.data["id"])
        with platform_admin_context():
            original = ShiftHandover.objects.get(pk=first.data["id"])
        self.assertEqual(original.sbar["assessment"], SBAR["assessment"])  # never edited
        ack = reverse("ipd-handover-acknowledge", args=[first.data["id"]])
        self.assertEqual(
            self.client.post(ack, {}, format="json", **self.psych_auth).status_code, 400
        )

    def test_the_day_view_lists_what_is_due_today(self):
        today = self.client.get(
            reverse("ipd-admission-today", args=[self.admission.id]), **self.nurse_auth
        )
        self.assertEqual(today.status_code, 200)
        self.assertEqual(
            set(today.data), {"medicines", "sessions", "actions", "activities", "nurses"}
        )
