from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .models import CareTeamMembership, PsychotherapySession


class MhpCareTeamRestrictionTests(APITestCase):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.14.7 — elevated privacy for MHP records."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                gender="FEMALE",
                date_of_birth="1997-03-14",
            )
            self.assigned_therapist = User.objects.create_user(
                email="therapist@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.assigned_therapist.roles.add(
                Role.objects.get(name="Clinical Psychologist/Therapist", organization__isnull=True)
            )
            self.other_clinician = User.objects.create_user(
                email="other-clinician@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.other_clinician.roles.add(
                Role.objects.get(name="Nurse", organization__isnull=True)
            )
            self.org_admin = User.objects.create_user(
                email="orgadmin@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            org_admin_role = Role.objects.get(name="Org Admin", organization__isnull=True)
            self.org_admin.roles.add(org_admin_role)

            CareTeamMembership.objects.create(
                organization=self.org,
                patient=self.patient,
                user=self.assigned_therapist,
                role="THERAPIST",
            )
            self.session = PsychotherapySession.objects.create(
                organization=self.org,
                patient=self.patient,
                session_type="INDIVIDUAL",
                therapist=self.assigned_therapist,
                session_notes="Highly sensitive trauma-processing content.",
            )

        self.access_assigned, _ = issue_tokens(self.assigned_therapist)
        self.access_other, _ = issue_tokens(self.other_clinician)
        self.access_org_admin, _ = issue_tokens(self.org_admin)

    def _auth(self, token):
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_assigned_therapist_sees_full_session_notes(self):
        response = self.client.get(
            reverse("psychotherapy-session-detail", args=[self.session.id]),
            **self._auth(self.access_assigned),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("session_notes", response.data)
        self.assertEqual(
            response.data["session_notes"], "Highly sensitive trauma-processing content."
        )

    def test_unrelated_clinician_sees_existence_only(self):
        response = self.client.get(
            reverse("psychotherapy-session-detail", args=[self.session.id]),
            **self._auth(self.access_other),
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("session_notes", response.data)
        self.assertEqual(
            set(response.data.keys()), {"id", "patient", "session_type", "session_date"}
        )

    def test_org_admin_sees_full_session_notes(self):
        response = self.client.get(
            reverse("psychotherapy-session-detail", args=[self.session.id]),
            **self._auth(self.access_org_admin),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("session_notes", response.data)

    def test_clinician_cannot_add_themselves_to_a_care_team(self):
        """Membership opens the full record, so only the Org Admin assigns it."""
        response = self.client.post(
            reverse("care-team-membership-list"),
            {
                "patient": str(self.patient.id),
                "user": str(self.other_clinician.id),
                "role": "THERAPIST",
            },
            format="json",
            **self._auth(self.access_other),
        )
        self.assertEqual(response.status_code, 403)
        with platform_admin_context():
            self.assertFalse(CareTeamMembership.objects.filter(user=self.other_clinician).exists())
        response = self.client.get(
            reverse("psychotherapy-session-detail", args=[self.session.id]),
            **self._auth(self.access_other),
        )
        self.assertNotIn("session_notes", response.data)

    def test_clinician_sees_only_their_own_care_team_memberships(self):
        response = self.client.get(
            reverse("care-team-membership-list"), **self._auth(self.access_other)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"], [])

    def test_org_admin_assigns_a_care_team_member(self):
        response = self.client.post(
            reverse("care-team-membership-list"),
            {
                "patient": str(self.patient.id),
                "user": str(self.other_clinician.id),
                "role": "THERAPIST",
            },
            format="json",
            **self._auth(self.access_org_admin),
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_list_view_also_restricts_per_object(self):
        response = self.client.get(
            reverse("psychotherapy-session-list"), **self._auth(self.access_other)
        )
        self.assertEqual(response.status_code, 200)
        for row in response.data["results"]:
            self.assertNotIn("session_notes", row)

    def test_sessions_are_written_only_by_the_psychotherapy_workflow(self):
        """The v3 session pages are retired: this endpoint is read-only for everyone,
        care team included — sessions are written through care_pathway.therapy."""
        url = reverse("psychotherapy-session-detail", args=[self.session.id])
        for access in (self.access_other, self.access_assigned):
            response = self.client.patch(
                url, {"session_notes": "overwritten"}, format="json", **self._auth(access)
            )
            self.assertEqual(response.status_code, 405)
        created = self.client.post(
            reverse("psychotherapy-session-list"),
            {},
            format="json",
            **self._auth(self.access_assigned),
        )
        self.assertEqual(created.status_code, 405)
        with platform_admin_context():
            self.session.refresh_from_db()
        self.assertEqual(self.session.session_notes, "Highly sensitive trauma-processing content.")

    def test_sessions_cannot_be_deleted(self):
        url = reverse("psychotherapy-session-detail", args=[self.session.id])
        response = self.client.delete(url, **self._auth(self.access_assigned))
        self.assertEqual(response.status_code, 405)


class MhpExtensionsTests(APITestCase):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.14.4-§7.14.6."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Kevin",
                last_name="Otieno",
                gender="MALE",
                date_of_birth="1990-06-01",
            )
            self.case_manager = User.objects.create_user(
                email="casemanager@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Grace",
                last_name="Wanjiru",
            )
            self.supervisor = User.objects.create_user(
                email="supervisor@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Samuel",
                last_name="Kiptoo",
            )
            therapist = Role.objects.get(name="Therapist", organization=None)
            self.case_manager.roles.add(therapist)
            self.supervisor.roles.add(therapist)
        self.access, _ = issue_tokens(self.case_manager)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def test_sud_rehab_plans_and_drug_screens_are_a_read_only_archive(self):
        from .models import SudRehabPlan, UrineDrugScreen

        with platform_admin_context():
            plan = SudRehabPlan.objects.create(organization=self.org, patient=self.patient)
            UrineDrugScreen.objects.create(
                organization=self.org, plan=plan, panel_results={"cannabinoids": "positive"}
            )
        for name, body in (
            ("sud-rehab-plan-list", {"patient": str(self.patient.id)}),
            ("urine-drug-screen-list", {"plan": str(plan.id), "panel_results": {}}),
        ):
            self.assertEqual(
                self.client.post(reverse(name), body, format="json", **self.auth).status_code, 405
            )
        listed = self.client.get(reverse("urine-drug-screen-list"), **self.auth)
        self.assertEqual(listed.status_code, 200)

    def test_supervision_request_lifecycle(self):
        create_response = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Risk escalation review"},
            format="json",
            **self.auth,
        )
        self.assertEqual(create_response.status_code, 201, create_response.data)
        self.assertEqual(create_response.data["patient_name"], "Kevin Otieno")
        self.assertEqual(create_response.data["requested_by_name"], "Grace Wanjiru")
        self.assertEqual(create_response.data["supervisor_name"], "")
        self.assertIsNone(create_response.data["scheduled_for"])
        request_id = create_response.data["id"]

        access_supervisor, _ = issue_tokens(self.supervisor)
        schedule_response = self.client.post(
            reverse("supervision-request-schedule", args=[request_id]),
            {"scheduled_for": "2026-12-01T09:00:00Z"},
            format="json",
            **{"HTTP_AUTHORIZATION": f"Bearer {access_supervisor}"},
        )
        self.assertEqual(schedule_response.status_code, 200)
        self.assertEqual(schedule_response.data["status"], "SCHEDULED")
        self.assertEqual(schedule_response.data["supervisor_name"], "Samuel Kiptoo")
        self.assertEqual(schedule_response.data["scheduled_for"], "2026-12-01T09:00:00Z")

        complete_response = self.client.post(
            reverse("supervision-request-complete", args=[request_id]),
            {"notes": "Reviewed and closed."},
            format="json",
            **{"HTTP_AUTHORIZATION": f"Bearer {access_supervisor}"},
        )
        self.assertEqual(complete_response.status_code, 200)
        self.assertEqual(complete_response.data["status"], "COMPLETED")
        self.assertEqual(complete_response.data["supervisor_name"], "Samuel Kiptoo")
        self.assertIsNotNone(complete_response.data["completed_at"])

    def test_schedule_rejects_an_unparseable_time(self):
        request_id = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Boundaries"},
            format="json",
            **self.auth,
        ).data["id"]
        sup = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.supervisor)[0]}"}
        response = self.client.post(
            reverse("supervision-request-schedule", args=[request_id]),
            {"scheduled_for": "next Tuesday"},
            format="json",
            **sup,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"], "scheduled_for must be an ISO-8601 date and time.")

    def test_supervision_cannot_be_self_taken_or_completed_by_someone_else(self):
        request_id = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Boundaries"},
            format="json",
            **self.auth,
        ).data["id"]
        schedule = reverse("supervision-request-schedule", args=[request_id])
        complete = reverse("supervision-request-complete", args=[request_id])
        self.assertEqual(self.client.post(complete, **self.auth).status_code, 400)  # not scheduled
        self.assertEqual(self.client.post(schedule, **self.auth).status_code, 403)  # own request
        sup = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.supervisor)[0]}"}
        self.assertEqual(self.client.post(schedule, **sup).status_code, 200)
        self.assertEqual(self.client.post(complete, **self.auth).status_code, 403)  # not theirs

    def test_supervision_manager_can_work_their_own_request(self):
        """clinical.supervision.manage is the named exception to self-supervision."""
        with platform_admin_context():
            self.case_manager.roles.add(
                Role.objects.get(name="Clinical Supervisor", organization__isnull=True)
            )
        request_id = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Risk escalation review"},
            format="json",
            **self.auth,
        ).data["id"]
        schedule = reverse("supervision-request-schedule", args=[request_id])
        complete = reverse("supervision-request-complete", args=[request_id])
        self.assertEqual(self.client.post(schedule, **self.auth).status_code, 200)
        self.assertEqual(
            self.client.post(
                complete, {"notes": "Closed."}, format="json", **self.auth
            ).status_code,
            200,
        )

    def test_a_supervision_only_supervisor_works_the_queue_without_the_client_record(self):
        """The standard Supervisor role (2026-12-04): supervision requests only."""
        with platform_admin_context():
            definition = Role.objects.get(organization__isnull=True, system_key="supervisor")
            self.assertEqual(
                set(definition.permissions.values_list("codename", flat=True)),
                {"clinical.supervision.manage", "clinical.risk_alerts.receive"},
            )
            reviewer = User.objects.create_user(
                email="reviewer@org.test",
                organization=self.org,
                is_active=True,
                first_name="Ruth",
                last_name="Chebet",
            )
            reviewer.roles.add(definition)
        request_id = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Boundaries"},
            format="json",
            **self.auth,
        ).data["id"]
        sup = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(reviewer)[0]}"}
        listed = self.client.get(reverse("supervision-request-list"), **sup)
        self.assertEqual(listed.status_code, 200)
        schedule = reverse("supervision-request-schedule", args=[request_id])
        complete = reverse("supervision-request-complete", args=[request_id])
        self.assertEqual(self.client.post(schedule, **sup).status_code, 200)
        self.assertEqual(
            self.client.post(complete, {"notes": "Done."}, format="json", **sup).status_code, 200
        )
        # The client record stays closed to them.
        record = self.client.get(f"/api/v1/care/clients/{self.patient.id}/banner/", **sup)
        self.assertEqual(record.status_code, 403)

    def test_org_admin_can_complete_a_request_someone_else_took(self):
        with platform_admin_context():
            self.case_manager.roles.add(
                Role.objects.get(name="Org Admin", organization__isnull=True)
            )
        request_id = self.client.post(
            reverse("supervision-request-list"),
            {"patient": str(self.patient.id), "topic": "Working with a disclosure"},
            format="json",
            **self.auth,
        ).data["id"]
        schedule = reverse("supervision-request-schedule", args=[request_id])
        complete = reverse("supervision-request-complete", args=[request_id])
        sup = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.supervisor)[0]}"}
        self.assertEqual(self.client.post(schedule, **sup).status_code, 200)
        # The Org Admin raised the request but is not the supervisor who took it.
        self.assertEqual(self.client.post(complete, **self.auth).status_code, 200)

    def test_clinical_review_needs_a_senior_who_is_not_the_requester(self):
        with platform_admin_context():
            self.supervisor.roles.add(Role.objects.get(name="Psychiatrist", organization=None))
        review_id = self.client.post(
            reverse("clinical-review-list"),
            {"patient": str(self.patient.id), "case_summary": "Complex dual diagnosis."},
            format="json",
            **self.auth,
        ).data["id"]
        decide = reverse("clinical-review-decide", args=[review_id])
        body = {"status": "APPROVED", "review_notes": "Agree."}
        self.assertEqual(
            self.client.post(decide, body, format="json", **self.auth).status_code, 403
        )
        sup = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.supervisor)[0]}"}
        self.assertEqual(self.client.post(decide, body, format="json", **sup).status_code, 200)
        again = self.client.post(decide, {"status": "CHANGES_REQUESTED"}, format="json", **sup)
        self.assertEqual(again.status_code, 400)

    def test_mhp_team_roster_reports_caseload_from_care_team_memberships(self):
        with platform_admin_context():
            CareTeamMembership.objects.create(
                organization=self.org,
                patient=self.patient,
                user=self.case_manager,
                role="THERAPIST",
            )
        response = self.client.get(reverse("mhp-team-roster"), **self.auth)
        self.assertEqual(response.status_code, 200)
        emails = {row["email"]: row["caseload_count"] for row in response.data}
        self.assertEqual(emails["casemanager@org.test"], 1)

    def test_urine_drug_screen_restricted_for_non_care_team_and_audit_logged_for_care_team(self):
        """
        docs/09-SECURITY-COMPLIANCE.md §9.3 names UrineDrugScreen explicitly
        alongside PsychotherapySession/SudRehabPlan/BiopsychosocialAssessment
        for the elevated MHP privacy tier; §9.4 requires the *view* itself
        (not just edits) to be audit-logged when full content is returned.
        """
        from apps.sysadmin_audit.models import AuditLogEntry

        from .models import SudRehabPlan, UrineDrugScreen

        with platform_admin_context():
            plan = SudRehabPlan.objects.create(organization=self.org, patient=self.patient)
            screen = UrineDrugScreen.objects.create(
                organization=self.org,
                plan=plan,
                panel_results={"cannabinoids": "positive"},
                collected_by=self.case_manager,
            )
            CareTeamMembership.objects.create(
                organization=self.org,
                patient=self.patient,
                user=self.case_manager,
                role="THERAPIST",
            )

        outsider_response = self.client.get(
            reverse("urine-drug-screen-detail", args=[screen.id]),
            **{"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.supervisor)[0]}"},
        )
        self.assertEqual(outsider_response.status_code, 200)
        self.assertNotIn("panel_results", outsider_response.data)
        self.assertEqual(set(outsider_response.data.keys()), {"id", "plan", "collected_at"})

        with platform_admin_context():
            view_count_before = AuditLogEntry.objects.filter(
                model="mhp_program.urinedrugscreen", action=AuditLogEntry.ACTION_VIEW
            ).count()

        care_team_response = self.client.get(
            reverse("urine-drug-screen-detail", args=[screen.id]), **self.auth
        )
        self.assertEqual(care_team_response.status_code, 200)
        self.assertEqual(care_team_response.data["panel_results"], {"cannabinoids": "positive"})

        with platform_admin_context():
            view_count_after = AuditLogEntry.objects.filter(
                model="mhp_program.urinedrugscreen", action=AuditLogEntry.ACTION_VIEW
            ).count()
        self.assertEqual(view_count_after, view_count_before + 1)


