"""
Tasks raised with no assignee belong to a team (CareTask.owner): every such
owner must reach a role (task_teams.TEAM_ROLE_KEYS or a role's name), and the
team is told in the bell, only at the branches it may see (task_notify).
"""

import re
from pathlib import Path
from types import SimpleNamespace

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.access import roles_named, set_assignments
from apps.accounts.models import Role, User
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter
from apps.notifications.models import Notification
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Branch, Organization

from . import legal_status, psychiatric_review, psychiatric_review_request, task_notify
from .models import CareTask, EpisodeOfCare, TriageEncounter
from .task_teams import TEAM_ROLE_KEYS, team_roles, user_teams

APPS = Path(__file__).resolve().parent.parent
# `owner="…"` written on a task, and module constants such as OWNER = "…".
OWNER_LITERAL = re.compile(r'\bowner="([^"]+)"')
OWNER_CONSTANT = re.compile(r'^(?:OWNER\w*|\w*_OWNER)\s*=\s*"([^"]+)"', re.M)


def _source_owner_literals():
    found = {}
    for path in APPS.rglob("*.py"):
        if path.name.startswith("test") or "migrations" in path.parts:
            continue
        text = path.read_text()
        for pattern in (OWNER_LITERAL, OWNER_CONSTANT):
            for value in pattern.findall(text):
                found.setdefault(value, path.relative_to(APPS))
    return found


class _TeamFixture(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(name="Amani", slug="amani-team-tasks")
            self.main = Branch.objects.create(
                organization=self.org, name="Main", facility_level="L4"
            )
            self.thika = Branch.objects.create(
                organization=self.org, name="Thika", facility_level="L4"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Peter",
                last_name="Doe",
                gender="MALE",
                registration_branch=self.main,
            )
            self.episode = EpisodeOfCare.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.main,
                status="active",
                period_start=timezone.now(),
            )

    def own(self, key):
        return Role.objects.get(organization=self.org, system_key=key)

    def staff(self, name, key, branch):
        with platform_admin_context():
            user = User.objects.create_user(
                email=f"{name}@amani-team.test", organization=self.org, is_active=True
            )
            set_assignments(user, [(self.own(key), branch)])
        return user

    def told(self):
        with platform_admin_context():
            return {
                n.recipient.email.split("@")[0]: n
                for n in Notification.objects.filter(category=Notification.CATEGORY_CARE_TASK)
            }


class UnassignedOwnersResolveTests(_TeamFixture):
    OWNERS = (
        legal_status.OWNER_RESPONSIBLE_CLINICIAN,
        legal_status.OWNER_CARE_TEAM,
        psychiatric_review.OWNER,
        psychiatric_review_request.OWNER,
    )

    def test_every_owner_of_an_unassigned_task_reaches_a_role(self):
        for owner in self.OWNERS:
            with self.subTest(owner=owner):
                self.assertTrue(
                    owner.lower() in TEAM_ROLE_KEYS or roles_named(self.org.id, [owner]),
                    owner,
                )
                with platform_admin_context():
                    self.assertTrue(team_roles(self.org.id, owner), owner)

    def test_every_owner_literal_in_the_code_reaches_a_role(self):
        # A fixed owner text on a task is a team: it must map to roles, or no
        # one's team list shows the task. Facilitator labels etc. are names of
        # people and come with an assignee.
        literals = _source_owner_literals()
        self.assertIn("Psychiatry", literals)
        for owner, where in literals.items():
            with self.subTest(owner=owner, where=str(where)):
                with platform_admin_context():
                    self.assertTrue(team_roles(self.org.id, owner), f"{owner} in {where}")

    def test_the_legal_owners_reach_the_roles_who_do_the_work(self):
        psychiatrist = self.staff("psy", "psychiatrist", None)
        doctor = self.staff("doc", "doctor", None)
        officer = self.staff("co", "clinical_officer", None)
        nurse = self.staff("nurse", "nurse", None)
        rc = legal_status.OWNER_RESPONSIBLE_CLINICIAN.lower()
        care = legal_status.OWNER_CARE_TEAM.lower()
        self.assertIn(rc, user_teams(psychiatrist))
        self.assertIn(care, user_teams(psychiatrist))
        self.assertIn(care, user_teams(doctor))
        self.assertIn(care, user_teams(officer))
        self.assertNotIn(rc, user_teams(doctor))
        self.assertNotIn(care, user_teams(nurse))


