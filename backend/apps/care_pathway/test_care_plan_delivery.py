"""Care plan goals and who delivers each action (care_plan_delivery, 2026-11-27)."""

from django.urls import reverse

from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .models import CarePlanGoal
from .test_care_plan import CarePlanTestCase


class DeliveryTestCase(CarePlanTestCase):
    def add_goal(self, **body):
        return self.client.post(
            reverse("care-plan-goals", args=[self.pid]),
            {"category": "SYMPTOMS", "description": "Improve anxiety management", **body},
            format="json",
            **self.auth,
        )

    def deliver(self, key, auth=None, **body):
        return self.client.patch(
            reverse("care-plan-action-delivery", args=[self.pid, key]),
            body,
            format="json",
            **(auth or self.auth),
        )

    def action(self, ws, key):
        return next(a for a in ws["actions"] if a["key"] == key)


class SigningNeedsGoalsAndResponsibilityTests(DeliveryTestCase):
    def test_a_plan_without_goals_or_a_responsible_clinician_cannot_be_signed(self):
        self.decide("outpatient", "ADDED")
        blocked = self.confirm(fill=False)
        self.assertEqual(blocked.status_code, 400)
        items = blocked.data["outstanding"]
        self.assertIn("At least one treatment goal", items)
        self.assertIn("Link Outpatient care / follow-up to a goal", items)
        self.assertIn("Name who is responsible for Outpatient care / follow-up", items)

        goal_id = self.add_goal().data["goals"][0]["id"]
        ws = self.ws().data
        eligible = self.action(ws, "outpatient")["eligible"]
        self.assertTrue(eligible)
        ws = self.deliver(
            "outpatient", goals=[goal_id], responsible=eligible[0]["id"], frequency="WEEKLY"
        ).data
        act = self.action(ws, "outpatient")
        self.assertEqual(act["goal_ids"], [goal_id])
        self.assertEqual(act["responsible"]["id"], eligible[0]["id"])
        self.assertEqual(act["frequency"], "WEEKLY")
        from datetime import date, timedelta

        self.details(review_date=(date.today() + timedelta(days=14)).isoformat())
        self.assertIn("Primary clinician", self.confirm(fill=False).data["outstanding"])
        self.details(primary_clinician=self.ws().data["primary_candidates"][0]["id"])

        self.assertEqual(self.confirm(fill=False).status_code, 200)
        ws = self.ws().data
        self.assertEqual(ws["goals"][0]["signed_in_version"], 1)
        version = ws["version"]
        from .models import CarePlanVersion

        with platform_admin_context():
            snap = CarePlanVersion.objects.get(care_plan__patient_id=self.pid, version=version)
        self.assertEqual(snap.snapshot["goal_rows"][0]["description"], "Improve anxiety management")
        self.assertEqual(snap.snapshot["delivery"]["outpatient"]["goals"], [goal_id])
        # The checklist steps went to the responsible clinician.
        with platform_admin_context():
            from .models import CarePlanTask

            owners = set(
                CarePlanTask.objects.filter(activity__action_key="outpatient").values_list(
                    "assignee_id", flat=True
                )
            )
        self.assertEqual({str(o) for o in owners}, {eligible[0]["id"]})

    def test_goal_and_frequency_codes_are_served_codes(self):
        self.assertEqual(self.add_goal(category="MADE_UP").status_code, 400)
        self.assertEqual(self.add_goal(description="x").status_code, 400)
        self.decide("outpatient", "ADDED")
        self.assertEqual(self.deliver("outpatient", frequency="HOURLY").status_code, 400)


class ScopeOfPracticeTests(DeliveryTestCase):
    def test_only_staff_whose_role_covers_the_action_can_be_responsible(self):
        self.decide("therapy", "ADDED")
        ws = self.ws().data
        act = self.action(ws, "therapy")
        self.assertEqual(act["scope"], "someone who delivers psychotherapy")
        eligible = {p["id"] for p in act["eligible"]}
        outsiders = [s for s in ws["staff"] if s["id"] not in eligible]
        self.assertTrue(
            outsiders, "the test needs a clinician without the psychotherapy permission"
        )
        refused = self.deliver("therapy", responsible=outsiders[0]["id"])
        self.assertEqual(refused.status_code, 400)
        self.assertIn("responsible", refused.data)


