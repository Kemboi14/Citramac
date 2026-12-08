"""Sectioned intake: served schema, draft → sign lifecycle, carry-forward, restricted content."""

import uuid

from django.urls import reverse

from apps.accounts.models import Permission, Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import AllergyRecord, Patient
from apps.clinical_encounter.models import DiagnosisCode
from apps.dha_interop.models import IcdCodeIndex
from apps.tenancy.context import platform_admin_context

from . import intake_schema
from .models import IntakeAssessment, MedicationHistoryEntry
from .tests import CORE_NO, CarePathwayApiTestCase


class IntakeTestCase(CarePathwayApiTestCase):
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

    def sign_triage(self, **answers):
        response = self.sign(self.te_id, {**CORE_NO, **answers}, priority="ORANGE")
        self.assertEqual(response.status_code, 201, response.data)

    def draft(self):
        return self.client.get(reverse("care-client-intake-draft", args=[self.pid]), **self.auth)

    def save(self, sections=None, section_state=None, **extra):
        return self.client.put(
            reverse("care-client-intake-draft", args=[self.pid]),
            {"sections": sections or {}, "section_state": section_state or {}, **extra},
            format="json",
            **self.auth,
        )

    def sign_intake(self, completeness="COMPLETE", task_assignees=None):
        payload = {"completeness": completeness}
        if task_assignees is not None:
            payload["task_assignees"] = task_assignees
        return self.client.post(
            reverse("care-client-intake-sign", args=[self.pid]),
            payload,
            format="json",
            **self.auth,
        )

    def complete_required(self):
        """Fill every item the completeness check demands."""
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            MedicationHistoryEntry.objects.create(
                organization=self.org, patient=patient, name="Sertraline", dose="50 mg"
            )
            code, _ = IcdCodeIndex.objects.get_or_create(
                code="6A70", defaults={"description": "Single episode depressive disorder"}
            )
            from apps.care_pathway import services

            episode = services.get_or_open_episode(patient, self.nurse)
            encounter = services.clinical_encounter_for(patient, episode, self.nurse)
            DiagnosisCode.objects.create(
                organization=self.org, encounter=encounter, icd11_code=code, is_primary=True
            )
        self.save(
            sections={
                "pres": {"own": "Low mood for two months"},
                "mse": {"mood": "Low", "thought_content": "No abnormality"},
            }
        )

    def test_client_banner_derives_journey_status_from_saved_records(self):
        from . import services

        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            self.assertEqual(
                services.banner_for(patient, include_journey=True)["journey_status"]["triage"],
                "in_progress",
            )
            self.assertEqual(
                services.banner_for(patient, include_journey=True)["journey_status"]["intake"],
                "incomplete",
            )
            IntakeAssessment.objects.create(organization=self.org, patient=patient)
            self.assertEqual(
                services.banner_for(patient, include_journey=True)["journey_status"]["intake"],
                "in_progress",
            )
            assessment = IntakeAssessment.objects.get(patient=patient)
            assessment.status = IntakeAssessment.STATUS_SIGNED
            assessment.save(update_fields=["status"])
            self.assertEqual(
                services.banner_for(patient, include_journey=True)["journey_status"]["intake"],
                "complete",
            )

        self.sign_triage()
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            self.assertEqual(
                services.banner_for(patient, include_journey=True)["journey_status"]["triage"],
                "complete",
            )


class IntakeSchemaTests(IntakeTestCase):
    def test_schema_is_served_with_required_sections_and_risk_rows(self):
        response = self.client.get(reverse("care-intake-schema"), **self.auth)
        self.assertEqual(response.status_code, 200)
        keys = [s["key"] for s in response.data["sections"]]
        self.assertEqual(len(keys), 24)
        self.assertEqual(
            set(response.data["required"]), {"pres", "risk", "meds", "allergy", "mse", "form"}
        )
        self.assertEqual(len(response.data["riskRows"]), 6)
        risk = next(s for s in response.data["sections"] if s["key"] == "risk")
        self.assertEqual(risk["title"], "Immediate & clinical risk assessment")
        other_risk = next(field for field in risk["fields"] if field["key"] == "other")
        self.assertEqual(other_risk["type"], "textarea")
        labels = {row["key"]: row["label"] for row in response.data["riskRows"]}
        self.assertEqual(labels["absconding"], "Absconding/Leave care risk")
        self.assertEqual(labels["neglect"], "Self-neglect/vulnerability")

    def test_every_referenced_valueset_is_seeded_and_served(self):
        ids = {
            f["valueset"]
            for section in intake_schema.SECTIONS
            for f in section["fields"]
            if f.get("valueset")
        } | {f"mse-{k.replace('_', '-')}" for k, _l, opts in intake_schema.MSE_DOMAINS if opts}
        served = self.client.get(
            reverse("care-valuesets") + "?ids=" + ",".join(sorted(ids)), **self.auth
        ).data
        self.assertEqual(ids - set(served), set())


