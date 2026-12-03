"""Clinical reads and writes need a clinical role (2026-12-03): front desk can
register a client and start an episode, but cannot open the triage, intake,
allergies, medication history, psychiatry queue or care plan."""

import uuid

from django.urls import reverse

from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .tests import CarePathwayApiTestCase


class ClinicalOnlyEndpointTests(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        registered = self.register().data
        self.pid = registered["patient_id"]
        self.te = registered["triage_encounter_id"]

    def urls(self):
        return [
            reverse("care-triage", args=[self.te]),
            reverse("care-psych-queue"),
            reverse("care-client-intake", args=[self.pid]),
            reverse("care-client-intake-summaries", args=[self.pid]),
            reverse("care-client-intake-draft", args=[self.pid]),
            reverse("care-client-medication-history", args=[self.pid]),
            reverse("care-client-allergy", args=[self.pid]),
            reverse("care-plan-workspace", args=[self.pid]),
        ]

    def test_front_desk_is_refused_every_clinical_read(self):
        for url in self.urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url, **self.auth).status_code, 403)

    def test_front_desk_cannot_decide_a_care_plan_action_or_update_a_plan_task(self):
        decide = reverse("care-plan-action-decide", args=[self.pid, "psychiatric_review"])
        self.assertEqual(
            self.client.post(
                decide, {"decision": "ACCEPTED"}, format="json", **self.auth
            ).status_code,
            403,
        )
        task = reverse("care-plan-task", args=[uuid.uuid4()])
        self.assertEqual(
            self.client.patch(
                task, {"status": "COMPLETED"}, format="json", **self.auth
            ).status_code,
            403,
        )

    def test_clinical_staff_can_read_them(self):
        self.make_clinical()
        for url in self.urls():
            with self.subTest(url=url):
                self.assertNotEqual(self.client.get(url, **self.auth).status_code, 403)

    def test_opening_the_psychiatry_queue_is_audited_for_each_client_listed(self):
        self.make_clinical()
        response = self.client.get(reverse("care-psych-queue"), **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        listed = {row["patient_id"] for row in response.data["results"]}
        with platform_admin_context():
            viewed = set(
                AuditLogEntry.objects.filter(
                    action="VIEW", model="client_registry.patient"
                ).values_list("object_id", flat=True)
            )
        self.assertTrue(listed <= viewed, (listed, viewed))