class ClientHistoryIntakeTests(APITestCase):
    """
    BiopsychosocialAssessment's CIF-style intake fields —
    mockups/citramac_clinical_workspace.html "Client History" tab.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-cif", facility_type="MENTAL_HEALTH_MHP"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Mary",
                last_name="Wanjiku",
                gender="FEMALE",
                date_of_birth="1985-03-12",
            )
            self.therapist = User.objects.create_user(
                email="therapist@org-cif.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.therapist.roles.add(
                Role.objects.get(name="Clinical Psychologist/Therapist", organization__isnull=True)
            )
            CareTeamMembership.objects.create(
                organization=self.org,
                patient=self.patient,
                user=self.therapist,
                role="THERAPIST",
            )
        self.access, _ = issue_tokens(self.therapist)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def test_v3_client_history_is_a_read_only_archive(self):
        """The signed v5 intake is the one intake store (guide.md §5): nothing new
        is written to the v3 Client History."""
        response = self.client.post(
            reverse("biopsychosocial-assessment-list"),
            {
                "patient": str(self.patient.id),
                "presenting_problem": "Persistent worry and sleep disturbance.",
                "hpi_onset_date": "2026-02-10",
                "hpi_duration": "6 months",
                "hpi_severity": "Moderate",
                "main_drug_problem": "Alcohol",
                "past_medical_surgical_history": "No significant history.",
                "suicide_risk_level": "LOW",
                "plan_details": "Outpatient CBT referral.",
                "level_of_care": "OUTPATIENT",
                "status": "SUBMITTED",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 405)

    def test_intake_list_is_filterable_by_patient_and_includes_nested_entries(self):
        from .models import BiopsychosocialAssessment, ReviewOfSystemEntry, SubstanceUseEntry

        with platform_admin_context():
            assessment = BiopsychosocialAssessment.objects.create(
                organization=self.org, patient=self.patient, author=self.therapist
            )
            SubstanceUseEntry.objects.create(
                organization=self.org,
                assessment=assessment,
                substance="Alcohol",
                frequency="Weekly",
            )
            ReviewOfSystemEntry.objects.create(
                organization=self.org,
                assessment=assessment,
                category="Neurological System",
                notes="No acute findings.",
            )

        response = self.client.get(
            reverse("biopsychosocial-assessment-list") + f"?patient={self.patient.id}", **self.auth
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        record = response.data["results"][0]
        self.assertEqual(len(record["substance_use_entries"]), 1)
        self.assertEqual(record["substance_use_entries"][0]["substance"], "Alcohol")
        self.assertEqual(len(record["review_of_systems"]), 1)

    def test_unassigned_clinician_sees_only_restricted_intake_fields(self):
        from .models import BiopsychosocialAssessment

        with platform_admin_context():
            BiopsychosocialAssessment.objects.create(
                organization=self.org,
                patient=self.patient,
                author=self.therapist,
                presenting_problem="Sensitive trauma-related content.",
            )
            outsider = User.objects.create_user(
                email="outsider@org-cif.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            outsider.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
        access, _ = issue_tokens(outsider)

        response = self.client.get(
            reverse("biopsychosocial-assessment-list"),
            **{"HTTP_AUTHORIZATION": f"Bearer {access}"},
        )
        self.assertEqual(response.status_code, 200)
        record = response.data["results"][0]
        self.assertNotIn("presenting_problem", record)
        self.assertIn("status", record)

    def test_fhir_action_returns_a_bundle_for_this_intake(self):
        """
        End-to-end HTTP check for the `.fhir` action wired to
        `build_client_history_bundle` — the unit test in
        apps.dha_interop.tests covers the builder function directly, this
        covers the endpoint (the v3 Client History, now a read-only archive).
        """
        from .models import BiopsychosocialAssessment, SubstanceUseEntry

        with platform_admin_context():
            assessment = BiopsychosocialAssessment.objects.create(
                organization=self.org,
                patient=self.patient,
                author=self.therapist,
                presenting_problem="Persistent worry and sleep disturbance.",
                status="SUBMITTED",
            )
            SubstanceUseEntry.objects.create(
                organization=self.org,
                assessment=assessment,
                substance="Alcohol",
                frequency="Weekly",
            )

        response = self.client.get(
            reverse("biopsychosocial-assessment-fhir", args=[assessment.id]), **self.auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["resourceType"], "Bundle")
        resource_types = [e["resource"]["resourceType"] for e in response.data["entry"]]
        self.assertIn("Composition", resource_types)
        self.assertIn("Observation", resource_types)