class IntakeLifecycleTests(IntakeTestCase):
    def test_first_draft_carries_forward_triage_with_source_and_unconfirmed(self):
        self.sign_triage(d_suicidal="yes", d_means="yes", c_concern="Low mood, drinking more")
        data = self.draft().data
        self.assertEqual(data["status"], "DRAFT")
        sections = data["sections"]
        self.assertEqual(sections["pres"]["own"], "Low mood, drinking more")
        self.assertEqual(sections["pres"]["_sources"]["own"]["stage"], "Triage")
        self.assertEqual(sections["risk"]["rows"]["suicide"], ["Thoughts", "Access to means"])
        self.assertFalse(sections["risk"]["carried"]["suicide:Thoughts"]["confirmed"])

    def test_presenting_concern_prefill_includes_the_triage_description(self):
        self.sign_triage(
            c_concern="Drinking every day", c_description="Worse since losing his job."
        )
        own = self.draft().data["sections"]["pres"]["own"]
        self.assertEqual(own, "Drinking every day\n\nWorse since losing his job.")

    def test_autosave_merges_sections_and_rejects_unknown_ones(self):
        self.draft()
        self.save(
            sections={"sx": {"weight_change": "Lost 3 kg"}}, section_state={"sx": "In progress"}
        )
        self.save(sections={"sx": {"onset": "x"}})
        data = self.draft().data
        self.assertEqual(data["sections"]["sx"], {"weight_change": "Lost 3 kg", "onset": "x"})
        self.assertEqual(data["section_overview"]["sx"], "In progress")
        self.assertEqual(self.save(sections={"nope": {}}).status_code, 400)
        self.assertEqual(self.save(section_state={"sx": "Done-ish"}).status_code, 400)

    def test_cannot_sign_complete_with_outstanding_items_and_lists_them(self):
        self.draft()
        response = self.sign_intake()
        self.assertEqual(response.status_code, 400)
        outstanding = response.data["outstanding"]
        self.assertTrue(any("Presenting concern" in item for item in outstanding))
        self.assertTrue(any("Medication" in item for item in outstanding))
        self.assertTrue(any("MSE" in item for item in outstanding))
        self.assertTrue(any("diagnosis" in item for item in outstanding))

    def test_unconfirmed_carried_risk_blocks_completion_until_confirmed(self):
        self.sign_triage(d_suicidal="yes")
        self.draft()
        self.complete_required()
        blocked = self.sign_intake()
        self.assertTrue(
            any("carried-forward" in item for item in blocked.data["outstanding"]), blocked.data
        )
        draft = self.draft().data["sections"]["risk"]
        carried = {k: {**v, "confirmed": True} for k, v in draft["carried"].items()}
        self.save(
            sections={
                "risk": {
                    "carried": carried,
                    "static": "a",
                    "dynamic": "b",
                    "protective": "c",
                    "change_72h": "d",
                    "summary": "e",
                    "formulation_signed_at": "2026-10-12T10:00:00Z",
                }
            }
        )
        self.assertEqual(self.sign_intake().status_code, 200)

    def test_complete_sign_locks_the_version_and_a_correction_is_a_new_version(self):
        self.draft()
        self.complete_required()
        signed = self.sign_intake()
        self.assertEqual(signed.status_code, 200, signed.data)
        self.assertEqual(signed.data["status"], "SIGNED")
        self.assertEqual(signed.data["version"], 1)
        # No draft remains, so saving is refused…
        self.assertEqual(self.save(sections={"sx": {"onset": "x"}}).status_code, 400)
        # …and reopening clones v1 into a v2 draft with nothing re-asked.
        again = self.draft().data
        self.assertEqual((again["status"], again["version"]), ("DRAFT", 2))
        self.assertEqual(again["sections"]["pres"]["own"], "Low mood for two months")
        with platform_admin_context():
            self.assertEqual(IntakeAssessment.objects.filter(patient_id=self.pid).count(), 2)

    def test_editing_a_signed_intake_needs_a_reason_and_keeps_the_original(self):
        self.draft()
        self.complete_required()
        self.assertEqual(self.sign_intake().status_code, 200)
        self.draft()  # opening after signing clones v1 into a v2 draft
        refused = self.sign_intake()
        self.assertEqual(refused.status_code, 400, refused.data)
        reason_url = reverse("care-client-intake-edit-reason", args=[self.pid])
        self.assertEqual(
            self.client.post(reason_url, {"reason": "x"}, format="json", **self.auth).status_code,
            400,
        )
        given = self.client.post(
            reason_url, {"reason": "Corrected substance history"}, format="json", **self.auth
        )
        self.assertEqual(given.status_code, 200, given.data)
        signed = self.sign_intake()
        self.assertEqual(signed.status_code, 200, signed.data)
        self.assertEqual(signed.data["version"], 2)
        summaries = self.client.get(
            reverse("care-client-intake-summaries", args=[self.pid]), **self.auth
        ).data["results"]
        self.assertEqual([i["version"] for i in summaries], [2, 1])
        self.assertEqual(summaries[0]["edit_reason"], "Corrected substance history")

    def test_partial_sign_needs_a_reason_and_a_handover_message(self):
        self.draft()
        self.assertEqual(self.sign_intake("PARTIAL").status_code, 400)
        self.save(
            sections={
                "close": {"reason_incomplete": "Client left", "message": "Complete MSE tomorrow"}
            }
        )
        response = self.sign_intake("PARTIAL")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["completeness"], "PARTIAL")
        self.assertTrue(response.data["outstanding"])

    def test_unconfirmed_allergy_is_outstanding(self):
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            AllergyRecord.objects.create(
                organization=self.org,
                patient=patient,
                substance="Penicillin",
                verification_status="UNCONFIRMED",
            )
        data = self.draft().data
        self.assertTrue(any("allergy" in item.lower() for item in data["outstanding_now"]))

    def test_mse_lives_in_the_one_store_with_the_new_domains(self):
        self.draft()
        self.save(sections={"mse": {"mood": "Flat", "rapport": "Fair", "reliability": "Reliable"}})
        with platform_admin_context():
            draft = IntakeAssessment.objects.get(patient_id=self.pid, status="DRAFT")
            self.assertEqual(draft.mse.mood, "Flat")
            self.assertEqual(draft.mse.rapport, "Fair")
            first_mse = draft.mse_id
        self.save(sections={"mse": {"mood": "Brighter"}})
        with platform_admin_context():
            draft.refresh_from_db()
            self.assertEqual(draft.mse_id, first_mse)  # edited in place while draft
            self.assertEqual(draft.mse.mood, "Brighter")


