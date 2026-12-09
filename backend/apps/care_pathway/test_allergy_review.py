"""Suspected allergy: recorded unconfirmed, reviewed by a named clinician, warns at
prescribing (guide.md 2026-12-08)."""

import uuid

from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import AllergyRecord, Patient
from apps.notifications.models import Notification
from apps.tenancy.context import platform_admin_context
from apps.tenancy.models import Organization

from . import allergy_review
from .interventions import allergy_matches
from .models import CareTask
from .test_intake import IntakeTestCase


class SuspectedAllergyTests(IntakeTestCase):
    def reviewer_id(self):
        """The signed-in nurse reviews it, so the tests can act as the reviewer."""
        response = self.client.get(
            reverse("care-client-allergy-reviewers", args=[self.pid]), **self.auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        ids = [p["id"] for p in response.data["people"]]
        self.assertIn(str(self.nurse.pk), ids)
        return str(self.nurse.pk)

    def other_clinician_auth(self):
        with platform_admin_context():
            other = User.objects.create_user(
                email=f"other-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
                first_name="Other",
                last_name="Clinician",
            )
            other.roles.set(self.nurse.roles.all())
        return {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(other)[0]}"}

    def suspect(self, **extra):
        body = {
            "suspected": True,
            "substance": "Penicillin",
            "reaction": "Rash after an injection, not sure what it was",
            "criticality": "unable-to-assess",
            "reviewer": self.reviewer_id(),
            **extra,
        }
        return self.client.post(
            reverse("care-client-allergy", args=[self.pid]), body, format="json", **self.auth
        )

    def task(self):
        with platform_admin_context():
            return CareTask.objects.get(patient_id=self.pid, action_code=allergy_review.ACTION)

    def test_suspected_allergy_is_unconfirmed_and_assigns_a_review(self):
        response = self.suspect(review_note="Ask about the clinic visit last year.")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "SUSPECTED")
        [record] = response.data["records"]
        self.assertEqual(record["verification_status"], "UNCONFIRMED")
        self.assertEqual(record["source"], "CLINICIAN")
        self.assertTrue(record["suspected"])

        task = self.task()
        self.assertEqual(task.status, "INITIATED")
        self.assertEqual(task.focus_type, allergy_review.FOCUS)
        self.assertEqual(task.focus_id, record["id"])
        self.assertEqual(task.action_label, "Allergy review")
        self.assertEqual(task.action_detail, "Ask about the clinic visit last year.")
        self.assertIsNotNone(task.assignee_id)
        self.assertTrue(task.owner)

        banner = self.client.get(reverse("care-client-banner", args=[self.pid]), **self.auth).data[
            "allergy"
        ]
        self.assertEqual(banner["state"], "suspected")
        self.assertTrue(banner["items"][0]["suspected"])

    def test_notice_names_the_client_not_the_allergy(self):
        self.suspect()
        task = self.task()
        with platform_admin_context():
            notices = Notification.objects.filter(title="Allergy review assigned")
            for notice in notices:
                self.assertNotIn("Penicillin", notice.title + notice.body)
                self.assertEqual(notice.module, "Allergies")
                self.assertIn(str(task.patient_id), notice.link)

    def test_a_reviewer_is_required(self):
        response = self.suspect(reviewer="")
        self.assertEqual(response.status_code, 400)
        self.assertIn("reviewer", response.data)
        with platform_admin_context():
            self.assertFalse(AllergyRecord.objects.filter(patient_id=self.pid).exists())
            self.assertFalse(CareTask.objects.filter(action_code=allergy_review.ACTION).exists())

    def test_status_suspected_cannot_be_set_without_a_record(self):
        response = self.client.put(
            reverse("care-client-allergy", args=[self.pid]),
            {"status": "SUSPECTED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)

    def test_prescribing_a_matching_medicine_warns_and_never_blocks(self):
        self.suspect()
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            hard, warn, _ = allergy_matches(patient, "Penicillin V")
        self.assertEqual(hard, [])
        self.assertTrue(any("Suspected allergy to Penicillin" in w for w in warn))

    def test_confirming_completes_the_review_and_makes_it_known(self):
        record_id = self.suspect().data["records"][0]["id"]
        done = self.client.post(
            reverse("care-allergy-verify", args=[record_id]),
            {"verification_status": "CONFIRMED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(done.data["status"], "ACTIVE_ALLERGIES")
        self.assertEqual(self.task().status, "COMPLETED")
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            hard, _, _ = allergy_matches(patient, "Penicillin V")
        self.assertTrue(hard)  # a confirmed allergy blocks, as before

    def test_refuting_completes_the_review_and_asks_the_status_again(self):
        record_id = self.suspect().data["records"][0]["id"]
        done = self.client.patch(
            reverse("care-allergy-verify", args=[record_id]),
            {"status": "REFUTED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(done.data["status"], "UNKNOWN")
        self.assertEqual(self.task().status, "COMPLETED")

    def test_confirm_unchanged_leaves_a_suspected_allergy_for_its_review(self):
        self.suspect()
        self.client.put(
            reverse("care-client-allergy", args=[self.pid]),
            {"confirm": True},
            format="json",
            **self.auth,
        )
        with platform_admin_context():
            record = AllergyRecord.objects.get(patient_id=self.pid)
        self.assertEqual(record.verification_status, "UNCONFIRMED")
        self.assertEqual(self.task().status, "INITIATED")

    def test_the_task_is_not_completed_by_a_bare_status(self):
        self.suspect()
        response = self.client.patch(
            reverse("care-task", args=[self.task().pk]),
            {"status": "COMPLETED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.task().status, "INITIATED")

    def test_only_the_assigned_reviewer_acts_and_others_see_under_review(self):
        record_id = self.suspect().data["records"][0]["id"]
        other = self.other_clinician_auth()
        seen = self.client.get(reverse("care-client-allergy", args=[self.pid]), **other).data
        review = seen["records"][0]["review"]
        self.assertFalse(review["can_review"])
        self.assertEqual(review["reviewer"], "Jane Njoroge")
        mine = self.client.get(reverse("care-client-allergy", args=[self.pid]), **self.auth).data
        self.assertTrue(mine["records"][0]["review"]["can_review"])
        for call in (
            lambda: self.client.post(
                reverse("care-allergy-verify", args=[record_id]),
                {"verification_status": "CONFIRMED"},
                format="json",
                **other,
            ),
            lambda: self.client.patch(
                reverse("care-allergy-verify", args=[record_id]),
                {"status": "REFUTED"},
                format="json",
                **other,
            ),
            lambda: self.client.post(
                reverse("care-allergy-refer", args=[record_id]),
                {"referred_to": "Allergy clinic"},
                format="json",
                **other,
            ),
        ):
            self.assertEqual(call().status_code, 403)
        self.assertEqual(self.task().status, "INITIATED")

    def test_refer_keeps_it_suspected_and_the_review_open(self):
        record_id = self.suspect().data["records"][0]["id"]
        done = self.client.post(
            reverse("care-allergy-refer", args=[record_id]),
            {"referred_to": "Allergy clinic, KNH", "reason": "Unsure which drug"},
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(done.data["status"], "SUSPECTED")
        review = done.data["records"][0]["review"]
        self.assertTrue(review["referred"])
        self.assertEqual(review["referral"], "Allergy clinic, KNH — Unsure which drug")
        task = self.task()
        self.assertEqual(task.status, "PENDING")
        self.assertEqual(task.outcome, "referred")
        # The result comes back: the reviewer confirms it, which closes the review.
        self.client.post(
            reverse("care-allergy-verify", args=[record_id]),
            {"verification_status": "CONFIRMED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(self.task().status, "COMPLETED")
        self.assertEqual(self.task().outcome, "confirmed")

    def test_repeated_submission_is_deduplicated(self):
        first = self.suspect()
        second = self.suspect()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        with platform_admin_context():
            self.assertEqual(
                AllergyRecord.objects.filter(patient_id=self.pid, suspected=True).count(),
                1,
            )
            self.assertEqual(
                CareTask.objects.filter(
                    patient_id=self.pid, action_code=allergy_review.ACTION
                ).count(),
                1,
            )

    def test_cross_tenant_allergy_record_is_not_exposed(self):
        record_id = self.suspect().data["records"][0]["id"]
        with platform_admin_context():
            other_org = Organization.objects.create(
                name=f"Other {uuid.uuid4().hex}",
                slug=f"other-{uuid.uuid4().hex[:8]}",
            )
            other = User.objects.create_user(
                email=f"cross-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=other_org,
                is_active=True,
                first_name="Cross",
                last_name="Tenant",
            )
        response = self.client.post(
            reverse("care-allergy-verify", args=[record_id]),
            {"verification_status": "CONFIRMED"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {issue_tokens(other)[0]}",
        )
        self.assertIn(response.status_code, (403, 404))
