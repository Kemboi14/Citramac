"""docs/15-CLINICAL-WORKSPACE-V3.md — care pathway behaviour."""

import uuid
from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import AllergyRecord, Attachment, EmergencyContact, Patient
from apps.dha_interop.fhir_validation.validator import validate_bundle
from apps.ipd_ward.models import Bed, Ward
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization
from apps.triage.models import VitalSigns

from . import triage_rules
from .models import (
    BillingService,
    CareTask,
    ChargeItem,
    ClinicalAlert,
    EpisodeStatusHistory,
    LocalValueSet,
    TriageAssessment,
    TriageEncounter,
)

CORE_NO = {
    "d_suicidal": "no",
    "e_thoughts": "no",
    "f_change": "no",
    "h_concern": "no",
    "i_safe": "yes",
    "j_concern": "no",
}
# A complete, negative v5 screen. New triages are signed on v5 only (2026-11-13);
# v5 keeps the v3 answer keys, so the helpers below lay any answers over this.
V5_BASE = {
    "schema": "v5",
    "b_informant": "client",
    "b_present": "yes",
    "c_concern": "Low mood, drinking more",
    "d_suicidal": "no",
    "d_attempt": "no",
    "d_means": "no",
    "d_safety": "yes",
    "e_thoughts": "no",
    "f_change": "no",
    "g_use": "no",
    "h_concern": "no",
    "i_safe": "yes",
    "j_concern": "no",
}


# Every task a triage signature can raise (triage_sign_v4.signing_tasks); each
# needs a named assignee.
SIGNING_TASK_FOCI = (
    "TRIAGE_CALLBACK",
    "PEP_EC_DECISION",
    "URGENT_MEDICAL_REVIEW",
    "URGENT_PSYCHIATRIC_REVIEW",
    "TRIAGE_PSYCHIATRIC_REVIEW",
    "EXTERNAL_REFERRAL",
    "DUTY_TO_PROTECT",
    "PSYCHIATRIC_REVIEW_WITHDRAWAL",
)


class TriageRulesTests(SimpleTestCase):
    def test_unanswered_core_screens_are_never_negative(self):
        result = triage_rules.evaluate({})
        self.assertFalse(result["ready"])
        self.assertEqual(result["recommendation"], "Review required")
        self.assertEqual(result["summary_priority"], "pending")
        self.assertEqual(len(result["unanswered"]), 6)

    def test_completed_negative_screen_is_green(self):
        result = triage_rules.evaluate(CORE_NO)
        self.assertTrue(result["ready"])
        self.assertEqual(result["recommendation"], "GREEN")

    def test_suicidal_with_intent_is_red_and_preliminary_until_complete(self):
        result = triage_rules.evaluate({"d_suicidal": "yes", "d_act_now": "yes"})
        self.assertEqual(result["recommendation"], "RED — preliminary")
        self.assertEqual(result["alerts"][0]["code"], "SUICIDE_RISK")
        complete = triage_rules.evaluate({**CORE_NO, "d_suicidal": "yes", "d_act_now": "yes"})
        self.assertEqual(complete["recommendation"], "RED")

    def test_uncertain_answer_requires_clinical_review(self):
        result = triage_rules.evaluate({**CORE_NO, "e_thoughts": "unable"})
        self.assertFalse(result["ready"])
        self.assertIn("Clinical review required", [row[0] for row in result["findings"]])

    def test_abnormal_vitals_raise_red(self):
        result = triage_rules.evaluate({**CORE_NO, "h_bp": "170/90"})
        self.assertEqual(result["priority"], "RED")
        self.assertIn("ABNORMAL_VITALS", [a["code"] for a in result["alerts"]])

    def test_functional_concern_is_yellow(self):
        self.assertEqual(
            triage_rules.evaluate({**CORE_NO, "j_concern": "yes"})["recommendation"], "YELLOW"
        )

    def test_telephone_emergency_only_counts_when_not_present(self):
        present = triage_rules.evaluate({**CORE_NO, "k_emergency": "yes"})
        self.assertEqual(present["priority"], "GREEN")
        absent = triage_rules.evaluate({**CORE_NO, "b_present": "no", "k_emergency": "yes"})
        self.assertEqual(absent["priority"], "RED")


class CarePathwayApiTestCase(APITestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug=f"org-{uuid.uuid4().hex[:6]}", facility_type="MENTAL_HEALTH_MHP"
            )
            self.nurse = User.objects.create_user(
                email=f"nurse-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Jane",
                last_name="Njoroge",
            )
            # Registration needs records.registration (2026-12-03): the base user
            # starts as Front Desk, with no clinical permission.
            self.nurse.roles.add(Role.objects.get(organization=None, name="Front Desk"))
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.nurse)[0]}"}

    def make_clinical(self, user=None, role_name="Nurse"):
        """Clinical writes need clinical.care.record (a clinical role); the
        base user starts with no role, like front desk."""
        user = user or self.nurse
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name=role_name, defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            user.roles.add(role)

    def make_therapist(self, user=None):
        """Psychotherapy writes need clinical.psychotherapy.deliver as well."""
        self.make_clinical(user, role_name="Clinical Psychologist/Therapist")

    def register(self, **data):
        payload = {
            "client_request_id": str(uuid.uuid4()),
            "identity_status": "IDENTIFIED",
            "full_name": "Amina Wanjiku Kamau",
            "sex": "FEMALE",
            "date_of_birth": "1992-03-14",
            # A different number each time, so a phone match never makes two
            # test clients look like the same person.
            "phone": f"+2547{uuid.uuid4().int % 10**8:08d}",
            "next_of_kin_name": "Grace Kamau",
            "next_of_kin_phone": "+254700300400",
            "reason": "Low mood, drinking more",
            **data,
        }
        return self.client.post(reverse("care-registrations"), payload, format="json", **self.auth)

    def assign_all(self, user=None):
        """`task_assignees` naming one person for every task a signature can raise."""
        return {focus: str((user or self.nurse).pk) for focus in SIGNING_TASK_FOCI}

    def sign(self, te_id, answers, priority="GREEN", **extra):
        extra.setdefault("task_assignees", self.assign_all())
        if "schema" not in answers:
            answers = v5_answers(answers)
            if priority and extra.get("decision", "CONFIRM") == "CONFIRM":
                # A test asking for a priority v5 does not recommend records it
                # as the clinician's override, with a reason (as on the form).
                from . import triage_v5

                recommended = triage_v5.evaluate(triage_v5.clean_answers(answers))["priority"]
                if priority != recommended:
                    extra = {
                        **extra,
                        "decision": "OVERRIDE",
                        "override_reason": "Clinical judgement differs from the recommendation.",
                    }
        return self.client.post(
            reverse("care-triage-sign", args=[te_id]),
            {
                "answers": answers,
                **({"final_priority": priority} if priority else {}),
                "decision": extra.pop("decision", "CONFIRM"),
                **extra,
            },
            format="json",
            **self.auth,
        )