class IntakeRiskTaskTests(IntakeTestCase):
    def prepare_complete_intake(self):
        self.draft()
        self.complete_required()

    def save_risk_actions(self, *displays):
        self.save(
            sections={"risk": {"actions": [intake_schema._code(display) for display in displays]}}
        )

    def test_selected_follow_up_requires_a_named_assignee_before_signing(self):
        from .models import CareTask

        self.prepare_complete_intake()
        self.save_risk_actions("Safety plan triggered")
        response = self.sign_intake()
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("task_assignees", response.data)
        with platform_admin_context():
            draft = IntakeAssessment.objects.get(patient_id=self.pid, status="DRAFT")
            self.assertEqual(draft.risk_action_tasks.count(), 0)
            self.assertEqual(CareTask.objects.filter(intake_assessment=draft).count(), 0)

    def test_emergency_escalation_is_not_queued_as_a_delayed_task(self):
        from .models import CareTask

        self.prepare_complete_intake()
        self.save_risk_actions("Emergency/medical escalation")
        response = self.sign_intake(task_assignees={})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["risk_action_tasks"], [])
        with platform_admin_context():
            self.assertFalse(
                CareTask.objects.filter(intake_assessment_id=response.data["id"]).exists()
            )

    def test_formulation_signature_is_not_a_follow_up_task(self):
        self.prepare_complete_intake()
        self.save_risk_actions("Structured risk formulation completed")
        response = self.sign_intake(task_assignees={})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["sections"]["risk"]["actions"], [])
        self.assertEqual(response.data["risk_action_tasks"], [])

    def test_follow_up_is_not_copied_into_the_next_signed_version(self):
        self.prepare_complete_intake()
        self.save_risk_actions("Safety plan triggered")
        action_code = intake_schema._code("Safety plan triggered")
        signed = self.sign_intake(task_assignees={action_code: str(self.nurse.pk)})
        self.assertEqual(signed.status_code, 200, signed.data)

        next_draft = self.draft().data
        self.assertEqual(next_draft["version"], 2)
        self.assertEqual(next_draft["sections"]["risk"]["actions"], [])
        with platform_admin_context():
            earlier = IntakeAssessment.objects.get(pk=signed.data["id"])
            self.assertEqual(earlier.sections["risk"]["actions"], [action_code])
            self.assertEqual(earlier.risk_action_tasks.count(), 1)

    def test_follow_up_is_assigned_notified_linked_and_emitted_as_r4_task(self):
        import uuid

        from apps.dha_interop.fhir_validation import kenya_core
        from apps.dha_interop.fhir_validation.validator import validate_bundle, validate_resource
        from apps.notifications.models import Notification

        from . import intake_risk_tasks
        from .models import CarePlan, CareTask

        with platform_admin_context():
            assignee = User.objects.create_user(
                email=f"assignee-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Peter",
                last_name="Otieno",
            )
        self.make_clinical(assignee)
        self.prepare_complete_intake()
        self.save_risk_actions("Safety plan triggered")
        action_code = intake_schema._code("Safety plan triggered")
        options = self.client.get(
            reverse("care-intake-task-assignees", args=[self.pid]) + f"?actions={action_code}",
            **self.auth,
        )
        self.assertEqual(options.status_code, 200, options.data)
        action = options.data["actions"][0]
        self.assertIn(str(assignee.pk), {person["id"] for person in action["people"]})

        signed = self.sign_intake(task_assignees={action_code: str(assignee.pk)})
        self.assertEqual(signed.status_code, 200, signed.data)
        self.assertEqual(len(signed.data["risk_action_tasks"]), 1)
        task_id = signed.data["risk_action_tasks"][0]["id"]
        with platform_admin_context():
            task = CareTask.objects.select_related("care_plan_activity", "created_by").get(
                pk=task_id
            )
            self.assertEqual(task.assignee_id, assignee.pk)
            self.assertEqual(task.status, "INITIATED")
            self.assertEqual(str(task.intake_assessment_id), signed.data["id"])
            self.assertEqual(task.care_plan_activity.action_key, "safety")
            self.assertEqual(
                CarePlan.objects.get(episode=task.episode)
                .activities.get(action_key="safety")
                .responsible_id,
                assignee.pk,
            )
            self.assertTrue(
                Notification.objects.filter(
                    recipient=assignee, title="Intake task assigned"
                ).exists()
            )
            from .attention import my_tasks

            self.assertTrue(
                any(item["key"] == f"caretask:{task.pk}" for item in my_tasks(assignee))
            )
            resource = intake_risk_tasks.fhir_task_resource(task).model_dump(
                mode="json", exclude_none=True, by_alias=True
            )

        self.assertEqual(validate_resource(resource), [])
        profile = kenya_core.profile_url("kenya-core-task")
        self.assertEqual(kenya_core.check(resource, profile), [])
        fhir = self.client.get(reverse("care-intake-risk-task-fhir", args=[task_id]), **self.auth)
        self.assertEqual(fhir.status_code, 200, fhir.data)
        self.assertEqual(validate_bundle(fhir.data), {})
        [task_entry, provenance_entry] = fhir.data["entry"]
        self.assertEqual(task_entry["resource"]["resourceType"], "Task")
        self.assertEqual(task_entry["resource"]["status"], "requested")
        self.assertEqual(provenance_entry["resource"]["resourceType"], "Provenance")
        self.assertEqual(
            provenance_entry["resource"]["target"][0]["reference"], task_entry["fullUrl"]
        )
        # The action is what the Task is (Task.code), never repurposed as its reason.
        self.assertNotIn("reasonCode", task_entry["resource"])
        self.assertIn(
            {
                "system": "urn:citramac:codesystem:triage-action",
                "code": "safety_plan",
                "display": task_entry["resource"]["code"]["text"],
            },
            task_entry["resource"]["code"]["coding"],
        )
        # Only the Task claims the Kenya Core Task profile.
        self.assertEqual(task_entry["resource"]["meta"]["profile"], [profile])
        self.assertNotIn("profile", provenance_entry["resource"]["meta"])
        self.assertNotIn("profile", fhir.data["meta"])
        self.assertEqual(
            provenance_entry["resource"]["meta"]["security"],
            task_entry["resource"]["meta"]["security"],
        )


