"""Meeting 2026-12-18: no duplicate sign-off tasks, every triage task on the
care plan, vitals not asked twice, and the consultation / assessment fees
(entry_fees.py)."""

from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.tenancy.context import platform_admin_context

from . import entry_fees
from .models import BillingService, CarePlan, CareTask, ChargeItem, TriageEncounter
from .test_priority_actions import SAFETY, SIGN_OFF
from .tests import V5_BASE, CarePathwayApiTestCase

MEDICAL = {
    "h_concern": "yes",
    "h_flags": ["severe_pain"],
    "h_next": "urgent_medical_review",
    "h_referred_in": "no",
}


class MeetingTestCase(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)

    def arrive(self):
        registered = self.register(allergy_status="NONE")
        self.pid = registered.data["patient_id"]
        self.te_id = registered.data["triage_encounter_id"]

    def answers(self, **extra):
        return {**V5_BASE, **SAFETY, **SIGN_OFF, **extra}

    def sign(self, answers):
        return self.client.post(
            reverse("care-triage-sign", args=[self.te_id]),
            {"answers": answers, "task_assignees": self.assign_all()},
            format="json",
            **self.auth,
        )

    def register_tasks(self, *actions):
        return self.client.post(
            reverse("care-triage-tasks", args=[self.te_id]),
            {
                "schema": "v5",
                "tasks": [{"action": a, "assignee": str(self.nurse.pk)} for a in actions],
            },
            format="json",
            **self.auth,
        )

    def draft(self, answers):
        return self.client.put(
            reverse("care-triage-draft", args=[self.te_id]),
            {"answers": answers},
            format="json",
            **self.auth,
        )


class SignOffTaskTests(MeetingTestCase):
    def setUp(self):
        super().setUp()
        self.arrive()

    def test_a_medical_review_registered_in_n_is_not_raised_again_by_h(self):
        # A medical review is led by a prescriber (triage_care_plan.lead_error).
        self.make_clinical(role_name="Doctor")
        self.assertEqual(self.register_tasks("urgent_medical_review").status_code, 201)
        foci = [
            t["focus"]
            for t in self.draft(self.answers(**MEDICAL)).data["evaluation"]["signing_tasks"]
        ]
        self.assertNotIn("URGENT_MEDICAL_REVIEW", foci)
        self.assertEqual(self.sign(self.answers(**MEDICAL)).status_code, 201)
        with platform_admin_context():
            reviews = CareTask.objects.filter(
                triage_encounter_id=self.te_id, action_code="urgent_medical_review"
            )
            self.assertEqual(reviews.count(), 1)

    def test_tasks_raised_by_signing_join_the_care_plan(self):
        signed = self.sign(self.answers(**MEDICAL))
        self.assertEqual(signed.status_code, 201, signed.data)
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
            task = CareTask.objects.get(triage_encounter=te, focus_type="URGENT_MEDICAL_REVIEW")
            plan = CarePlan.objects.get(episode=te.episode)
            self.assertEqual(task.care_plan_activity.action_key, "medical_review")
            self.assertEqual(task.care_plan_activity.care_plan_id, plan.pk)

    def test_the_latest_vitals_are_shown_in_observation_and_safety(self):
        vitals = {"v_hr": "88", "v_measured_at": "2026-12-21T09:30", "v_source": "here"}
        self.assertEqual(self.sign(self.answers(**vitals)).status_code, 201)
        state = self.client.get(reverse("care-observation", args=[self.pid]), **self.auth).data
        self.assertEqual(state["latest_vitals"]["values"]["heart_rate"], "88")


