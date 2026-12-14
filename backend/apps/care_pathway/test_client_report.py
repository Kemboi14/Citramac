"""The full client report: who may open it, that it covers every triage and
intake, and that confidential content follows the same rules as its own screen."""

import uuid

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.mhp_program.models import PsychotherapySession
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .models import TriageEncounter
from .tests import CarePathwayApiTestCase

THERAPY_TEXT = "Disclosed a family secret in session"


class ClientReportTests(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        self.pid = self.register().data["patient_id"]

    def report(self, **query):
        return self.client.get(reverse("care-client-report", args=[self.pid]), query, **self.auth)

    def test_front_desk_cannot_open_it(self):
        self.assertEqual(self.report().status_code, 403)

    def test_every_triage_is_listed_first_to_latest(self):
        self.make_clinical()
        self.register(patient_id=self.pid)
        response = self.report()
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            arrivals = list(
                TriageEncounter.objects.filter(patient_id=self.pid)
                .order_by("arrival_at")
                .values_list("id", flat=True)
            )
        self.assertEqual([t["id"] for t in response.data["triages"]], [str(a) for a in arrivals])
        self.assertEqual(len(arrivals), 2)
        for key in (
            "intakes",
            "interventions",
            "outcomes",
            "admissions",
            "group_sessions",
            "billing",
            "activity",
        ):
            self.assertIn(key, response.data)

    def test_opening_it_is_audited(self):
        self.make_clinical()
        self.report()
        with platform_admin_context():
            entries = AuditLogEntry.objects.filter(
                object_id=str(self.pid), action=AuditLogEntry.ACTION_VIEW
            )
            self.assertTrue(
                any((e.field_diff or {}).get("report") == "full client report" for e in entries)
            )

    def test_psychotherapy_content_only_for_the_care_team(self):
        self.make_clinical()
        with platform_admin_context():
            therapist = User.objects.create_user(
                email=f"therapist-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
            PsychotherapySession.objects.create(
                organization=self.org,
                patient_id=self.pid,
                session_type="INDIVIDUAL",
                therapist=therapist,
                session_notes=THERAPY_TEXT,
                extra={"process_notes": THERAPY_TEXT},
            )
        response = self.report()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(THERAPY_TEXT, str(response.data))
        sessions = [g for g in response.data["interventions"] if g["id"] == "psychotherapy"]
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0]["records"][0]["restricted"])

    def test_the_therapy_overview_withholds_notes_outside_the_care_team(self):
        """Audit 2026-12-07: the session list carried every signed note's text."""
        from .models import TherapyEpisode

        self.make_clinical()
        with platform_admin_context():
            therapist = User.objects.create_user(
                email=f"therapist-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
            )
            course = TherapyEpisode.objects.create(
                organization=self.org, patient_id=self.pid, modality="INDIVIDUAL"
            )
            PsychotherapySession.objects.create(
                organization=self.org,
                patient_id=self.pid,
                session_type="INDIVIDUAL",
                therapist=therapist,
                session_notes=THERAPY_TEXT,
                extra={"therapy_episode": str(course.pk)},
            )
        response = self.client.get(reverse("care-client-therapy", args=[self.pid]), **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        [row] = response.data["results"][0]["sessions"]
        self.assertTrue(row["withheld"])
        self.assertNotIn(THERAPY_TEXT, str(response.data))

    def test_a_recorded_episode_outcome_is_shown_with_its_time(self):
        self.make_clinical()
        recorded = self.client.post(
            reverse("care-client-episode-outcome", args=[self.pid]),
            {"outcome": "LOST", "reason": "No contact after three attempts"},
            format="json",
            **self.auth,
        )
        self.assertEqual(recorded.status_code, 201, recorded.data)
        # The episode's own record as well as the whole-client report.
        for report in (self.report(), self.report(episode=recorded.data["episode"])):
            self.assertEqual(report.status_code, 200, report.data)
            outcome = report.data["outcomes"]["episode_outcome"]
            self.assertEqual(outcome["reason"], "No contact after three attempts")
            self.assertTrue(outcome["recorded_on"])

    def test_print_preview_renders(self):
        self.make_clinical()
        response = self.client.get(
            reverse("care-client-report-print", args=[self.pid]), **self.auth
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Triage (1)", response.content)

    def test_one_record_prints_on_its_own(self):
        self.make_clinical()
        report = self.report().data
        url = reverse("care-client-report-print", args=[self.pid])
        triage = report["triages"][0]
        self.assertTrue(triage["answers"] is not None)
        missing = self.client.get(url, {"part": "intake", "item": "nope"}, **self.auth)
        self.assertEqual(missing.status_code, 404)
        unknown = self.client.get(url, {"part": "everything", "item": "x"}, **self.auth)
        self.assertEqual(unknown.status_code, 404)


class EpisodeRecordTests(CarePathwayApiTestCase):
    """An episode stands alone (2026-12-03): its record holds only its own work."""

    def setUp(self):
        super().setUp()
        self.make_clinical()
        first_registration = self.register()
        self.pid = first_registration.data["patient_id"]
        self.first_triage_id = first_registration.data["triage_encounter_id"]
        from django.utils import timezone

        from .models import EpisodeOfCare

        with platform_admin_context():
            first = EpisodeOfCare.objects.get(patient_id=self.pid)
            first.status = "finished"
            first.period_end = timezone.now()
            first.save()
        self.first = first
        self.register(patient_id=self.pid)  # returns: a new episode and triage

    def test_episodes_are_listed_and_each_record_holds_only_its_own_triage(self):
        listed = self.client.get(
            reverse("care-client-episodes", args=[self.pid]), **self.auth
        ).data["results"]
        self.assertEqual(len(listed), 2)
        self.assertFalse(listed[1]["open"])
        self.assertEqual(listed[1]["id"], str(self.first.pk))
        url = reverse("care-client-report", args=[self.pid])
        for row in listed:
            record = self.client.get(url, {"episode": row["id"]}, **self.auth)
            self.assertEqual(record.status_code, 200, record.data)
            self.assertEqual(len(record.data["triages"]), 1)
            self.assertEqual(record.data["episode"]["id"], row["id"])
        whole = self.client.get(url, **self.auth).data
        self.assertEqual(len(whole["triages"]), 2)

    def test_another_clients_episode_is_not_found(self):
        other = self.register(full_name="Brian Otieno Odhiambo").data["patient_id"]
        url = reverse("care-client-report", args=[other])
        self.assertEqual(
            self.client.get(url, {"episode": str(self.first.pk)}, **self.auth).status_code, 404
        )

    def test_snapshot_and_new_safety_plan_do_not_carry_episode_specific_content(self):
        from django.utils import timezone

        from .models import CareTask, SafetyPlan, TriageAssessment
        from .plan_extras import open_safety_plan

        with platform_admin_context():
            old_triage = TriageEncounter.objects.get(pk=self.first_triage_id)
            signed_at = timezone.now()
            TriageAssessment.objects.create(
                organization=self.org,
                triage_encounter=old_triage,
                status="COMPLETED",
                answers={"schema": "v5"},
                final_priority="GREEN",
                signed_at=signed_at,
                signed_by=self.nurse,
            )
            old_triage.status = TriageEncounter.STATUS_COMPLETED
            old_triage.priority = "GREEN"
            old_triage.triage_version = 1
            old_triage.last_triaged_at = signed_at
            old_triage.last_triaged_by = self.nurse
            old_triage.save()
            SafetyPlan.objects.create(
                organization=self.org,
                patient_id=self.pid,
                episode=self.first,
                version=1,
                warning_signs="Old episode warning signs",
                signed_at=signed_at,
                signed_by=self.nurse,
            )
            old_task = CareTask.objects.create(
                organization=self.org,
                patient_id=self.pid,
                triage_encounter=old_triage,
                action_code="test",
                action_label="Old episode task",
                owner="Nurse",
            )
        self.assertEqual(old_task.episode_id, self.first.pk)

        with platform_admin_context():
            new_plan = open_safety_plan(old_triage.patient, self.nurse)
        self.assertEqual(new_plan.episode_id, self.register_episode_id())
        self.assertEqual(new_plan.version, 2)
        self.assertEqual(new_plan.warning_signs, "")
        from .attention import my_tasks

        self.assertNotIn(
            str(old_task.pk),
            {task["key"].removeprefix("caretask:") for task in my_tasks(self.nurse)},
        )

        snapshot = self.client.get(reverse("care-client-snapshot", args=[self.pid]), **self.auth)
        self.assertEqual(snapshot.status_code, 200, snapshot.data)
        self.assertEqual(snapshot.data["presenting_concern"], "")
        self.assertIsNone(snapshot.data["triage"])
        banner = self.client.get(reverse("care-client-banner", args=[self.pid]), **self.auth)
        self.assertIsNone(banner.data["latest_signed_triage_encounter_id"])

    def register_episode_id(self):
        from .models import EpisodeOfCare

        with platform_admin_context():
            return (
                EpisodeOfCare.objects.filter(patient_id=self.pid).exclude(pk=self.first.pk).get().pk
            )


class RegistrationNewEpisodeTests(CarePathwayApiTestCase):
    """Front Desk starts a returning client's new episode from search (2026-12-03)."""

    def test_front_desk_starts_a_new_episode_and_sees_no_clinical_content(self):
        from django.utils import timezone

        from .models import EpisodeOfCare

        pid = self.register().data["patient_id"]
        with platform_admin_context():
            first = EpisodeOfCare.objects.get(patient_id=pid)
            first.status, first.period_end = "finished", timezone.now()
            first.save()
        found = self.client.get(
            reverse("care-registration-search"), {"q": "Amina"}, **self.auth
        ).data["results"]
        self.assertFalse(next(r for r in found if r["id"] == pid)["in_care"])
        url = reverse("care-registration-new-episode", args=[pid])
        started = self.client.post(
            url, {"client_request_id": str(uuid.uuid4())}, format="json", **self.auth
        )
        self.assertEqual(started.status_code, 201, started.data)
        self.assertTrue(started.data["episode_started"])
        self.assertFalse(started.data["open_triage"])
        self.assertEqual(
            set(started.data),
            {"triage_encounter_id", "patient_id", "episode_started", "open_triage"},
        )
        with platform_admin_context():
            triage = TriageEncounter.objects.get(pk=started.data["triage_encounter_id"])
            self.assertNotEqual(triage.episode_id, first.pk)
            self.assertEqual(
                EpisodeOfCare.objects.filter(
                    patient_id=pid, status__in=EpisodeOfCare.OPEN_STATUSES
                ).count(),
                1,
            )


class ReportDateFormatTests(SimpleTestCase):
    def test_iso_text_and_datetimes_are_shown_the_same_way(self):
        from datetime import UTC, datetime

        from .client_report import _when

        moment = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
        self.assertEqual(_when(moment.isoformat()), _when(moment))
        self.assertTrue(_when(moment))
        self.assertEqual((_when(None), _when("")), ("", ""))