class RestrictedContentTests(IntakeTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.front_desk = User.objects.create_user(
                email=f"fd-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            # A clinician who records care but may not see restricted content
            # (Front Desk no longer opens the client record at all, 2026-12-03).
            role = Role.objects.create(organization=self.org, name="Care only")
            role.permissions.add(Permission.objects.get(codename="clinical.care.record"))
            self.front_desk.roles.add(role)
        self.fd_auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.front_desk)[0]}"}

    def test_trauma_detail_reaches_treating_clinicians_only(self):
        self.draft()
        self.save(sections={"trauma": {"detail": "Sensitive detail", "grief": "Lost a parent"}})
        clinician = self.draft().data["sections"]["trauma"]
        self.assertEqual(clinician["detail"], "Sensitive detail")
        url = reverse("care-client-intake", args=[self.pid])
        # A clinician without restricted access sees the section, not the detail.
        other = self.client.get(url, **self.fd_auth).data["results"][0]["sections"]["trauma"]
        self.assertNotIn("detail", other)
        self.assertEqual(other["grief"], "Lost a parent")
        # Without a clinical role (front desk) the intake is refused outright (2026-12-03).
        with platform_admin_context():
            self.front_desk.roles.clear()
        self.assertEqual(self.client.get(url, **self.fd_auth).status_code, 403)


