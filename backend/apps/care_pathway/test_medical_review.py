"""Signing a medical review: who may, what it needs, and the work it closes and
raises (medical_review.py)."""

import uuid
from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.client_registry.models import Patient
from apps.dha_interop.models import LoincCodeIndex
from apps.lims.models import LabOrder
from apps.tenancy.context import platform_admin_context
from apps.triage.models import VitalSigns

from . import care_plan, medical_review, services, triage_care_plan
from .models import (
    BillingService,
    CarePlanActivity,
    CareTask,
    ChargeItem,
    InterventionRecord,
    ObservationLevelChange,
)
from .test_intake import IntakeTestCase


class ReviewTestCase(IntakeTestCase):
    def setUp(self):
        super().setUp()
        self.make_clinical(role_name="Doctor")
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            self.episode = services.get_or_open_episode(patient, self.nurse)
            plan = services.writable_care_plan(patient, self.nurse)
            self.action = care_plan.decide_action(plan, self.nurse, "medical_review", "ADDED")
            # As the triage signature raises it: a focus the plan never completes.
            self.urgent = CareTask.objects.create(
                organization=self.org,
                patient=patient,
                episode=self.episode,
                action_code="urgent_medical_review",
                action_label="Urgent medical review",
                owner="Medical officer on duty",
                focus_type="URGENT_MEDICAL_REVIEW",
                care_plan_activity=self.action,
            )

    def payload(self, **extra):
        return {
            "client_request_id": uuid.uuid4().hex,
            "reason": "PHYSICAL_SYMPTOMS",
            "findings": "Headache for two days; examination normal",
            "physical_cause": "UNLIKELY",
            "impression": "Tension headache",
            "outcome": medical_review.FIT,
            "plan": {"actions": [], "note": "Simple analgesia"},
            **extra,
        }

    def post(self, **extra):
        return self.client.post(
            reverse("care-medical-review", args=[self.pid]),
            self.payload(**extra),
            format="json",
            **self.auth,
        )

    def signed(self, **extra):
        response = self.post(**extra)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def reload(self):
        with platform_admin_context():
            self.urgent.refresh_from_db()
            self.action.refresh_from_db()


