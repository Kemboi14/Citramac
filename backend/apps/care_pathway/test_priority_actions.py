"""Meeting 2026-12-18: triage sign-off and the Priority Clinical Actions stop
(priority_actions.py), with the triage form changes made alongside."""

from django.urls import reverse

from apps.accounts.models import Role
from apps.client_registry.models import AllergyRecord, Patient
from apps.tenancy.context import platform_admin_context

from . import triage_v5 as v5
from .models import TriageEncounter
from .tests import V5_BASE, CarePathwayApiTestCase

# ORANGE for a suicide screen: suicide risk assessment and safety plan are recommended.
SUICIDAL = {"d_suicidal": "yes", "d_act_now": "no"}
# General observation: no enhanced observation is recommended.
SAFETY = {
    "safety_obs": "GENERAL_HOURLY",
    "safety_location": "QUIET_ROOM",
    "safety_observer": "L. Wambui",
    "safety_observer_role": "staff",
    # Picked from the staff list (meeting 2026-12-18): the person's user id.
    "safety_observer_staff": "6f1b8f0e-2d1c-4b7a-9f3e-1a2b3c4d5e6f",
}
SIGN_OFF = {"m_discussed": "yes", "m_consent": "yes"}


class PriorityActionTests(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)
        registered = self.register(allergy_status="NONE")
        self.pid = registered.data["patient_id"]
        self.te_id = registered.data["triage_encounter_id"]

    def answers(self, **extra):
        return {**V5_BASE, **SAFETY, **SIGN_OFF, **extra}

    def sign(self, answers, **extra):
        return self.client.post(
            reverse("care-triage-sign", args=[self.te_id]),
            {"answers": answers, "task_assignees": self.assign_all(), **extra},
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

    def test_pending_recommended_assessments_block_signing(self):
        response = self.sign(self.answers(**SUICIDAL))
        self.assertEqual(response.status_code, 400)
        self.assertIn("n_not_needed_reason", response.data["missing_keys"])
        self.assertIn("Suicide Risk Assessment", str(response.data["problems"]))
        self.assertIn("Safety Plan", str(response.data["problems"]))

    def test_the_evaluation_lists_what_is_pending(self):
        response = self.client.put(
            reverse("care-triage-draft", args=[self.te_id]),
            {"answers": self.answers(**SUICIDAL)},
            format="json",
            **self.auth,
        )
        codes = [p["code"] for p in response.data["evaluation"]["pending_recommendations"]]
        self.assertEqual(codes, ["suicide_risk_assessment", "safety_plan"])

    def test_assigned_assessments_let_triage_be_signed(self):
        self.assertEqual(
            self.register_tasks("suicide_risk_assessment", "safety_plan").status_code, 201
        )
        response = self.sign(self.answers(**SUICIDAL))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertNotIn("n_not_needed_reason", response.data["answers"])

    def test_a_reason_lets_the_clinician_sign_and_is_kept(self):
        reason = "Assessed by the psychiatrist in the same consultation."
        response = self.sign(self.answers(**SUICIDAL, n_not_needed_reason=reason))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["answers"]["n_not_needed_reason"], reason)

    def test_recommendations_must_be_discussed_and_agreed_before_signing(self):
        answers = self.answers()
        answers.pop("m_consent")
        response = self.sign(answers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.data["missing_keys"]), ["m_consent"])

    def test_the_belongings_check_is_required_when_admission_is_considered(self):
        response = self.sign(self.answers(n_actions=["admission_assessment"]))
        self.assertEqual(response.status_code, 400)
        self.assertIn("safety_belongings", response.data["missing_keys"])
        self.assertIn("safety_belongings_by", response.data["missing_keys"])
        checked = self.answers(
            n_actions=["admission_assessment"],
            safety_belongings="yes",
            safety_belongings_by=str(self.nurse.pk),
            safety_belongings_by_name="L. Wambui",
            safety_removed=["ligatures", "other"],
            safety_removed_other="Penknife",
        )
        response = self.sign(checked)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.data["missing_keys"]), ["safety_stored"])
        response = self.sign({**checked, "safety_stored": "Locker 4"})
        self.assertEqual(response.status_code, 201, response.data)

    def test_none_removed_needs_no_storage_place(self):
        response = self.sign(
            self.answers(
                safety_location="WARD_BED",
                safety_belongings="yes",
                safety_belongings_by=str(self.nurse.pk),
                safety_removed=["none"],
            )
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_a_family_observer_needs_their_relationship(self):
        answers = self.answers(**SUICIDAL, safety_observer_role="family")
        answers["n_not_needed_reason"] = "Assessed by the psychiatrist in the same consultation."
        response = self.sign(answers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.data["missing_keys"]), ["safety_observer_relation"])

    def test_a_third_party_allergy_is_left_for_intake_to_confirm(self):
        response = self.sign(
            self.answers(
                b_informant="family",
                b_third_party="Sister — Jane",
                a_allergy_status="known",
                a_allergy_detail="Penicillin",
            )
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            record = AllergyRecord.objects.get(patient=patient, substance="Penicillin")
        self.assertEqual(record.verification_status, "UNCONFIRMED")
        self.assertEqual(patient.allergy_info_source, "THIRD_PARTY_REPORT")
        self.assertIsNone(patient.allergy_confirmed_at)

    def test_the_open_actions_are_listed_for_the_client(self):
        self.register_tasks("suicide_risk_assessment", "safety_plan")
        self.assertEqual(self.sign(self.answers(**SUICIDAL)).status_code, 201)
        response = self.client.get(
            reverse("care-client-priority-actions", args=[self.pid]), **self.auth
        )
        self.assertEqual(response.status_code, 200)
        codes = [i["action_code"] for i in response.data["results"]]
        self.assertIn("suicide_risk_assessment", codes)
        self.assertIn("safety_plan", codes)
        self.assertTrue(all(i["link"].startswith("/clinical/") for i in response.data["results"]))
        banner = self.client.get(reverse("care-client-banner", args=[self.pid]), **self.auth)
        self.assertEqual(banner.data["priority_actions_open"], len(codes))
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
            te.tasks.update(status="COMPLETED")
        response = self.client.get(
            reverse("care-client-priority-actions", args=[self.pid]), **self.auth
        )
        self.assertEqual(response.data["results"], [])


class OrientationAndWordingTests(CarePathwayApiTestCase):
    def evaluate(self, **answers):
        return v5.evaluate(v5.clean_answers({**V5_BASE, **answers}))

    def test_partially_oriented_keeps_the_disoriented_priority(self):
        self.assertEqual(self.evaluate(f_orientation="partial")["priority"], "ORANGE")
        self.assertEqual(self.evaluate(f_orientation="oriented")["priority"], "GREEN")

    def test_risk_to_others_reasons_say_to_others(self):
        result = self.evaluate(e_thoughts="no", e_danger="yes")
        self.assertIn("Current behaviour suggests immediate danger to others", result["reasons"])

    def test_consent_to_vital_signs_is_no_longer_kept(self):
        self.assertNotIn("consent_obs", v5.clean_answers({**V5_BASE, "consent_obs": "consented"}))