class MedicationHistoryTests(IntakeTestCase):
    def test_entries_are_retired_never_deleted(self):
        url = reverse("care-client-medication-history", args=[self.pid])
        created = self.client.post(
            url,
            {"name": "Olanzapine", "dose": "10 mg", "frequency": "BD"},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201)
        entry_id = created.data["id"]
        self.assertEqual(len(self.client.get(url, **self.auth).data["results"]), 1)
        gone = self.client.delete(
            reverse("care-medication-history-entry", args=[entry_id]), **self.auth
        )
        self.assertEqual(gone.status_code, 204)
        self.assertEqual(self.client.get(url, **self.auth).data["results"], [])
        with platform_admin_context():
            self.assertTrue(MedicationHistoryEntry.objects.filter(pk=entry_id).exists())

    def test_updating_entry_appends_a_revision_and_keeps_the_prior_entry(self):
        url = reverse("care-client-medication-history", args=[self.pid])
        created = self.client.post(
            url,
            {"name": "Sertraline", "dose": "50 mg", "frequency": "Daily"},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201)
        original_id = created.data["id"]

        revised = self.client.put(
            reverse("care-medication-history-entry", args=[original_id]),
            {
                "name": "Sertraline",
                "dose": "100 mg",
                "frequency": "Daily",
                "route": "oral",
                "reason": "Indication documented",
                "status": "TAKING",
                "source": "Psychiatry",
            },
            format="json",
            **self.auth,
        )

        self.assertEqual(revised.status_code, 201, revised.data)
        self.assertEqual(revised.data["dose"], "100 mg")
        self.assertEqual(len(self.client.get(url, **self.auth).data["results"]), 1)
        with platform_admin_context():
            original = MedicationHistoryEntry.objects.get(pk=original_id)
            self.assertIsNotNone(original.superseded_at)
            self.assertTrue(MedicationHistoryEntry.objects.filter(pk=revised.data["id"]).exists())

    def test_superseded_entry_cannot_be_revised_again(self):
        url = reverse("care-client-medication-history", args=[self.pid])
        created = self.client.post(url, {"name": "Sertraline"}, format="json", **self.auth)
        self.assertEqual(created.status_code, 201)
        self.client.delete(
            reverse("care-medication-history-entry", args=[created.data["id"]]), **self.auth
        )

        revised = self.client.put(
            reverse("care-medication-history-entry", args=[created.data["id"]]),
            {"name": "Sertraline", "dose": "100 mg"},
            format="json",
            **self.auth,
        )

        self.assertEqual(revised.status_code, 400)