class TeamTaskNotificationTests(_TeamFixture):
    def setUp(self):
        super().setUp()
        self.by = self.staff("by", "psychiatrist", self.main)
        self.here = self.staff("here", "psychiatrist", self.main)
        self.there = self.staff("there", "psychiatrist", self.thika)
        self.everywhere = self.staff("everywhere", "psychiatrist", None)
        self.nurse = self.staff("nurse", "nurse", self.main)
        self.doctor = self.staff("doctor", "doctor", self.main)

    def test_an_unassigned_legal_task_tells_the_team_at_its_branch_only(self):
        ls = SimpleNamespace(
            organization_id=self.org.id, patient=self.patient, episode=self.episode, pk="ls-1"
        )
        with platform_admin_context():
            task = legal_status._task(ls, legal_status.TASK_RIGHTS, "Inform of rights", self.by)
        self.assertEqual(task.owner, legal_status.OWNER_RESPONSIBLE_CLINICIAN)
        told = self.told()
        self.assertEqual(set(told), {"here", "everywhere"})
        notice = told["here"]
        self.assertEqual(notice.subject_label, "Peter Doe")
        self.assertEqual(notice.module, legal_status.TASK_MODULE)
        # Nothing of the task's action in the preview (guide.md 2026-12-01).
        self.assertNotIn("rights", f"{notice.title} {notice.body}".lower())

    def test_the_care_team_task_tells_prescribers_not_nurses(self):
        ls = SimpleNamespace(
            organization_id=self.org.id, patient=self.patient, episode=self.episode, pk="ls-2"
        )
        with platform_admin_context():
            legal_status._task(
                ls,
                legal_status.TASK_NOTICE_DISCHARGE,
                "Discharge planning",
                self.by,
                owner=legal_status.OWNER_CARE_TEAM,
            )
        self.assertEqual(set(self.told()), {"here", "everywhere", "doctor"})

    def test_an_assigned_legal_task_tells_no_team(self):
        ls = SimpleNamespace(
            organization_id=self.org.id, patient=self.patient, episode=self.episode, pk="ls-3"
        )
        with platform_admin_context():
            legal_status._task(ls, legal_status.TASK_RIGHTS, "Inform", self.by, assignee=self.here)
        self.assertEqual(self.told(), {})

    def test_a_sweep_with_no_user_still_tells_the_team(self):
        with platform_admin_context():
            task = CareTask.objects.create(
                organization=self.org,
                patient=self.patient,
                episode=self.episode,
                action_code="x",
                action_label="Something clinical",
                owner=legal_status.OWNER_RESPONSIBLE_CLINICIAN,
            )
            self.assertEqual(task_notify.team_task_raised(task, None, module="Legal status"), 3)

    def test_an_unassigned_withdrawal_review_tells_psychiatry_at_the_triage_branch(self):
        with platform_admin_context():
            encounter = Encounter.objects.create(
                organization=self.org, patient=self.patient, branch=self.main, episode=self.episode
            )
            te = TriageEncounter.objects.create(
                organization=self.org,
                patient=self.patient,
                episode=self.episode,
                encounter=encounter,
                client_request_id=str(encounter.id),
                due_at=timezone.now(),
            )
            task = psychiatric_review.request(te, self.by, ["CIWA high"], "RED", "intake")
        self.assertEqual(task.owner, psychiatric_review.OWNER)
        told = self.told()
        self.assertEqual(set(told), {"here", "everywhere"})
        self.assertEqual(told["here"].module, "Intake")
        self.assertNotIn("ciwa", told["here"].body.lower())
        self.assertNotIn("withdrawal", told["here"].body.lower())

    def test_a_task_reaching_no_branch_follows_its_client(self):
        with platform_admin_context():
            task = CareTask.objects.create(
                organization=self.org,
                patient=self.patient,
                action_code="x",
                action_label="x",
                owner=psychiatric_review.OWNER,
            )
            # The client is registered at Main and has an episode there only.
            people = {u.email.split("@")[0] for u in task_notify.recipients(task, team=task.owner)}
        self.assertEqual(people, {"by", "here", "everywhere"})