class MedicalReviewTests(ReviewTestCase):
    def test_fit_closes_the_urgent_task_and_completes_the_action(self):
        data = self.signed()
        self.reload()
        self.assertEqual(data["intervention"], "Medical review — Physical symptoms")
        self.assertIn("Fit for care here", data["outcome"])
        self.assertIn("Tension headache", data["outcome"])
        self.assertEqual(
            data["medical_review"],
            {
                "reason": "PHYSICAL_SYMPTOMS",
                "physical_cause": "UNLIKELY",
                "impression": "Tension headache",
                "outcome": medical_review.FIT,
                "re_review_at": None,
            },
        )
        self.assertEqual(self.urgent.status, "COMPLETED")
        self.assertEqual(self.urgent.completed_by_id, self.nurse.pk)
        self.assertEqual(self.action.status, "COMPLETED")
        last = self.client.get(
            reverse("care-medical-review-summary", args=[self.pid]), **self.auth
        ).data
        self.assertTrue(last["can_sign"])
        self.assertEqual(data["next_action"], "Simple analgesia")

    def test_fit_leaves_the_action_open_while_more_reviews_are_planned(self):
        with platform_admin_context():
            CarePlanActivity.objects.filter(pk=self.action.pk).update(planned_sessions=2)
        self.signed()
        self.reload()
        self.assertEqual(self.action.status, "ACTIVE")
        self.signed()
        self.reload()
        self.assertEqual(self.action.status, "COMPLETED")

    def test_re_review_raises_a_dated_task_only_the_next_review_completes(self):
        with platform_admin_context():
            # Even the last planned review does not complete the action.
            CarePlanActivity.objects.filter(pk=self.action.pk).update(planned_sessions=1)
        due = timezone.now() + timedelta(hours=6)
        self.signed(outcome=medical_review.RE_REVIEW, re_review_at=due.isoformat())
        self.reload()
        self.assertEqual((self.urgent.status, self.action.status), ("COMPLETED", "ACTIVE"))
        with platform_admin_context():
            task = CareTask.objects.get(patient_id=self.pid, action_code="medical_re_review")
        self.assertEqual((task.due_at, task.assignee_id), (due, self.nurse.pk))
        ticked = self.client.patch(
            reverse("care-task", args=[task.pk]),
            {"status": "COMPLETED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(ticked.status_code, 400, ticked.data)
        self.signed()
        with platform_admin_context():
            task.refresh_from_db()
        self.assertEqual(task.status, "COMPLETED")

    def test_transfer_raises_one_urgent_task_on_the_referral_action(self):
        for urgency in ("urgent", "asap"):
            details = {"destination": "MTRH", "reason": "Needs ICU", "urgency": urgency}
            self.signed(outcome=medical_review.TRANSFER, plan={"transfer": details})
        self.reload()
        self.assertEqual(self.action.status, "ACTIVE")
        with platform_admin_context():
            task = CareTask.objects.get(patient_id=self.pid, action_code="emergency_transfer")
            self.assertEqual((task.priority, task.action_label), ("asap", "Transfer to MTRH"))
            self.assertEqual(task.care_plan_activity.action_key, "referral")
            self.assertNotEqual(task.care_plan_activity.priority, "GREEN")

    def test_every_missing_field_is_named(self):
        url = reverse("care-medical-review", args=[self.pid])
        response = self.client.post(url, {}, format="json", **self.auth)
        self.assertEqual(response.status_code, 400)
        self.assertIn("client_request_id", response.data)
        response = self.client.post(url, {"client_request_id": "empty"}, format="json", **self.auth)
        self.assertEqual(response.status_code, 400)
        for field in ("reason", "findings", "physical_cause", "outcome"):
            self.assertIn(field, str(response.data))
        for when in (None, "tomorrow", (timezone.now() - timedelta(hours=1)).isoformat()):
            late = self.post(outcome=medical_review.RE_REVIEW, re_review_at=when)
            self.assertEqual(late.status_code, 400)
            self.assertIn("re_review_at", str(late.data))
        self.reload()
        self.assertEqual(self.urgent.status, "INITIATED")

    def test_a_repeated_request_is_recorded_and_charged_once(self):
        with platform_admin_context():
            BillingService.objects.update_or_create(
                organization=self.org,
                name="Medical Review",
                defaults={"rate": "1500", "active": True},
            )
        first = self.signed(client_request_id="same")
        self.assertEqual(self.signed(client_request_id="same")["id"], first["id"])
        with platform_admin_context():
            records = InterventionRecord.objects.filter(patient_id=self.pid)
            self.assertEqual(records.count(), 1)
            self.assertEqual(ChargeItem.objects.filter(intervention__in=records).count(), 1)

    def test_correcting_a_review_reopens_what_it_closed(self):
        record = self.signed()
        response = self.client.post(
            reverse("care-intervention-void", args=[record["id"]]),
            {"reason": "Wrong client"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.reload()
        self.assertEqual((self.urgent.status, self.action.status), ("PENDING", "ACTIVE"))
        self.assertIsNone(self.urgent.completed_at)

    def test_correcting_an_earlier_review_leaves_a_later_one_standing(self):
        first = self.signed()
        self.signed()
        self.client.post(
            reverse("care-intervention-void", args=[first["id"]]),
            {"reason": "Wrong client"},
            format="json",
            **self.auth,
        )
        self.reload()
        self.assertEqual((self.urgent.status, self.action.status), ("COMPLETED", "COMPLETED"))

    def test_the_generic_delivery_form_no_longer_records_one(self):
        response = self.client.post(
            reverse("care-client-interventions", args=[self.pid]),
            {"module": "medical_review", "note": "Reviewed"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400, response.data)


class MedicalReviewPlanTests(ReviewTestCase):
    """The plan's actions are carried out by the signature, all or none."""

    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.ward_nurse = User.objects.create_user(
                email=f"ward-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                first_name="Ward",
                last_name="Nurse",
                organization=self.org,
                is_active=True,
            )
            self.ward_nurse.roles.add(Role.objects.get(organization=None, system_key="nurse"))
            self.doctor = User.objects.create_user(
                email=f"doc-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                first_name="Other",
                last_name="Doctor",
                organization=self.org,
                is_active=True,
            )
            self.doctor.roles.add(Role.objects.get(organization=None, system_key="doctor"))
            self.code, _ = LoincCodeIndex.objects.get_or_create(
                code="T-1", defaults={"description": "Test analyte"}
            )
        self.due = timezone.now() + timedelta(hours=4)

    def actions(self):
        due, nurse = self.due.isoformat(), str(self.ward_nurse.pk)
        return [
            {"kind": "LAB_TESTS", "codes": ["T-1"], "priority": "urgent"},
            {"kind": "REPEAT_VITALS", "assignee": nurse, "due_at": due},
            {"kind": "OBSERVATION_LEVEL", "level": "INTERMITTENT_15", "reason": "Unsteady"},
            {"kind": "PSYCHIATRIC_REVIEW", "urgent": True},
            {
                "kind": "NURSING_INSTRUCTION",
                "text": "Encourage fluids",
                "assignee": nurse,
                "due_at": due,
            },
            {
                "kind": "OTHER",
                "text": "Call the family",
                "assignee": str(self.doctor.pk),
                "due_at": due,
            },
        ]

    def progress(self, record):
        response = self.client.get(
            reverse("care-medical-review-plan", args=[record["id"]]), **self.auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_signing_carries_out_every_action_and_tracks_it(self):
        with patch("apps.care_pathway.task_notify.team_task_raised") as told:
            record = self.signed(plan={"actions": self.actions(), "note": "Family informed"})
        self.assertEqual(told.call_args.args[0].owner, "Psychiatry")
        for words in ("Test analyte", "Encourage fluids", "Call the family", "Family informed"):
            self.assertIn(words, record["next_action"])
        with platform_admin_context():
            order = LabOrder.objects.get(encounter__patient_id=self.pid)
            self.assertEqual((order.priority, order.ordered_by_id), ("urgent", self.nurse.pk))
            level = ObservationLevelChange.objects.get(patient_id=self.pid)
            self.assertEqual(level.level, "INTERMITTENT_15")
            review = CareTask.objects.get(
                patient_id=self.pid, focus_type="PSYCHIATRIC_REVIEW_REQUEST"
            )
            self.assertEqual((review.priority, review.owner), ("urgent", "Psychiatry"))
            fluids = CareTask.objects.get(action_label="Encourage fluids")
            self.assertEqual(fluids.assignee_id, self.ward_nurse.pk)
            self.assertIn(record["id"], triage_care_plan.task_link(fluids))
        plan = self.progress(record)
        self.assertEqual(
            [r["status"] for r in plan["actions"]],
            ["Ordered", "To do", "In effect", "To do", "To do", "To do"],
        )
        # Marked done from the opened review; the psychiatric review is not.
        self.assertIsNone(plan["actions"][3]["task"])
        done = self.client.patch(
            reverse("care-task", args=[plan["actions"][4]["task"]]),
            {"status": "COMPLETED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertTrue(self.progress(record)["actions"][4]["done"])

    def test_one_failing_action_signs_nothing(self):
        actions = self.actions()
        actions[2]["level"] = "UNKNOWN"
        response = self.post(plan={"actions": actions})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Observation level", str(response.data))
        self.reload()
        self.assertEqual(self.urgent.status, "INITIATED")
        with platform_admin_context():
            self.assertFalse(LabOrder.objects.filter(encounter__patient_id=self.pid).exists())
            self.assertFalse(InterventionRecord.objects.filter(patient_id=self.pid).exists())

    def test_nursing_work_is_given_to_a_nurse_by_name(self):
        for assignee in ("", str(self.doctor.pk), str(uuid.uuid4())):
            row = {**self.actions()[4], "assignee": assignee}
            response = self.post(plan={"actions": [row]})
            self.assertEqual(response.status_code, 400)
            self.assertIn("choose the nurse", str(response.data))

    def test_a_re_review_and_a_transfer_need_their_plan(self):
        response = self.post(
            outcome=medical_review.RE_REVIEW, re_review_at=self.due.isoformat(), plan={}
        )
        self.assertIn("add an action or a note", str(response.data))
        response = self.post(outcome=medical_review.TRANSFER, plan={})
        self.assertIn("where the client is going", str(response.data))
        self.signed(plan={})  # fit for care here needs nothing more

    def test_recording_vital_signs_completes_the_repeat_once_due(self):
        self.signed(plan={"actions": [self.actions()[1]]})
        with platform_admin_context():
            task = CareTask.objects.get(action_code="medical_repeat_vitals")
            patient = Patient.objects.get(pk=self.pid)
            encounter = services.clinical_encounter_for(patient, self.episode, self.nurse)
            for hours, status in ((1, "INITIATED"), (4.1, "COMPLETED")):
                VitalSigns.objects.create(
                    organization=self.org,
                    encounter=encounter,
                    heart_rate=80,
                    recorded_by=self.ward_nurse,
                    recorded_at=timezone.now() + timedelta(hours=hours),
                )
                task.refresh_from_db()
                self.assertEqual(task.status, status)
            self.assertEqual(task.completed_by_id, self.ward_nurse.pk)


class MedicalReviewPermissionTests(IntakeTestCase):
    def test_a_nurse_reads_the_summary_but_cannot_sign(self):
        summary = self.client.get(
            reverse("care-medical-review-summary", args=[self.pid]), **self.auth
        )
        self.assertEqual((summary.status_code, summary.data["can_sign"]), (200, False))
        response = self.client.post(
            reverse("care-medical-review", args=[self.pid]), {}, format="json", **self.auth
        )
        self.assertEqual(response.status_code, 403)