class AllergySectionTests(IntakeTestCase):
    def test_client_reported_allergy_is_confirmed_by_a_clinician(self):
        with platform_admin_context():
            patient = Patient.objects.get(pk=self.pid)
            record = AllergyRecord.objects.create(
                organization=self.org,
                patient=patient,
                substance="Penicillin",
                verification_status="UNCONFIRMED",
            )
        url = reverse("care-client-allergy", args=[self.pid])
        self.assertEqual(
            self.client.get(url, **self.auth).data["records"][0]["verification_status"],
            "UNCONFIRMED",
        )
        done = self.client.post(
            reverse("care-allergy-verify", args=[record.pk]),
            {"verification_status": "CONFIRMED"},
            format="json",
            **self.auth,
        )
        self.assertEqual(done.data["records"][0]["verification_status"], "CONFIRMED")
        self.assertEqual(
            self.client.put(url, {"status": "ACTIVE_ALLERGIES"}, format="json", **self.auth).data[
                "status"
            ],
            "ACTIVE_ALLERGIES",
        )
        self.assertEqual(
            self.client.put(url, {"status": "nope"}, format="json", **self.auth).status_code, 400
        )
        bad = self.client.post(
            reverse("care-allergy-verify", args=[record.pk]),
            {"verification_status": "MAYBE"},
            format="json",
            **self.auth,
        )
        self.assertEqual(bad.status_code, 400)


class TriageCarryForwardMappingTests(IntakeTestCase):
    """Triage → intake risk register mapping (v4 mockup triageRiskItems)."""

    def rows(self):
        return self.draft().data["sections"]["risk"]["rows"]

    def test_none_identified_safeguarding_carries_nothing(self):
        self.sign_triage(i_flags=["none_identified"])
        self.assertNotIn("safeguarding", self.rows())

    def test_safeguarding_flags_map_to_their_own_options(self):
        self.sign_triage(i_flags=["sexual_violence", "child_safeguarding", "domestic_violence"])
        self.assertEqual(
            sorted(self.rows()["safeguarding"]),
            ["Abuse", "Child concern", "Sexual violence/exploitation"],
        )

    def test_feeling_unsafe_is_a_vulnerability_not_neglect(self):
        self.sign_triage(i_safe="no")
        rows = self.rows()
        self.assertEqual(rows["neglect"], ["Exploitation/vulnerability concern"])
        self.assertNotIn("safeguarding", rows)

    def test_medical_concern_carries_forward(self):
        self.sign_triage(
            h_concern="yes", h_flags=["chest_pain"], h_next="managed_here", h_referred_in="no"
        )
        self.assertEqual(self.rows()["medical"], ["Concern identified"])


class RiskFormulationSignatureTests(IntakeTestCase):
    FORMULATION = {
        "static": "a",
        "dynamic": "b",
        "protective": "c",
        "change_72h": "d",
        "summary": "e",
    }

    def risk(self):
        return self.draft().data["sections"]["risk"]

    def test_server_records_signer_and_time_not_the_client_value(self):
        self.draft()
        self.save(
            sections={
                "risk": {
                    **self.FORMULATION,
                    "formulation_signed_at": "1999-01-01T00:00:00Z",
                    "formulation_signed_by": "Someone else",
                }
            }
        )
        risk = self.risk()
        self.assertNotEqual(risk["formulation_signed_at"], "1999-01-01T00:00:00Z")
        self.assertEqual(
            risk["formulation_signed_by"], self.nurse.get_full_name() or self.nurse.get_username()
        )

    def test_cannot_sign_an_incomplete_formulation(self):
        self.draft()
        response = self.save(sections={"risk": {"static": "a", "formulation_signed_at": "sign"}})
        self.assertEqual(response.status_code, 400)

    def test_autosave_echo_keeps_the_original_signature_time(self):
        self.draft()
        self.save(sections={"risk": {**self.FORMULATION, "formulation_signed_at": "sign"}})
        signed_at = self.risk()["formulation_signed_at"]
        self.save(sections={"risk": {**self.FORMULATION, "formulation_signed_at": signed_at}})
        self.assertEqual(self.risk()["formulation_signed_at"], signed_at)

    def test_not_present_carried_finding_is_kept_with_who_resolved_it(self):
        self.sign_triage(d_suicidal="yes")
        carried = self.risk()["carried"]
        carried["suicide:Thoughts"] = {
            **carried["suicide:Thoughts"],
            "confirmed": True,
            "not_present": True,
        }
        self.save(sections={"risk": {"rows": {"suicide": []}, "carried": carried}})
        entry = self.risk()["carried"]["suicide:Thoughts"]
        self.assertTrue(entry["not_present"])
        self.assertTrue(entry["resolved_at"])