class SignedGoalsAreNeverEditedTests(DeliveryTestCase):
    def test_a_signed_goal_is_ended_with_an_outcome_not_edited_or_deleted(self):
        self.decide("outpatient", "ADDED")
        self.assertEqual(self.confirm().status_code, 200)
        goal_id = self.ws().data["goals"][0]["id"]
        url = reverse("care-plan-goal", args=[self.pid, goal_id])

        edited = self.client.patch(
            url, {"description": "Something else"}, format="json", **self.auth
        )
        self.assertEqual(edited.status_code, 400)
        self.assertEqual(self.client.delete(url, **self.auth).status_code, 400)

        end = reverse("care-plan-goal-end", args=[self.pid, goal_id])
        self.assertEqual(
            self.client.post(end, {"outcome": "ACHIEVED"}, format="json", **self.auth).status_code,
            400,
        )
        ended = self.client.post(
            end,
            {"outcome": "PARTLY_ACHIEVED", "reason": "Sleep better, anxiety persists"},
            format="json",
            **self.auth,
        )
        self.assertEqual(ended.status_code, 200)
        with platform_admin_context():
            goal = CarePlanGoal.objects.get(pk=goal_id)
        self.assertEqual(goal.outcome, "PARTLY_ACHIEVED")
        self.assertEqual(goal.description, "Improve anxiety management")
        # With its only goal ended, the action must be linked to a new goal before re-signing.
        self.assertIn(
            "Link Outpatient care / follow-up to a goal",
            self.confirm(fill=False).data["outstanding"],
        )

    def test_a_draft_goal_can_be_edited_and_removed(self):
        goal_id = self.add_goal().data["goals"][0]["id"]
        url = reverse("care-plan-goal", args=[self.pid, goal_id])
        ws = self.client.patch(url, {"target_date": "2026-12-31"}, format="json", **self.auth).data
        self.assertEqual(str(ws["goals"][0]["target_date"]), "2026-12-31")
        self.assertEqual(self.client.delete(url, **self.auth).data["goals"], [])


class ReassignmentTests(DeliveryTestCase):
    def test_a_signed_action_is_reassigned_only_by_the_coordinator_with_a_reason(self):
        self.make_clinical(self.psych)
        self.decide("outpatient", "ADDED")
        self.assertEqual(self.confirm().status_code, 200)
        act = self.action(self.ws().data, "outpatient")
        current = act["responsible"]["id"]
        other = str(self.psych.pk) if current != str(self.psych.pk) else str(self.nurse.pk)

        # Not the coordinator, no assigner permission: refused.
        self.assertEqual(self.deliver("outpatient", responsible=other).status_code, 403)

        with platform_admin_context():
            from apps.care_pathway.models import EpisodeOfCare

            episode = EpisodeOfCare.objects.get(care_plan__patient_id=self.pid)
            episode.care_manager_id = self.nurse.pk
            episode.save(update_fields=["care_manager"])

        no_reason = self.deliver("outpatient", responsible=other)
        self.assertEqual(no_reason.status_code, 400)
        self.assertIn("reason", no_reason.data)
        moved = self.deliver("outpatient", responsible=other, reason="Leave from Monday")
        self.assertEqual(moved.status_code, 200, moved.data)
        self.assertEqual(self.action(moved.data, "outpatient")["responsible"]["id"], other)
        with platform_admin_context():
            from .models import CarePlanTask

            open_owners = set(
                CarePlanTask.objects.filter(
                    activity__action_key="outpatient", done_at__isnull=True
                ).values_list("assignee_id", flat=True)
            )
            audited = AuditLogEntry.objects.filter(
                field_diff__event="CARE_PLAN_ACTION_ASSIGNED",
                field_diff__reason="Leave from Monday",
            ).exists()
        self.assertEqual({str(o) for o in open_owners}, {other})
        self.assertTrue(audited)
        # The newly responsible clinician is told without the intervention named
        # in the preview, and the notice opens the action itself.
        with platform_admin_context():
            from apps.notifications.models import Notification

            from .care_plan_delivery import _notify
            from .models import CarePlanActivity

            activity = CarePlanActivity.objects.get(
                care_plan__patient_id=self.pid, action_key="outpatient"
            )
            _notify(activity, self.psych, self.nurse)
            told = Notification.objects.filter(recipient=self.psych, category="CARE_TASK").latest(
                "created_at"
            )
        self.assertEqual(told.title, "Intervention assigned")
        self.assertEqual(told.module, "Care plan")
        self.assertTrue(told.subject_label)
        self.assertNotIn("Outpatient", told.body)
        self.assertTrue(told.link.endswith("/actions/outpatient"), told.link)


