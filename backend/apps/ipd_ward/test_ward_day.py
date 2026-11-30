"""Rule 8 admission gate, nurse per shift and scheduled ward activities (2026-11-27)."""

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.care_pathway.models import CarePlan
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .models import ShiftAssignment, WardActivity
from .test_psychiatric_review_request import AdmissionTestMixin


class AdmissionGateTests(AdmissionTestMixin, APITestCase):
    def post_admission(self, **body):
        from apps.care_pathway.services import get_or_open_episode
        from apps.ipd_ward.tests import active_legal_status

        active_legal_status(self.patient, self.nurse)
        with platform_admin_context():
            # Undo the signed decision the shared helper records, to test the gate.
            episode = get_or_open_episode(self.patient, self.nurse)
            CarePlan.objects.filter(episode=episode).update(version=0)
        return self.client.post(
            reverse("ipd-admission-list"),
            {"patient": str(self.patient.id), "bed": str(self.bed.id), **body},
            format="json",
            **self.nurse_auth,
        )

    def test_a_planned_admission_needs_a_signed_care_plan_decision(self):
        refused = self.post_admission()
        self.assertEqual(refused.status_code, 400)
        self.assertIn("care_plan", refused.data)

    def test_an_emergency_admission_goes_ahead_and_the_action_waits_on_the_plan(self):
        done = self.post_admission(priority="EMERGENCY")
        self.assertEqual(done.status_code, 201, done.data)
        with platform_admin_context():
            plan = CarePlan.objects.get(patient=self.patient)
            self.assertTrue(plan.activities.filter(action_key="admission").exists())
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    field_diff__event="ADMISSION_WITHOUT_SIGNED_PLAN",
                    field_diff__basis="emergency",
                ).exists()
            )


class WardDayTests(AdmissionTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.admission = self.admit()

    def test_nurse_per_shift_is_replaced_not_edited(self):
        url = reverse("ipd-admission-shift-nurse", args=[self.admission.id])
        first = self.client.post(
            url, {"shift": "DAY", "nurse": str(self.nurse.id)}, format="json", **self.nurse_auth
        )
        self.assertEqual(first.status_code, 201, first.data)
        staff = self.client.get(url, **self.nurse_auth).data["staff"]
        other = next((p["id"] for p in staff if p["id"] != str(self.nurse.id)), None)
        if other is None:
            self.skipTest("needs a second clinician at the branch")
        second = self.client.post(
            url, {"shift": "DAY", "nurse": other}, format="json", **self.nurse_auth
        )
        self.assertEqual(second.status_code, 201)
        with platform_admin_context():
            rows = ShiftAssignment.objects.filter(admission=self.admission)
            self.assertEqual(rows.count(), 2)
            self.assertEqual(str(rows.filter(ended_at__isnull=True).get().nurse_id), other)

    def test_an_activity_is_scheduled_shown_and_closed_with_a_reason(self):
        url = reverse("ipd-admission-activities", args=[self.admission.id])
        from apps.care_pathway import facility_time

        when = f"{facility_time.local_date().isoformat()}T23:30"
        made = self.client.post(
            url,
            {
                "activity": "NURSING_ASSESSMENT",
                "scheduled_for": when,
                "assignee": str(self.nurse.id),
            },
            format="json",
            **self.nurse_auth,
        )
        self.assertEqual(made.status_code, 201, made.data)
        tasks = self.client.get(reverse("care-my-tasks"), **self.nurse_auth).data["results"]
        self.assertTrue(any(t["key"] == f"ward-activity:{made.data['id']}" for t in tasks))
        status_url = reverse("ipd-activity-status", args=[made.data["id"]])
        self.assertEqual(
            self.client.post(
                status_url, {"status": "NOT_DONE"}, format="json", **self.nurse_auth
            ).status_code,
            400,
        )
        closed = self.client.post(
            status_url,
            {"status": "NOT_DONE", "reason": "Client asleep"},
            format="json",
            **self.nurse_auth,
        )
        self.assertEqual(closed.status_code, 200)
        with platform_admin_context():
            self.assertEqual(WardActivity.objects.get(pk=made.data["id"]).status, "NOT_DONE")
        self.assertEqual(
            self.client.post(
                status_url, {"status": "DONE"}, format="json", **self.nurse_auth
            ).status_code,
            400,
        )