class AdditionalSymptomNotesRetiredTests(IntakeTestCase):
    """The free-text box under the symptom notes is no longer asked (2026-12-07)."""

    def test_form_no_longer_asks_it(self):
        schema = self.client.get(reverse("care-intake-schema"), **self.auth).data
        sx = next(s for s in schema["sections"] if s["key"] == "sx")
        self.assertNotIn("hpi", [f["key"] for f in sx["fields"]])

    def test_a_draft_holding_it_has_it_moved_under_the_description(self):
        self.draft()
        with platform_admin_context():
            draft = IntakeAssessment.objects.get(patient_id=self.pid)
            draft.sections["pres"] = {"own": "Low mood"}
            draft.sections["sx"] = {"hpi": "Worse after drinking"}
            draft.save()
        sections = self.draft().data["sections"]
        self.assertEqual(
            sections["pres"]["own"], "Low mood\n\nNotes on current symptoms\nWorse after drinking"
        )
        self.assertNotIn("hpi", sections["sx"])


class SleepGroupTests(IntakeTestCase):
    """Sleep is asked in one group, and hours of sleep must be 0–24 (2026-12-07)."""

    def test_sleep_questions_are_one_group(self):
        schema = self.client.get(reverse("care-intake-schema"), **self.auth).data
        sx = next(s for s in schema["sections"] if s["key"] == "sx")
        sleep = [f["key"] for f in sx["fields"] if f.get("group") == "Sleep"]
        self.assertEqual(
            sleep, ["sleep_hours", "sleep_quality", "sleep_problems", "sleep_problems_other"]
        )

    def test_hours_of_sleep_out_of_range_are_refused(self):
        self.draft()
        self.assertEqual(self.save(sections={"sx": {"sleep_hours": "-4"}}).status_code, 400)
        self.assertEqual(self.save(sections={"sx": {"sleep_hours": "21"}}).status_code, 400)
        self.assertEqual(self.save(sections={"sx": {"sleep_hours": "4.3"}}).status_code, 400)
        self.assertEqual(self.save(sections={"sx": {"sleep_hours": "4.5"}}).status_code, 200)

    def test_sleep_problems_that_contradict_are_refused(self):
        self.draft()
        both = {"sleep_problems": ["INSOMNIA", "HYPERSOMNIA"]}
        self.assertEqual(self.save(sections={"sx": both}).status_code, 400)
        none = {"sleep_problems": ["NONE", "NIGHTMARES"]}
        self.assertEqual(self.save(sections={"sx": none}).status_code, 400)
        fine = {"sleep_problems": ["INSOMNIA", "NIGHTMARES"]}
        self.assertEqual(self.save(sections={"sx": fine}).status_code, 200)


class WhyNowMergedTests(IntakeTestCase):
    """Section 1's "why now" is part of the client's own description (2026-12-07)."""

    def test_form_no_longer_asks_why_now(self):
        schema = self.client.get(reverse("care-intake-schema"), **self.auth).data
        pres = next(s for s in schema["sections"] if s["key"] == "pres")
        self.assertNotIn("why_now", [f["key"] for f in pres["fields"]])
        self.assertIn(
            "seek help now", next(f for f in pres["fields"] if f["key"] == "own")["label"]
        )

    def test_a_draft_holding_why_now_has_it_moved_under_the_description(self):
        self.draft()
        with platform_admin_context():
            draft = IntakeAssessment.objects.get(patient_id=self.pid)
            draft.sections["pres"] = {"own": "Low mood", "why_now": "Lost his job"}
            draft.save()
        pres = self.draft().data["sections"]["pres"]
        self.assertEqual(pres["own"], "Low mood\n\nRecent changes\nLost his job")
        self.assertNotIn("why_now", pres)

    def test_why_now_sent_by_an_old_form_is_folded_in(self):
        self.draft()
        self.save(sections={"pres": {"own": "Low mood", "why_now": "Wife asked him to come"}})
        pres = self.draft().data["sections"]["pres"]
        self.assertEqual(pres["own"], "Low mood\n\nRecent changes\nWife asked him to come")

    def test_a_signed_intake_keeps_and_shows_its_why_now_answer(self):
        from . import client_report

        with platform_admin_context():
            signed = IntakeAssessment.objects.create(
                organization=self.org,
                patient_id=self.pid,
                status=IntakeAssessment.STATUS_SIGNED,
                sections={"pres": {"own": "Low mood", "why_now": "Lost his job"}},
            )
            rows = client_report._intake_sections(signed, {})[0]["rows"]
            signed.refresh_from_db()
        self.assertIn(
            {
                "label": "What has changed recently? What made the client seek care now?",
                "value": "Lost his job",
            },
            rows,
        )
        self.assertEqual(signed.sections["pres"]["why_now"], "Lost his job")