class MyWorkTests(DeliveryTestCase):
    def _signed_outpatient(self):
        self.decide("outpatient", "ADDED")
        goal = self.add_goal().data["goals"][0]["id"]
        self.assertEqual(
            self.deliver("outpatient", goals=[goal], responsible=str(self.nurse.pk)).status_code,
            200,
        )
        self.assertEqual(self.confirm().status_code, 200)
        return self.action(self.ws().data, "outpatient")

    def test_the_responsible_clinician_sees_the_intervention_and_its_counts(self):
        act = self._signed_outpatient()
        self.assertEqual(act["responsible"]["id"], str(self.nurse.pk))
        tasks = self.client.get(reverse("care-my-tasks"), **self.auth).data["results"]
        mine = [t for t in tasks if t["key"] == f"plan-action:{act['id']}"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["why"], "You are responsible")
        self.assertEqual(mine[0]["state"], "assigned")
        self.assertIn("Improve anxiety management", mine[0]["text"])
        self.assertIn("/actions/outpatient", mine[0]["link"])

        counts = self.client.get(reverse("care-dashboard"), **self.auth).data["mine"][
            "interventions"
        ]
        self.assertEqual(counts, {"assigned": 1, "in_progress": 0, "completed": 0})

    def test_a_session_is_booked_with_the_responsible_clinician(self):
        from apps.client_registry.models import Appointment

        act = self._signed_outpatient()
        url = reverse("care-plan-action-sessions", args=[self.pid, "outpatient"])
        body = {"scheduled_for": "2030-01-07T09:00", "client_request_id": "book-1"}
        first = self.client.post(url, body, format="json", **self.auth)
        self.assertEqual(first.status_code, 201, first.data)
        again = self.client.post(url, body, format="json", **self.auth)
        self.assertEqual(again.data["id"], first.data["id"])  # a retry books nothing new
        with platform_admin_context():
            appointment = Appointment.objects.get(pk=first.data["id"])
        self.assertEqual(str(appointment.provider_id), act["responsible"]["id"])
        self.assertEqual(appointment.care_plan_activity_id is not None, True)
        self.assertEqual(appointment.reason, "CARE_PLAN_SESSION")

    def test_an_unsigned_action_cannot_be_booked(self):
        self.decide("outpatient", "ADDED")
        refused = self.client.post(
            reverse("care-plan-action-sessions", args=[self.pid, "outpatient"]),
            {"scheduled_for": "2030-01-07T09:00"},
            format="json",
            **self.auth,
        )
        self.assertEqual(refused.status_code, 400)