# The waiting-area safety a RED / ORANGE in-person triage records (v5).
V5_SAFETY = {
    "safety_obs": "ARMS_LENGTH",
    "safety_location": "QUIET_ROOM",
    "safety_observer": "L. Wambui",
    "safety_observer_role": "staff",
    # Picked from the staff list (meeting 2026-12-18): the person's user id.
    "safety_observer_staff": "6f1b8f0e-2d1c-4b7a-9f3e-1a2b3c4d5e6f",
    # Meeting 2026-12-18: confirmed with the client before signing.
    "m_discussed": "yes",
    "m_consent": "yes",
    # The recommended priority assessments are tested on their own
    # (test_priority_actions); elsewhere the clinician says why they're not needed.
    "n_not_needed_reason": "Covered by the clinician on duty in this test.",
}


def v5_answers(answers):
    """Lay answers written on the shared v3 keys over a complete v5 screen, with
    the follow-ups v5 asks for when a screen is positive."""
    out = {**V5_BASE, **V5_SAFETY, **answers}
    if out.get("d_suicidal") == "yes":
        out.setdefault("d_act_now", "no")
    return out


class RegistrationTests(CarePathwayApiTestCase):
    def test_local_registration_requires_town_and_county_and_emits_structured_address(self):
        residential = {
            "purpose": "RESIDENTIAL",
            "format": "LOCAL",
            "city": "",
            "county": "Kisumu",
        }
        missing = self.register(addresses=[residential])
        self.assertEqual(missing.status_code, 400)
        self.assertIn("addresses[0].city", missing.data)
        missing_county = self.register(addresses=[{**residential, "city": "Kisumu", "county": ""}])
        self.assertEqual(missing_county.status_code, 400)
        self.assertIn("addresses[0].county", missing_county.data)

        response = self.register(
            addresses=[
                {
                    "purpose": "RESIDENTIAL",
                    "format": "LOCAL",
                    "street_name": "Oginga Odinga Street",
                    "city": "Kisumu",
                    "county": "Kisumu",
                }
            ],
        )
        self.assertEqual(response.status_code, 201)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            from apps.dha_interop.fhir_patient import build_patient_resource

            resource, _ = build_patient_resource(patient)
        residential = next(address for address in resource.address if address.type == "physical")
        self.assertEqual(residential.line, ["Oginga Odinga Street"])
        self.assertEqual(residential.city, "Kisumu")
        self.assertEqual(residential.district, "Kisumu")
        self.assertEqual(residential.country, "KE")
        self.assertEqual(residential.use, "home")
        self.assertEqual(patient.address_country, "Kenya")

    def test_local_postal_registration_preserves_leading_zero_and_maps_postal_type(self):
        response = self.register(
            addresses=[
                {
                    "purpose": "RESIDENTIAL",
                    "format": "LOCAL",
                    "city": "Nairobi",
                    "county": "Nairobi",
                },
                {
                    "purpose": "POSTAL",
                    "format": "LOCAL",
                    "po_box_number": "P.O. Box 123",
                    "postal_code": "00100",
                    "city": "Nairobi",
                    "county": "Nairobi",
                },
            ],
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            from apps.dha_interop.fhir_patient import build_patient_resource

            resource, _ = build_patient_resource(patient)
        postal = next(address for address in resource.address if address.type == "postal")
        self.assertEqual(postal.line, ["P.O. Box 123"])
        self.assertEqual(postal.postalCode, "00100")
        self.assertEqual(postal.country, "KE")

    def test_international_registration_saves_and_maps_address_fields(self):
        response = self.register(
            addresses=[
                {
                    "purpose": "RESIDENTIAL",
                    "format": "INTERNATIONAL",
                    "street_name": "Example Street",
                    "street_number": "42",
                    "unit": "Flat 5",
                    "city": "London",
                    "region": "Greater London",
                    "postal_code": "SW1A 1AA",
                    "country_code": "GB",
                    "country_name": "United Kingdom",
                }
            ],
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            from apps.dha_interop.fhir_patient import build_patient_resource

            resource, _ = build_patient_resource(patient)
        address = resource.address[0]
        self.assertEqual(address.line, ["42", "Example Street", "Flat 5"])
        self.assertEqual(address.city, "London")
        self.assertEqual(address.state, "Greater London")
        self.assertEqual(address.postalCode, "SW1A 1AA")
        self.assertEqual(address.country, "GB")
        self.assertEqual(address.type, "physical")
        self.assertEqual(address.use, "home")

    def test_legacy_flat_registration_payload_is_accepted_without_address_backfill(self):
        response = self.register(
            address="Old free-text location",
            address_city="Nairobi",
            county="Legacy County",
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            self.assertEqual(patient.address, "Old free-text location")
            self.assertEqual(patient.county, "Legacy County")
            self.assertFalse(patient.addresses.exists())

    def test_identity_resolution_uses_the_same_address_validation_and_storage(self):
        created = self.register(
            identity_status="UNKNOWN",
            full_name="",
            date_of_birth="",
        )
        response = self.client.post(
            reverse("care-resolve-identity", args=[created.data["patient_id"]]),
            {
                "first_name": "Amina",
                "last_name": "Kamau",
                "date_of_birth": "1992-03-14",
                "sex": "FEMALE",
                "phone": "+254700300401",
                "addresses": [
                    {
                        "purpose": "RESIDENTIAL",
                        "format": "LOCAL",
                        "city": "Nairobi",
                        "county": "Nairobi",
                    }
                ],
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["addresses"][0]["city"], "Nairobi")

    def test_address_rules_are_available_from_registration_api(self):
        response = self.client.get(reverse("care-address-config"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["counties"]), 47)
        self.assertEqual(
            response.data["country_rules"]["US"],
            {"region_required": True, "postal_code_required": True},
        )

    def test_registration_opens_episode_and_triage_encounter_due_in_ten_minutes(self):
        response = self.register(
            allergy_status="ACTIVE_ALLERGIES", allergy_details="Penicillin; latex"
        )
        self.assertEqual(response.status_code, 201)
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=response.data["triage_encounter_id"])
            self.assertEqual(te.status, "AWAITING")
            self.assertEqual(te.episode.status, "waitlist")
            self.assertEqual(te.due_at - te.arrival_at, timedelta(minutes=10))
            self.assertEqual(te.encounter.episode_id, te.episode_id)
            self.assertEqual(te.patient.first_name, "Amina")
            self.assertEqual(te.patient.last_name, "Kamau")
            allergies = AllergyRecord.objects.filter(patient=te.patient)
            self.assertEqual(
                sorted(allergies.values_list("substance", flat=True)), ["Penicillin", "latex"]
            )
            self.assertTrue(all(a.verification_status == "UNCONFIRMED" for a in allergies))
            self.assertEqual(EpisodeStatusHistory.objects.filter(episode=te.episode).count(), 1)

    def test_registration_is_idempotent_on_request_id(self):
        request_id = str(uuid.uuid4())
        first = self.register(client_request_id=request_id)
        second = self.register(client_request_id=request_id)
        self.assertEqual(first.data["triage_encounter_id"], second.data["triage_encounter_id"])

    def test_identified_needs_a_name_and_unidentified_a_description(self):
        self.assertEqual(self.register(full_name="").status_code, 400)
        self.assertEqual(
            self.register(identity_status="UNIDENTIFIED", full_name="").status_code, 400
        )
        ok = self.register(
            identity_status="UNIDENTIFIED", full_name="", description="Adult in blue jacket"
        )
        self.assertEqual(ok.status_code, 201)

    def test_unknown_identity_gets_a_generated_name(self):
        response = self.register(identity_status="UNKNOWN", full_name="", date_of_birth="")
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["patient_id"])
            self.assertFalse(patient.addresses.exists())
        banner = self.client.get(
            reverse("care-client-banner", args=[response.data["patient_id"]]), **self.auth
        )
        self.assertTrue(banner.data["name"].startswith("UNKNOWN CLIENT — CIT-ER-"))
        self.assertEqual(banner.data["allergy"]["state"], "unknown")

    def test_returning_client_gets_a_new_encounter_in_the_same_episode(self):
        first = self.register()
        second = self.register(patient_id=first.data["patient_id"])
        with platform_admin_context():
            a = TriageEncounter.objects.get(pk=first.data["triage_encounter_id"])
            b = TriageEncounter.objects.get(pk=second.data["triage_encounter_id"])
        self.assertNotEqual(a.id, b.id)
        self.assertEqual(a.episode_id, b.episode_id)
        self.assertEqual(b.visit_number, 2)

    def test_only_clinical_staff_are_sent_to_open_the_new_encounter(self):
        front_desk = self.register()
        self.assertFalse(front_desk.data["open_triage"])
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)
        self.assertTrue(self.register(full_name="Brian Otieno").data["open_triage"])
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=front_desk.data["triage_encounter_id"])
        self.assertEqual(te.status, TriageEncounter.STATUS_AWAITING)
        self.assertIsNone(te.triage_started_at)

    def test_changed_next_of_kin_phone_is_kept_as_a_new_contact(self):
        nok = {"next_of_kin_name": "Joan Kamau", "next_of_kin_relationship": "Sibling"}
        first = self.register(next_of_kin_phone="0722000000", **nok)
        pid = first.data["patient_id"]
        self.register(patient_id=pid, next_of_kin_phone="0722000000", **nok)
        self.register(patient_id=pid, next_of_kin_phone="0799000111", **nok)
        with platform_admin_context():
            current_phone = Patient.objects.get(pk=pid).next_of_kin.phone
            phones = list(
                EmergencyContact.objects.filter(patient_id=pid)
                .order_by("created_at")
                .values_list("phone", flat=True)
            )
        self.assertEqual(current_phone, "0799000111")
        self.assertEqual(phones, ["0722000000", "0799000111"])

    def test_search_returns_registration_details_only(self):
        self.register(phone="+254712345678")
        response = self.client.get(
            reverse("care-registration-search"), {"q": "712345"}, **self.auth
        )
        row = response.data["results"][0]
        self.assertEqual(row["name"], "Amina Wanjiku Kamau")
        self.assertNotIn("diagnosis", row)

    def test_every_triage_task_is_assigned_to_a_named_person_from_the_staff_list(self):
        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            self.nurse.roles.add(role)
        te_id = self.register().data["triage_encounter_id"]
        owners = self.client.get(reverse("care-task-owners"), {"triage": te_id}, **self.auth).data
        self.assertNotIn("teams", owners)
        me = next(p for p in owners["people"] if p["id"] == str(self.nurse.pk))
        url = reverse("care-triage-tasks", args=[te_id])
        # A team, free text, or no one is refused — every task has a named person.
        for body in (
            {"actions": ["comprehensive_intake"], "owner": "Nurse"},
            {"tasks": [{"action": "comprehensive_intake"}]},
            {"tasks": [{"action": "comprehensive_intake", "assignee": "Nurse"}]},
            {"tasks": [{"action": "comprehensive_intake", "assignee": str(uuid.uuid4())}]},
            {"tasks": []},
        ):
            refused = self.client.post(url, body, format="json", **self.auth)
            self.assertEqual(refused.status_code, 400, body)
        with platform_admin_context():
            self.assertFalse(CareTask.objects.filter(triage_encounter_id=te_id).exists())
        tasks = self.client.post(
            url,
            {
                "tasks": [{"action": "comprehensive_intake", "assignee": str(self.nurse.pk)}],
                "status": "PENDING",
            },
            format="json",
            **self.auth,
        ).data
        self.assertEqual(tasks[0]["owner"], me["name"])
        self.assertEqual(tasks[0]["assignee"], str(self.nurse.pk))
        with platform_admin_context():
            self.assertEqual(CareTask.objects.get(pk=tasks[0]["id"]).assignee_id, self.nurse.pk)
        # The live queue shows who the open triage tasks went to (not "Unassigned").
        lanes = self.client.get(reverse("care-live-queue"), **self.auth).data["lanes"]
        row = next(r for lane in lanes.values() for r in lane if r["id"] == te_id)
        self.assertEqual(row["owner"]["name"], me["name"])

    def test_assigned_triage_tasks_notify_each_person_never_as_done(self):
        from apps.notifications.models import Notification

        with platform_admin_context():
            role, _ = Role.objects.get_or_create(
                organization=None, name="Nurse", defaults={"scope": Role.SCOPE_ORG_TEMPLATE}
            )
            colleague = User.objects.create_user(
                email=f"colleague-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",  # pragma: allowlist secret
                organization=self.org,
                is_active=True,
                first_name="Evan",
                last_name="Kabagi",
            )
            for user in (self.nurse, colleague):
                user.roles.add(role)
        te_id = self.register().data["triage_encounter_id"]
        url = reverse("care-triage-tasks", args=[te_id])
        done = self.client.post(
            url,
            {
                "tasks": [{"action": "safety_plan", "assignee": str(colleague.pk)}],
                "status": "COMPLETED",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(done.status_code, 400)

        def told(user):
            with platform_admin_context():
                return list(
                    Notification.objects.filter(recipient=user, category="CARE_TASK")
                    .order_by("created_at")
                    .values_list("title", "body", "link", "subject_label", "module")
                )

        self.client.post(
            url,
            {
                "tasks": [
                    {"action": "safety_plan", "assignee": str(colleague.pk)},
                    {"action": "comprehensive_intake", "assignee": str(colleague.pk)},
                    # Not a prescriber-led action: a nurse may lead it.
                    {"action": "withdrawal_monitoring", "assignee": str(self.nurse.pk)},
                ]
            },
            format="json",
            **self.auth,
        )
        self.client.post(
            url,
            {"tasks": [{"action": "safety_plan", "assignee": str(colleague.pk)}]},
            format="json",
            **self.auth,
        )
        titles = [row[0] for row in told(colleague)]
        self.assertEqual(titles, ["2 triage tasks assigned", "Triage task assigned"])
        # The preview names the client and the module, never the actions: they
        # can reveal substance-use or risk care (owner's decision 2026-12-01).
        _, body, _, subject, module = told(colleague)[1]
        self.assertNotIn("Safety Plan", body)
        self.assertIn("by Jane Njoroge", body)
        self.assertTrue(subject)
        self.assertEqual(module, "Triage")
        # A Safety Plan task opens the work itself, not the triage (triage_care_plan.py).
        self.assertTrue(
            told(colleague)[1][2].endswith("/interventions?module=observation_safety"),
            told(colleague)[1][2],
        )
        # Whoever registers the tasks is not told about their own action.
        self.assertEqual(told(self.nurse), [])
        # Marking a task done records when and by whom; reopening clears it.
        with platform_admin_context():
            task = CareTask.objects.filter(triage_encounter_id=te_id).first()
        done = self.client.patch(
            reverse("care-task", args=[task.pk]),
            {"status": "COMPLETED"},
            format="json",
            **self.auth,
        )
        self.assertIsNotNone(done.data["completed_at"])
        with platform_admin_context():
            self.assertEqual(CareTask.objects.get(pk=task.pk).completed_by_id, self.nurse.pk)
        reopened = self.client.patch(
            reverse("care-task", args=[task.pk]), {"status": "PENDING"}, format="json", **self.auth
        )
        self.assertIsNone(reopened.data["completed_at"])

    def test_search_finds_a_client_by_full_name_or_phone_in_any_format(self):
        self.register(phone="+254712345678")
        self.register(full_name="Brian Otieno", phone="0733 111 222", sex="MALE")

        def names(q):
            response = self.client.get(reverse("care-registration-search"), {"q": q}, **self.auth)
            self.assertEqual(response.status_code, 200)
            return [row["name"] for row in response.data["results"]]

        for q in (
            "Amina Kamau",
            "kamau amina",
            "  Amina   Wanjiku  ",
            "0712345678",
            "0712 345 678",
            "+254 712 345 678",
            "254712345678",
            "Kamau 0712345678",
        ):
            with self.subTest(q=q):
                self.assertEqual(names(q), ["Amina Wanjiku Kamau"])
        self.assertEqual(names("+254733111222"), ["Brian Otieno"])
        self.assertEqual(names("Amina Otieno"), [])  # every word must match
        self.assertEqual(names("0799000000"), [])


class RequiredRegistrationDetailsTests(CarePathwayApiTestCase):
    """Sex, date of birth or age, phone and next of kin + phone (2026-11-16)."""

    REQUIRED = {"sex", "date_of_birth", "phone", "next_of_kin_name", "next_of_kin_phone"}

    def test_identified_client_needs_every_core_detail(self):
        response = self.register(
            sex="", date_of_birth="", phone="", next_of_kin_name="", next_of_kin_phone=""
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.REQUIRED <= set(response.data), response.data)

    def test_estimated_age_stands_in_for_date_of_birth(self):
        response = self.register(date_of_birth="", estimated_age=40)
        self.assertEqual(response.status_code, 201, response.data)

    def test_temporary_records_do_not_need_them(self):
        response = self.register(
            identity_status="UNKNOWN",
            full_name="",
            sex="",
            date_of_birth="",
            phone="",
            next_of_kin_name="",
            next_of_kin_phone="",
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_returning_client_details_on_file_count(self):
        pid = self.register().data["patient_id"]
        again = self.register(
            patient_id=pid,
            sex="",
            date_of_birth="",
            phone="",
            next_of_kin_name="",
            next_of_kin_phone="",
        )
        self.assertEqual(again.status_code, 201, again.data)

    def test_edit_cannot_clear_a_required_detail(self):
        pid = self.register().data["patient_id"]
        response = self.client.patch(
            reverse("care-registration-details", args=[pid]),
            {"first_name": "Amina", "last_name": "Kamau", "phone": ""},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("phone", response.data)


class RegistrationEditTests(CarePathwayApiTestCase):
    def edit(self, patient_id, **data):
        return self.client.patch(
            reverse("care-registration-details", args=[patient_id]),
            data,
            format="json",
            **self.auth,
        )

    def test_edit_updates_details_without_a_new_encounter(self):
        first = self.register(phone="0700000001", occupation="Teacher")
        pid = first.data["patient_id"]
        response = self.edit(
            pid,
            first_name="Amina",
            last_name="Otieno",
            phone="0711111111",
            occupation="",
            next_of_kin_name="Sara Otieno",
            next_of_kin_phone="0722222222",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["last_name"], "Otieno")
        self.assertEqual(response.data["phone"], "0711111111")
        self.assertEqual(response.data["occupation"], "")
        self.assertEqual(response.data["next_of_kin"], "Sara Otieno")
        with platform_admin_context():
            self.assertEqual(TriageEncounter.objects.filter(patient_id=pid).count(), 1)
        loaded = self.client.get(reverse("care-registration-details", args=[pid]), **self.auth)
        self.assertTrue(loaded.data["citramac_number"])
        self.assertEqual(loaded.data["first_name"], "Amina")

    def test_edit_keeps_unsent_fields_and_requires_names(self):
        pid = self.register(occupation="Teacher").data["patient_id"]
        self.assertEqual(self.edit(pid, first_name="", last_name="").status_code, 400)
        response = self.edit(pid, first_name="Amina", last_name="Kamau", phone="0733")
        self.assertEqual(response.data["occupation"], "Teacher")

    def test_editing_legacy_record_without_address_payload_does_not_validate_or_overwrite_it(self):
        patient_id = self.register().data["patient_id"]
        with platform_admin_context():
            patient = Patient.objects.get(pk=patient_id)
            patient.address = "Legacy unverified address"
            patient.county = "Legacy county value"
            patient.save(update_fields=["address", "county"])
        response = self.edit(patient_id, first_name="Amina", last_name="Kamau")
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            patient.refresh_from_db()
            self.assertEqual(patient.address, "Legacy unverified address")
            self.assertEqual(patient.county, "Legacy county value")
            self.assertFalse(patient.addresses.exists())

    def test_edit_replaces_current_structured_address_and_keeps_history(self):
        first = self.register(
            addresses=[
                {
                    "purpose": "RESIDENTIAL",
                    "format": "LOCAL",
                    "city": "Nairobi",
                    "county": "Nairobi",
                }
            ]
        )
        patient_id = first.data["patient_id"]
        second = self.edit(
            patient_id,
            first_name="Amina",
            last_name="Kamau",
            addresses=[
                {
                    "purpose": "RESIDENTIAL",
                    "format": "LOCAL",
                    "street_name": "Moi Avenue",
                    "city": "Mombasa",
                    "county": "Mombasa",
                }
            ],
        )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(len(second.data["addresses"]), 1)
        self.assertEqual(second.data["addresses"][0]["city"], "Mombasa")
        with platform_admin_context():
            patient = Patient.objects.get(pk=patient_id)
            # The composed one-line text (meeting 2026-12-18), kept by the address service.
            self.assertEqual(patient.address, "Moi Avenue, Mombasa, Mombasa County")
            self.assertEqual(patient.address_city, "Mombasa")
            self.assertEqual(patient.addresses.count(), 2)
            self.assertEqual(patient.addresses.filter(is_current=True).count(), 1)

    def test_poa_verification_requires_client_attachment_and_is_audited(self):
        not_poa = self.register().data["patient_id"]
        refused = self.client.post(
            reverse("care-patient-power-of-attorney", args=[not_poa]),
            {"verified": True, "attachment_id": str(uuid.uuid4())},
            format="json",
            **self.auth,
        )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("next_of_kin", refused.data)
        patient_id = self.register(
            full_name="Wanjiru Njeri Otieno",
            date_of_birth="1985-07-02",
            next_of_kin_is_power_of_attorney=True,
        ).data["patient_id"]
        bad_id = self.client.post(
            reverse("care-patient-power-of-attorney", args=[patient_id]),
            {"verified": True, "attachment_id": "not-a-uuid"},
            format="json",
            **self.auth,
        )
        self.assertEqual(bad_id.status_code, 400)
        missing = self.client.post(
            reverse("care-patient-power-of-attorney", args=[patient_id]),
            {"verified": True, "attachment_id": str(uuid.uuid4())},
            format="json",
            **self.auth,
        )
        self.assertEqual(missing.status_code, 400)
        with platform_admin_context():
            patient = Patient.objects.get(pk=patient_id)
            attachment = Attachment.objects.create(
                organization=patient.organization,
                patient=patient,
                file="attachments/poa.pdf",
                classification="CURRENT",
                category="OTHER",
                document_type="Power of Attorney",
                description="Verified Power of Attorney instrument",
                uploaded_by=self.nurse,
            )
        verified = self.client.post(
            reverse("care-patient-power-of-attorney", args=[patient_id]),
            {"verified": True, "attachment_id": str(attachment.pk)},
            format="json",
            **self.auth,
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertTrue(verified.data["next_of_kin_poa_verified"])
        self.assertEqual(verified.data["next_of_kin_poa_attachment_id"], str(attachment.pk))
        with platform_admin_context():
            contact = Patient.objects.get(pk=patient_id).next_of_kin
            self.assertEqual(contact.power_of_attorney_verified_by_id, self.nurse.pk)
            self.assertIsNotNone(contact.power_of_attorney_verified_at)

    def test_temporary_record_cannot_be_edited_only_resolved(self):
        pid = self.register(identity_status="UNKNOWN", full_name="", date_of_birth="").data[
            "patient_id"
        ]
        self.assertEqual(self.edit(pid, first_name="A", last_name="B").status_code, 400)

    def test_identifier_held_by_another_client_is_refused(self):
        self.register(id_document_type="NATIONAL_ID", id_document_number="12345678")
        other = self.register(
            full_name="Brian Ochieng",
            date_of_birth="1980-01-01",
            sex="MALE",
            confirm_new_record=True,
        ).data["patient_id"]
        response = self.edit(
            other,
            first_name="Brian",
            last_name="Ochieng",
            id_document_type="NATIONAL_ID",
            id_document_number="12345678",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("duplicate_of", response.data)


class TriageFlowTests(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_clinical()
        self.te_id = self.register().data["triage_encounter_id"]

    def test_draft_is_saved_server_side_and_returns_live_evaluation(self):
        response = self.client.put(
            reverse("care-triage-draft", args=[self.te_id]),
            {"answers": {"d_suicidal": "yes"}},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["evaluation"]["recommendation"], "ORANGE — preliminary")
        detail = self.client.get(reverse("care-triage", args=[self.te_id]), **self.auth)
        self.assertEqual(detail.data["status"], "IN_TRIAGE")
        self.assertEqual(detail.data["draft"]["answers"], {"d_suicidal": "yes"})

    def test_an_unsigned_triage_is_stopped_with_a_reason_and_cannot_be_signed(self):
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
        url = reverse("care-client-triage-end", args=[te.patient_id, self.te_id])
        refused = self.client.post(url, {"reason": ""}, format="json", **self.auth)
        self.assertEqual(refused.status_code, 400)
        stopped = self.client.post(
            url, {"reason": "Started in error; client was admitted"}, format="json", **self.auth
        )
        self.assertEqual(stopped.status_code, 200)
        with platform_admin_context():
            te.refresh_from_db()
        self.assertEqual(te.status, TriageEncounter.STATUS_ENDED_UNSIGNED)
        self.assertIn("Started in error", te.ended_reason)
        self.assertEqual(self.raw_sign({"schema": "v5"}).status_code, 400)
        listed = self.client.get(
            reverse("care-client-triages", args=[te.patient_id]), **self.auth
        ).data["results"][0]
        self.assertEqual(listed["status_label"], "Ended unsigned")
        self.assertFalse(listed["in_progress"])
        again = self.client.post(url, {"reason": "Second attempt here"}, format="json", **self.auth)
        self.assertEqual(again.status_code, 400)

    def raw_sign(self, answers, **extra):
        return self.client.post(
            reverse("care-triage-sign", args=[self.te_id]),
            {"answers": answers, "task_assignees": self.assign_all(), **extra},
            format="json",
            **self.auth,
        )

    def test_sign_is_blocked_until_the_v5_screen_is_complete(self):
        incomplete = self.raw_sign({"schema": "v5", "d_suicidal": "no"})
        self.assertEqual(incomplete.status_code, 400)
        self.assertIn("missing_keys", incomplete.data)

    def test_new_triages_are_never_signed_on_v3_or_v4(self):
        for answers in (CORE_NO, {"schema": "v4", **CORE_NO}):
            refused = self.raw_sign(answers, final_priority="GREEN")
            self.assertEqual(refused.status_code, 400, answers)
            self.assertIn("v5", str(refused.data))
        with platform_admin_context():
            self.assertFalse(TriageAssessment.objects.filter(status="COMPLETED").exists())

    def test_override_requires_a_reason(self):
        response = self.sign(self.te_id, CORE_NO, priority="YELLOW", decision="OVERRIDE")
        self.assertEqual(response.status_code, 400)

    def test_signing_records_priority_alerts_vitals_allergies_and_locks(self):
        answers = {
            **CORE_NO,
            "d_suicidal": "yes",
            "v_sbp": "128",
            "v_dbp": "82",
            "v_hr": "88",
            "v_measured_at": "2026-11-13T08:15",
            "v_source": "here",
            "a_allergy_status": "known",
            "a_allergy_detail": "Penicillin",
            "c_concern": "Low mood and alcohol",
        }
        response = self.sign(self.te_id, answers, priority="ORANGE")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["recommendation"], "ORANGE")
        self.assertEqual(response.data["signed_by"], "Jane Njoroge")
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
            self.assertEqual(
                (te.status, te.priority, te.triage_version), ("COMPLETED", "ORANGE", 1)
            )
            self.assertEqual(te.presenting_concern, "Low mood and alcohol")
            self.assertEqual(
                list(
                    ClinicalAlert.objects.filter(patient=te.patient).values_list(
                        "alert_code", flat=True
                    )
                ),
                ["SUICIDE_RISK"],
            )
            vitals = VitalSigns.objects.get(encounter=te.encounter)
            self.assertEqual((vitals.systolic_bp, vitals.heart_rate), (128, 88))
            self.assertEqual(te.patient.allergy_status, "ACTIVE_ALLERGIES")
            assessment = TriageAssessment.objects.get(triage_encounter=te)
            with self.assertRaises(PermissionError):
                assessment.save()
        # A second sign on a completed triage is refused.
        self.assertEqual(self.sign(self.te_id, CORE_NO).status_code, 400)

    def test_tasks_register_from_served_action_codes(self):
        url = reverse("care-triage-tasks", args=[self.te_id])
        me = str(self.nurse.pk)
        unknown = self.client.post(
            url,
            {"tasks": [{"action": "not_a_code", "assignee": me}], "status": "PENDING"},
            format="json",
            **self.auth,
        )
        self.assertEqual(unknown.status_code, 400)
        response = self.client.post(
            url,
            {"tasks": [{"action": "safety_plan", "assignee": me}], "status": "PENDING"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual([t["action_label"] for t in response.data], ["Safety Plan"])

    def test_recheck_becomes_due_and_signs_measured_observations_only(self):
        self.sign(self.te_id, CORE_NO, priority="YELLOW")
        with platform_admin_context():
            TriageEncounter.objects.filter(pk=self.te_id).update(
                next_recheck_at=timezone.now() - timedelta(minutes=1)
            )
        worklist = self.client.get(reverse("care-triage-worklist"), **self.auth)
        self.assertEqual(worklist.data["results"][0]["status"], "RECHECK_DUE")
        self.assertFalse(worklist.data["results"][0]["is_overdue"])

        bad = self.client.post(
            reverse("care-recheck-sign", args=[self.te_id]),
            {
                "change_since_last_check": "NO_CHANGE",
                "observations": {"heartRate": {"status": "MEASURED", "value": ""}},
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(bad.status_code, 400)
        ok = self.client.post(
            reverse("care-recheck-sign", args=[self.te_id]),
            {
                "change_since_last_check": "NO_CHANGE",
                "distress_behaviour": "LOW",
                "observations": {
                    "heartRate": {"status": "MEASURED", "value": "92"},
                    "temperature": {"status": "NOT_REPEATED", "value": ""},
                },
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(ok.status_code, 201)
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=self.te_id)
            self.assertEqual(te.status, "RECHECK_COMPLETED")
            self.assertGreater(te.next_recheck_at, timezone.now())
            self.assertEqual(
                VitalSigns.objects.filter(encounter=te.encounter).last().heart_rate, 92
            )

    def test_psychiatry_queue_orders_by_priority_and_review_activates_episode(self):
        self.sign(self.te_id, CORE_NO, priority="GREEN")
        red_id = self.register(full_name="David Otieno").data["triage_encounter_id"]
        self.sign(red_id, {**CORE_NO, "d_suicidal": "yes", "d_act_now": "yes"}, priority="RED")
        queue = self.client.get(reverse("care-psych-queue"), **self.auth).data["results"]
        self.assertEqual([row["priority"] for row in queue], ["RED", "GREEN"])

        response = self.client.post(reverse("care-open-review", args=[red_id]), **self.auth)
        self.assertEqual(response.status_code, 200)
        with platform_admin_context():
            te = TriageEncounter.objects.get(pk=red_id)
            self.assertEqual(te.episode.status, "active")
            statuses = list(
                EpisodeStatusHistory.objects.filter(episode=te.episode).values_list(
                    "status", "period_end"
                )
            )
        self.assertEqual([s for s, _ in statuses], ["waitlist", "active"])
        self.assertIsNotNone(statuses[0][1])

    def test_open_review_requires_a_signed_triage(self):
        response = self.client.post(reverse("care-open-review", args=[self.te_id]), **self.auth)
        self.assertEqual(response.status_code, 400)

    def test_triage_fhir_bundle_is_r4_conformant(self):
        self.sign(self.te_id, {**CORE_NO, "d_suicidal": "yes"}, priority="ORANGE")
        self.client.post(
            reverse("care-triage-tasks", args=[self.te_id]),
            {"tasks": [{"action": "safety_plan", "assignee": str(self.nurse.pk)}]},
            format="json",
            **self.auth,
        )
        bundle = self.client.get(reverse("care-triage-fhir", args=[self.te_id]), **self.auth).data
        self.assertEqual(validate_bundle(bundle), {})
        types = sorted({entry["resource"]["resourceType"] for entry in bundle["entry"]})
        self.assertEqual(
            types,
            [
                "Encounter",
                "EpisodeOfCare",
                "Flag",
                "Observation",
                "Patient",
                "Provenance",
                "QuestionnaireResponse",
                "RiskAssessment",
                "Task",
            ],
        )


class JourneyAndBillingTests(CarePathwayApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_clinical()
        response = self.register()
        self.patient_id = response.data["patient_id"]
        self.te_id = response.data["triage_encounter_id"]
        self.sign(self.te_id, {**CORE_NO, "d_suicidal": "yes"}, priority="ORANGE")

    def test_care_plan_suggests_actions_from_active_alerts(self):
        plan = self.client.get(
            reverse("care-client-care-plan", args=[self.patient_id]), **self.auth
        )
        self.assertIn("suicide risk", plan.data["recommendation"])
        self.assertEqual(plan.data["suggestions"][0]["title"], "Safety plan / enhanced observation")

    def test_one_shot_signed_intake_is_no_longer_accepted(self):
        """An intake is drafted and signed through the sectioned flow only."""
        response = self.client.post(
            reverse("care-client-intake", args=[self.patient_id]),
            {"presenting_concern": "Anxiety", "gad7_score": 14},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 405)

    def _activity(self):
        return self.client.post(
            reverse("care-client-activities", args=[self.patient_id]),
            {"title": "Psychological therapy", "goal": "CBT", "module": "THERAPY"},
            format="json",
            **self.auth,
        ).data["id"]

    def test_billable_intervention_creates_charge_and_unpriced_services_are_reported(self):
        activity = self._activity()
        with platform_admin_context():
            service = BillingService.objects.get(organization=self.org, name="Psychotherapy")
        response = self.client.post(
            reverse("care-client-interventions", args=[self.patient_id]),
            {
                "activity": activity,
                "intervention": "CBT session",
                "billable": True,
                "billing_service": str(service.id),
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        billing = self.client.get(reverse("care-billing"), **self.auth).data
        self.assertEqual(billing["events"], [])
        self.assertEqual(billing["unpriced_services"], ["Psychotherapy"])

        with platform_admin_context():
            service.rate = Decimal("5000")
            service.save()
        self.client.post(
            reverse("care-client-interventions", args=[self.patient_id]),
            {
                "activity": activity,
                "intervention": "CBT session 2",
                "billable": True,
                "billing_service": str(service.id),
            },
            format="json",
            **self.auth,
        )
        billing = self.client.get(reverse("care-billing"), **self.auth).data
        self.assertEqual(len(billing["events"]), 1)
        self.assertEqual(billing["events"][0]["status"], "unbilled")
        self.assertEqual(billing["summary"]["unbilled"]["amount"], "5000.00")

    def test_billable_intervention_needs_a_service(self):
        response = self.client.post(
            reverse("care-client-interventions", args=[self.patient_id]),
            {"activity": self._activity(), "intervention": "CBT", "billable": True},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)

    def test_only_org_admin_can_change_the_tariff(self):
        with platform_admin_context():
            service = BillingService.objects.get(organization=self.org, name="Admission")
        url = reverse("care-billing-service", args=[service.id])
        self.assertEqual(
            self.client.patch(url, {"rate": "15000"}, format="json", **self.auth).status_code, 403
        )
        with platform_admin_context():
            self.nurse.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
        self.assertEqual(
            self.client.patch(url, {"rate": "15000"}, format="json", **self.auth).status_code, 200
        )
        self.assertEqual(
            self.client.patch(url, {"rate": "-1"}, format="json", **self.auth).status_code, 400
        )

    def test_admission_joins_the_episode_and_records_an_admission_charge(self):
        from apps.ipd_ward.tests import active_legal_status

        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Ward A")
            bed = Bed.objects.create(organization=self.org, ward=ward, bed_number="12")
            patient = Patient.objects.get(pk=self.patient_id)
        status = active_legal_status(patient, self.nurse)
        response = self.client.post(
            reverse("ipd-admission-list"),
            {
                "patient": self.patient_id,
                "bed": str(bed.id),
                "admission_type": "VOLUNTARY",
                "clinical_priority": "ORANGE",
                "consent_status": "OBTAINED",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(str(response.data["episode"]), str(status.episode_id))
        with platform_admin_context():
            self.assertTrue(
                ChargeItem.objects.filter(
                    patient_id=self.patient_id, service__name="Admission"
                ).exists()
            )
        banner = self.client.get(reverse("care-client-banner", args=[self.patient_id]), **self.auth)
        self.assertEqual(banner.data["setting"]["type"], "INPATIENT")
        self.assertEqual(banner.data["priority"], "ORANGE")

    def test_dashboard_reports_and_record_views_respond(self):
        for name in ("care-dashboard", "care-reports", "care-documents"):
            self.assertEqual(self.client.get(reverse(name), **self.auth).status_code, 200, name)
        for name in (
            "care-client-snapshot",
            "care-client-timeline",
            "care-client-vitals",
            "care-client-legal",
            "care-client-billing",
        ):
            response = self.client.get(reverse(name, args=[self.patient_id]), **self.auth)
            self.assertEqual(response.status_code, 200, name)
        dashboard = self.client.get(reverse("care-dashboard"), **self.auth).data
        self.assertEqual(dashboard["red_orange"], 1)
        self.assertEqual(dashboard["psychiatry_queued"], 1)

    def test_consent_needs_facility_wording_and_snapshots_it(self):
        url = reverse("care-client-consent", args=[self.patient_id])
        self.assertEqual(
            self.client.post(url, {"granted": True}, format="json", **self.auth).status_code, 409
        )
        templates = reverse("care-consent-templates")
        payload = {"version": "v1", "text": "Facility-approved wording."}
        self.assertEqual(
            self.client.post(templates, payload, format="json", **self.auth).status_code, 403
        )
        with platform_admin_context():
            self.nurse.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
        self.assertEqual(
            self.client.post(templates, payload, format="json", **self.auth).status_code, 201
        )
        response = self.client.post(url, {"granted": True}, format="json", **self.auth)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["consent_text_version"], "v1")
        legal = self.client.get(reverse("care-client-legal", args=[self.patient_id]), **self.auth)
        self.assertTrue(legal.data["current_consent"]["granted"])
        self.assertEqual(legal.data["data_sharing_consent"][0]["consent_text_version"], "v1")

    def test_ai_note_wording_is_versioned_separately_from_hie_wording(self):
        with platform_admin_context():
            self.nurse.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
        templates = reverse("care-consent-templates")

        def post(body):
            return self.client.post(templates, body, format="json", **self.auth)

        self.assertEqual(post({"version": "v1", "text": "HIE wording."}).status_code, 201)
        ai = {"version": "v1", "text": "AI wording.", "consent_type": "AI_NOTE_PROCESSING"}
        # The same label is free per type, and publishing AI wording leaves HIE active.
        self.assertEqual(post(ai).status_code, 201)
        self.assertEqual(post({**ai, "version": "v2"}).status_code, 201)
        self.assertEqual(post({**ai, "consent_type": "NOT_A_TYPE"}).status_code, 400)
        active = {
            (t["consent_type"], t["version"])
            for t in self.client.get(templates, **self.auth).data["results"]
            if t["active"]
        }
        self.assertEqual(active, {("DATA_SHARING_HIE", "v1"), ("AI_NOTE_PROCESSING", "v2")})
        # Each client consent is recorded against its own type's wording.
        url = reverse("care-client-consent", args=[self.patient_id])
        response = self.client.post(
            url, {"granted": True, "consent_type": "AI_NOTE_PROCESSING"}, format="json", **self.auth
        )
        self.assertEqual(response.data["consent_text_version"], "v2")
        legal = self.client.get(reverse("care-client-legal", args=[self.patient_id]), **self.auth)
        self.assertEqual(legal.data["ai_consent"]["decision"], "YES")
        # AI consent never changes the client's HIE data-sharing flag.
        self.assertFalse(legal.data["current_consent"]["granted"])

    def test_alert_can_be_resolved_and_leaves_the_banner(self):
        banner = self.client.get(reverse("care-client-banner", args=[self.patient_id]), **self.auth)
        alert_id = banner.data["alerts"][0]["id"]
        response = self.client.post(reverse("care-alert-resolve", args=[alert_id]), **self.auth)
        self.assertEqual(response.data["status"], "RESOLVED")
        banner = self.client.get(reverse("care-client-banner", args=[self.patient_id]), **self.auth)
        self.assertEqual(banner.data["alerts"], [])

    def test_snapshot_reports_episode_waiting_time(self):
        self.client.post(reverse("care-open-review", args=[self.te_id]), **self.auth)
        snapshot = self.client.get(
            reverse("care-client-snapshot", args=[self.patient_id]), **self.auth
        ).data
        self.assertEqual(snapshot["episode"]["status"], "active")
        self.assertIsNotNone(snapshot["episode"]["waiting_minutes"])
        self.assertEqual(
            [h["status"] for h in snapshot["episode"]["history"]], ["waitlist", "active"]
        )

    def test_valuesets_are_served_from_the_database(self):
        response = self.client.get(
            reverse("care-valuesets"), {"ids": "triage-priority,payer"}, **self.auth
        )
        self.assertEqual(sorted(response.data), ["payer", "triage-priority"])
        self.assertTrue(LocalValueSet.objects.filter(id="triage-action").exists())


class NewOrganizationTariffTests(SimpleTestCase):
    def test_service_names_cover_the_mockup_list(self):
        from .valuesets import BILLING_SERVICE_NAMES

        self.assertEqual(len(BILLING_SERVICE_NAMES), 15)
        self.assertIn("Follow-up & After-care", BILLING_SERVICE_NAMES)
        self.assertIn("Family Psychotherapy", BILLING_SERVICE_NAMES)  # guide.md 2026-11-17


class PatientNameTests(SimpleTestCase):
    def test_unidentified_name_falls_back_to_record_number(self):
        patient = Patient(identity_status="UNIDENTIFIED", citramac_number="202610ORG-001")
        self.assertEqual(patient.get_full_name(), "Unidentified person (202610ORG-001)")