class EntryFeeTests(MeetingTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            for name, rate in ((entry_fees.CONSULTATION, 1000), (entry_fees.ASSESSMENT, 5000)):
                BillingService.objects.create(organization=self.org, name=name, rate=rate)
        self.arrive()

    def charges(self, name):
        with platform_admin_context():
            return list(
                ChargeItem.objects.filter(patient_id=self.pid, service__name=name).order_by(
                    "delivered_at"
                )
            )

    def test_registration_charges_the_consultation_once_a_day(self):
        [charge] = self.charges(entry_fees.CONSULTATION)
        self.assertEqual(charge.unit_price, Decimal("1000"))
        self.register(patient_id=self.pid, allergy_status="NONE")
        self.assertEqual(len(self.charges(entry_fees.CONSULTATION)), 1)

    def test_agreed_assessment_is_charged_as_a_top_up(self):
        self.register_tasks("detox_assessment")
        self.assertEqual(self.sign(self.answers()).status_code, 201)
        [charge] = self.charges(entry_fees.ASSESSMENT)
        self.assertEqual(charge.unit_price, Decimal("4000"))

    def test_no_further_assessment_no_assessment_fee(self):
        self.assertEqual(self.sign(self.answers()).status_code, 201)
        self.assertEqual(self.charges(entry_fees.ASSESSMENT), [])

    def test_same_day_admission_waives_the_assessment(self):
        self.register_tasks("detox_assessment")
        self.sign(self.answers())
        with platform_admin_context():
            from apps.client_registry.models import Patient

            patient = Patient.objects.get(pk=self.pid)
            self.assertEqual(
                entry_fees.waive_assessment_for_admission(patient, self.nurse, timezone.now()),
                1,
            )
        [charge] = self.charges(entry_fees.ASSESSMENT)
        self.assertIsNotNone(charge.voided_at)


class FacilitySettingsTests(MeetingTestCase):
    """Item 33: the facility's own waiting areas and new-client default."""

    def make_org_admin(self):
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Org Admin", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)

    def locations(self):
        data = self.client.get(
            reverse("care-valuesets"), {"ids": "triage-v4-location"}, **self.auth
        ).data
        return {c["code"]: c["display"] for c in data["triage-v4-location"]["concepts"]}

    def test_only_an_org_admin_changes_the_settings(self):
        url = reverse("care-facility-settings")
        self.assertEqual(self.client.get(url, **self.auth).status_code, 200)
        self.assertEqual(
            self.client.put(
                url, {"default_patient_category": "INPATIENT"}, format="json", **self.auth
            ).status_code,
            403,
        )

    def test_waiting_areas_follow_the_facility_layout(self):
        self.make_org_admin()
        url = reverse("care-facility-settings")
        response = self.client.put(
            url,
            {
                "waiting_areas": [
                    {"code": "QUIET_ROOM", "display": "Sunflower room", "active": True},
                    {"code": "MEDICAL_BAY", "display": "Medical bay", "active": False},
                    {"display": "Garden bench (supervised)", "active": True},
                ]
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        offered = self.locations()
        self.assertEqual(offered["QUIET_ROOM"], "Sunflower room")
        self.assertNotIn("MEDICAL_BAY", offered)
        self.assertIn("WARD_BED", offered)  # standard areas not listed stay in use
        self.assertEqual(offered["AREA_GARDEN_BENCH_SUPERVISED"], "Garden bench (supervised)")
        bad = self.client.put(
            url,
            {"waiting_areas": [{"code": "MADE_UP", "display": "X"}]},
            format="json",
            **self.auth,
        )
        self.assertEqual(bad.status_code, 400)

    def test_new_clients_start_in_the_default_category(self):
        self.make_org_admin()
        self.client.put(
            reverse("care-facility-settings"),
            {"default_patient_category": "POSTTREATMENT_SUPPORT"},
            format="json",
            **self.auth,
        )
        self.arrive()
        with platform_admin_context():
            from apps.client_registry.models import Patient

            self.assertEqual(
                Patient.objects.get(pk=self.pid).patient_category, "POSTTREATMENT_SUPPORT"
            )


class ClientStatusTests(MeetingTestCase):
    """Item 5: one client status — Admitted, Outpatient, Follow-up, Discharged."""

    def test_status_terms(self):
        from types import SimpleNamespace as NS

        from apps.client_registry.care_status import care_status

        now = timezone.now()
        open_episode = NS(status="active")
        self.assertEqual(care_status(NS(), None, open_episode), "Admitted")
        self.assertEqual(care_status(None, None, open_episode), "Outpatient")
        discharged = NS(status="DISCHARGED", admitted_at=now)
        self.assertEqual(care_status(None, discharged, open_episode), "Follow-up")
        self.assertEqual(care_status(None, discharged, NS(status="finished")), "Discharged")
        self.assertEqual(care_status(None, None, None), "Discharged")

    def test_a_registered_client_is_an_outpatient(self):
        self.arrive()
        rows = self.client.get(reverse("patient-registry"), **self.auth).data["results"]
        row = next(r for r in rows if r["id"] == self.pid)
        self.assertIn(row["status"], ("Awaiting triage", "Outpatient"))