class ReviewCycleTests(DeliveryTestCase):
    def _signed(self):
        self.decide("outpatient", "ADDED")
        self.assertEqual(self.confirm().status_code, 200)

    def test_a_plan_is_signed_with_a_future_review_date(self):
        self.decide("outpatient", "ADDED")
        self.assertEqual(self.details(review_date="2020-01-01").status_code, 400)
        self.fill_delivery()
        self.details(review_date="")
        items = self.confirm(fill=False).data["outstanding"]
        self.assertIn("Next review date (after today)", items)

    def test_a_review_records_the_decision_and_the_next_date_and_is_due_for_the_coordinator(self):
        from datetime import date, timedelta

        from .models import CarePlan, EpisodeOfCare

        self._signed()
        with platform_admin_context():
            episode = EpisodeOfCare.objects.get(care_plan__patient_id=self.pid)
            episode.care_manager_id = self.nurse.pk
            episode.save(update_fields=["care_manager"])
            CarePlan.objects.filter(episode=episode).update(review_date=date.today())
        tasks = self.client.get(reverse("care-my-tasks"), **self.auth).data["results"]
        self.assertTrue(any(t["key"].startswith("plan-review:") for t in tasks))

        url = reverse("care-plan-reviews", args=[self.pid])
        self.assertEqual(
            self.client.post(
                url,
                {"decision": "CONTINUE", "summary": "Too short"[:5]},
                format="json",
                **self.auth,
            ).status_code,
            400,
        )
        nxt = (date.today() + timedelta(days=14)).isoformat()
        ws = self.client.post(
            url,
            {
                "decision": "CONTINUE",
                "summary": "Progressing; keep weekly sessions.",
                "next_review_date": nxt,
            },
            format="json",
            **self.auth,
        ).data
        self.assertEqual(ws["reviews"][0]["decision"], "CONTINUE")
        self.assertEqual(str(ws["review_date"]), nxt)
        tasks = self.client.get(reverse("care-my-tasks"), **self.auth).data["results"]
        self.assertFalse(any(t["key"].startswith("plan-review:") for t in tasks))

    def test_progress_is_recorded_against_a_signed_goal_and_kept(self):
        goal = self.add_goal().data["goals"][0]["id"]
        url = reverse("care-plan-goal-progress", args=[self.pid, goal])
        draft = self.client.post(
            url, {"status": "IMPROVING", "note": "Sleeping better"}, format="json", **self.auth
        )
        self.assertEqual(draft.status_code, 400)  # not signed yet
        self._signed()
        self.assertEqual(
            self.client.post(url, {"status": "IMPROVING"}, format="json", **self.auth).status_code,
            400,
        )
        self.client.post(
            url, {"status": "NO_CHANGE", "note": "Same as last week"}, format="json", **self.auth
        )
        ws = self.client.post(
            url, {"status": "IMPROVING", "note": "Sleeping better"}, format="json", **self.auth
        ).data
        progress = ws["goals"][0]["progress"]
        self.assertEqual([p["status"] for p in progress], ["IMPROVING", "NO_CHANGE"])


class InterventionViewTests(DeliveryTestCase):
    def test_new_types_can_be_added_and_one_page_shows_the_intervention(self):
        self.assertEqual(self.decide("psychoeducation", "ADDED").status_code, 200)
        self.assertEqual(self.decide("sleep_review", "ADDED").status_code, 200)
        self.decide("outpatient", "ADDED")
        signed = self.confirm()
        self.assertEqual(signed.status_code, 200, signed.data)
        view = self.client.get(
            reverse("care-plan-action", args=[self.pid, "psychoeducation"]), **self.auth
        )
        self.assertEqual(view.status_code, 200, view.data)
        data = view.data
        self.assertEqual(data["action"]["title"], "Psychoeducation")
        self.assertEqual(len(data["goals"]), 1)
        self.assertIn("formulation", data["plan"])
        self.assertTrue(data["modules"])
        self.assertIn("client", data)

    def test_the_plan_formulation_is_its_own_text_when_no_assessment_has_one(self):
        ws = self.details(formulation="Low mood and alcohol use affecting work.").data
        self.assertEqual(ws["formulation"]["source"], "plan")
        self.assertEqual(ws["formulation"]["text"], "Low mood and alcohol use affecting work.")