class ReferralConcernQuestionTests(IntakeTestCase):
    """The referral concern is asked only after "Is there a concern from …?" Yes (2026-12-07)."""

    def test_concern_is_shown_only_after_yes(self):
        schema = self.client.get(reverse("care-intake-schema"), **self.auth).data
        pres = next(s for s in schema["sections"] if s["key"] == "pres")
        keys = [f["key"] for f in pres["fields"]]
        self.assertLess(keys.index("referral_concern"), keys.index("referral"))
        referral = next(f for f in pres["fields"] if f["key"] == "referral")
        self.assertEqual(referral["show_when"], {"field": "referral_concern", "in": ["yes"]})

    def test_answering_no_drops_the_concern_text(self):
        self.draft()
        self.save(sections={"pres": {"referral_concern": "yes", "referral": "Wife worried"}})
        self.save(sections={"pres": {"referral_concern": "no"}})
        pres = self.draft().data["sections"]["pres"]
        self.assertEqual(pres["referral_concern"], "no")
        self.assertNotIn("referral", pres)

    def test_a_draft_with_concern_text_from_before_the_question_is_answered_yes(self):
        self.draft()
        with platform_admin_context():
            draft = IntakeAssessment.objects.get(patient_id=self.pid)
            draft.sections["pres"] = {"own": "Low mood", "referral": "Wife worried"}
            draft.save()
        pres = self.draft().data["sections"]["pres"]
        self.assertEqual(pres["referral_concern"], "yes")
        self.assertEqual(pres["referral"], "Wife worried")
        self.save(sections={"pres": {"own": "Low mood, drinking"}})
        self.assertEqual(self.draft().data["sections"]["pres"]["referral"], "Wife worried")

    def test_other_type_of_presentation_has_its_own_description(self):
        self.draft()
        self.save(sections={"pres": {"type": ["RELAPSE", "OTHER"], "type_other": "Court order"}})
        self.assertEqual(self.draft().data["sections"]["pres"]["type_other"], "Court order")
        self.save(sections={"pres": {"type": ["RELAPSE"]}})
        self.assertNotIn("type_other", self.draft().data["sections"]["pres"])


class SymptomNotesTests(IntakeTestCase):
    """Each ticked symptom has its own note; an unticked one's note is not kept."""

    def test_notes_follow_the_ticked_symptoms(self):
        self.draft()
        self.save(
            sections={
                "sx": {
                    "list": ["LOW_MOOD", "PANIC"],
                    "symptom_notes": {"LOW_MOOD": "Most days", "PANIC": "Twice a week"},
                }
            }
        )
        self.save(sections={"sx": {"list": ["LOW_MOOD"]}})
        sx = self.draft().data["sections"]["sx"]
        self.assertEqual(sx["symptom_notes"], {"LOW_MOOD": "Most days"})

    def test_summary_names_each_note_by_its_symptom(self):
        from . import client_report

        with platform_admin_context():
            intake = IntakeAssessment.objects.create(
                organization=self.org,
                patient_id=self.pid,
                sections={"sx": {"symptom_notes": {"LOW_MOOD": "Most days"}}},
            )
            rows = client_report._intake_sections(
                intake, {("intake-symptoms", "LOW_MOOD"): "Low mood"}
            )[0]["rows"]
        self.assertIn(
            {
                "label": "Describe current symptoms, severity, frequency, triggers and impact",
                "value": "Low mood: Most days",
            },
            rows,
        )