class CompleteActionTests(DeliveryTestCase):
    def test_the_responsible_clinician_completes_an_action_with_a_summary(self):
        self.decide("outpatient", "ADDED")
        goal = self.add_goal().data["goals"][0]["id"]
        self.deliver("outpatient", goals=[goal], responsible=str(self.nurse.pk))
        url = reverse("care-plan-action-complete", args=[self.pid, "outpatient"])
        self.assertEqual(
            self.client.post(
                url, {"summary": "All done here"}, format="json", **self.auth
            ).status_code,
            400,  # not signed yet
        )
        self.assertEqual(self.confirm().status_code, 200)
        self.assertEqual(
            self.client.post(url, {"summary": "short"}, format="json", **self.auth).status_code, 400
        )
        done = self.client.post(
            url,
            {
                "summary": "Follow-up plan agreed; sessions finished.",
                "goal_outcomes": {goal: "KEEP_OPEN"},
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(self.action(done.data, "outpatient")["status"], "COMPLETED")
        self.assertEqual(
            self.client.post(
                url, {"summary": "Again, all finished."}, format="json", **self.auth
            ).status_code,
            400,
        )


class CompletingTheLastActionEndsItsGoalTests(DeliveryTestCase):
    def test_the_last_open_action_of_a_goal_asks_for_the_goal_outcome(self):
        self.decide("outpatient", "ADDED")
        goal = self.add_goal().data["goals"][0]["id"]
        self.deliver("outpatient", goals=[goal], responsible=str(self.nurse.pk))
        self.assertEqual(self.confirm().status_code, 200)
        url = reverse("care-plan-action-complete", args=[self.pid, "outpatient"])
        view = self.client.get(
            reverse("care-plan-action", args=[self.pid, "outpatient"]), **self.auth
        )
        self.assertEqual([g["id"] for g in view.data["action"]["closing_goals"]], [goal])
        body = {"summary": "Follow-up finished as planned."}
        missing = self.client.post(url, body, format="json", **self.auth)
        self.assertEqual(missing.status_code, 400)
        self.assertIn("goal_outcomes", missing.data)
        done = self.client.post(
            url, {**body, "goal_outcomes": {goal: "ACHIEVED"}}, format="json", **self.auth
        )
        self.assertEqual(done.status_code, 200, done.data)
        ended = next(g for g in done.data["goals"] if g["id"] == goal)
        self.assertEqual(ended["outcome"], "ACHIEVED")


class ModulesCommunicateTests(DeliveryTestCase):
    def test_a_module_delivery_links_itself_and_planned_sessions_complete_the_action(self):
        from apps.client_registry.models import Patient
        from apps.tenancy.context import platform_admin_context

        from . import services
        from .models import CarePlanActivity

        self.decide("outpatient", "ADDED")
        goal = self.add_goal().data["goals"][0]["id"]
        self.deliver("outpatient", goals=[goal], responsible=str(self.nurse.pk), planned_sessions=2)
        self.assertEqual(self.confirm().status_code, 200)
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            for _ in range(2):
                services.record_intervention(
                    self.nurse, patient, {"module": "appointments", "intervention": "Session"}
                )
            action = CarePlanActivity.objects.get(
                care_plan__patient=patient, action_key="outpatient"
            )
        self.assertEqual(action.status, "COMPLETED")
        tasks = self.client.get(reverse("care-my-tasks"), **self.auth).data["results"]
        self.assertFalse(any(t["key"] == f"plan-action:{action.pk}" for t in tasks))


class FinishedPlanPromptsTests(DeliveryTestCase):
    def test_goal_outcome_then_discharge_are_prompted_to_the_primary_clinician(self):
        from django.utils import timezone

        from apps.client_registry.models import Patient
        from apps.tenancy.context import platform_admin_context

        from . import care_plan_delivery as d
        from . import services
        from .models import CarePlan

        self.decide("outpatient", "ADDED")
        goal = self.add_goal().data["goals"][0]["id"]
        self.deliver("outpatient", goals=[goal], responsible=str(self.nurse.pk), planned_sessions=1)
        self.assertEqual(self.confirm().status_code, 200)
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            services.record_intervention(
                self.nurse, patient, {"module": "appointments", "intervention": "Session"}
            )
            plan = CarePlan.objects.get(patient=patient)
            primary = plan.primary_clinician
            now = timezone.now()
            self.assertTrue(
                any(i["key"] == f"goal-outcome:{goal}" for i in d.goals_to_close(primary, now))
            )
            self.assertEqual(d.ready_for_discharge(primary, now), [])
        ended = self.client.post(
            reverse("care-plan-goal-end", args=[self.pid, goal]),
            {"outcome": "ACHIEVED", "reason": "Sessions finished well"},
            format="json",
            **self.auth,
        )
        self.assertEqual(ended.status_code, 200, ended.data)
        with platform_admin_context():
            self.assertEqual(d.goals_to_close(primary, now), [])
            self.assertEqual(len(d.ready_for_discharge(primary, now)), 1)
