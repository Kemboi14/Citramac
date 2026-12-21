from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.tenancy.context import clear_tenant_context, platform_admin_context, set_tenant_context
from apps.tenancy.models import Organization

from .models import Appointment, Attachment, Patient, PatientAddress


class ClientRegistryTests(APITestCase):
    """docs/10-API-SPECIFICATION.md §10.4, docs/07-CLINICAL-MODULES-SPEC.md §7.1."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org_a = Organization.objects.create(
                name="Org A", slug="orga", facility_type="MENTAL_HEALTH_MHP"
            )
            self.org_b = Organization.objects.create(
                name="Org B", slug="orgb", facility_type="MENTAL_HEALTH_MHP"
            )
            self.clinician_a = User.objects.create_user(
                email="clinician-a@orga.test",
                password="Password123!",
                organization=self.org_a,
                is_active=True,
            )
            self.clinician_a.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
            self.clinician_b = User.objects.create_user(
                email="clinician-b@orgb.test",
                password="Password123!",
                organization=self.org_b,
                is_active=True,
            )
            self.clinician_b.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
        self.access_a, _ = issue_tokens(self.clinician_a)
        self.access_b, _ = issue_tokens(self.clinician_b)

    def _auth(self, token):
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_create_patient_auto_scopes_org_and_generates_citramac_number(self):
        response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Faith",
                "last_name": "Mwangi",
                "gender": "FEMALE",
                "date_of_birth": "1997-03-14",
                "uhid_number": "20260245",
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["id"])
        self.assertEqual(patient.organization_id, self.org_a.id)
        self.assertTrue(patient.citramac_number)
        self.assertEqual(patient.registered_by_id, self.clinician_a.id)

    def test_patient_api_creates_structured_addresses_and_keeps_legacy_country_name(self):
        response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Amina",
                "last_name": "Kamau",
                "gender": "FEMALE",
                "date_of_birth": "1997-03-14",
                "addresses": [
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
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(response.data["addresses"]), 2)
        with platform_admin_context():
            patient = Patient.objects.get(pk=response.data["id"])
            self.assertEqual(patient.address_country, "Kenya")
            self.assertEqual(
                PatientAddress.objects.get(
                    patient=patient,
                    purpose=PatientAddress.PURPOSE_POSTAL,
                ).postal_code,
                "00100",
            )
            self.assertEqual(
                PatientAddress.objects.filter(patient=patient, is_current=True).count(),
                2,
            )

    def test_patient_api_legacy_address_write_stays_unverified_and_is_not_backfilled(self):
        created = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Legacy",
                "last_name": "Address",
                "gender": "FEMALE",
                "date_of_birth": "1997-03-14",
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(created.status_code, 201, created.data)
        updated = self.client.patch(
            reverse("patient-detail", args=[created.data["id"]]),
            {"address": "Old free-text address", "county": "County not in list"},
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["address"], "Old free-text address")
        self.assertEqual(updated.data["county"], "County not in list")
        self.assertEqual(updated.data["addresses"], [])
        with platform_admin_context():
            self.assertFalse(PatientAddress.objects.filter(patient_id=created.data["id"]).exists())

    def test_patient_address_api_is_tenant_isolated(self):
        created = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Private",
                "last_name": "Address",
                "gender": "FEMALE",
                "date_of_birth": "1997-03-14",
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
            **self._auth(self.access_b),
        )
        self.assertEqual(created.status_code, 201, created.data)
        response = self.client.get(
            reverse("patient-detail", args=[created.data["id"]]),
            **self._auth(self.access_a),
        )
        self.assertEqual(response.status_code, 404)

    def test_patient_list_is_tenant_isolated(self):
        self.client.post(
            reverse("patient-list"),
            {
                "first_name": "A",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.client.post(
            reverse("patient-list"),
            {
                "first_name": "B",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_b),
        )

        response_a = self.client.get(reverse("patient-list"), **self._auth(self.access_a))
        names_a = {p["first_name"] for p in response_a.data["results"]}
        self.assertEqual(names_a, {"A"})

        response_b = self.client.get(reverse("patient-list"), **self._auth(self.access_b))
        names_b = {p["first_name"] for p in response_b.data["results"]}
        self.assertEqual(names_b, {"B"})

    def test_org_a_cannot_read_org_b_patient_by_id(self):
        create_response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Secret",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_b),
        )
        patient_id = create_response.data["id"]

        response = self.client.get(
            reverse("patient-detail", args=[patient_id]), **self._auth(self.access_a)
        )
        self.assertEqual(response.status_code, 404)

    def test_two_patients_with_blank_citramac_number_can_coexist(self):
        """
        Regression test: `citramac_number` used to be a plain `unique=True`
        field with no exclusion for blanks — since it's `readonly_fields` in
        PatientAdmin, a Patient created directly via /admin/ always gets a
        blank one, so a *second* such admin-created Patient anywhere would
        raise a raw IntegrityError. Fixed with a conditional unique
        constraint (`unique_citramac_number_when_set`) mirroring
        `unique_uhid_per_org`'s existing blank-exclusion pattern.
        """
        with platform_admin_context():
            first = Patient.objects.create(
                organization=self.org_a,
                first_name="First",
                last_name="Blank",
                gender="MALE",
                date_of_birth="1990-01-01",
            )
            second = Patient.objects.create(
                organization=self.org_a,
                first_name="Second",
                last_name="Blank",
                gender="FEMALE",
                date_of_birth="1991-01-01",
            )
        self.assertEqual(first.citramac_number, "")
        self.assertEqual(second.citramac_number, "")

    def test_client_registry_lookup_refuses_honestly_when_hie_not_configured(self):
        create_response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Test",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_a),
        )
        patient_id = create_response.data["id"]

        response = self.client.post(
            reverse("patient-client-registry", args=[patient_id]),
            {"identification_type": "National ID", "identification_number": "12345678"},
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("not configured", response.data["error"]["message"])

    def test_consent_capture_updates_patient_cache_and_writes_history(self):
        """docs/09-SECURITY-COMPLIANCE.md §9.5 — versioned, revocable consent capture."""
        create_response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Test",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_a),
        )
        patient_id = create_response.data["id"]
        from apps.care_pathway.models import ConsentTemplate

        with platform_admin_context():
            ConsentTemplate.objects.create(
                organization=self.org_a,
                consent_type="DATA_SHARING_HIE",
                version="facility-2026-11",
                text="Facility wording for sharing with the national HIE.",
            )

        grant_response = self.client.post(
            reverse("patient-consent", args=[patient_id]),
            {
                "granted": True,
                "consent_text_version": "v1-2026-01",
                "consent_text_snapshot": "I consent to sharing my data via the national HIE.",
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(grant_response.status_code, 201, grant_response.data)
        self.assertTrue(grant_response.data["granted"])
        # The facility's wording is what is recorded, never the browser's copy.
        with platform_admin_context():
            from .models import ConsentRecord

            record = ConsentRecord.objects.get(pk=grant_response.data["id"])
            self.assertEqual(record.consent_text_version, "facility-2026-11")
            self.assertEqual(
                record.consent_text_snapshot, "Facility wording for sharing with the national HIE."
            )

        detail_response = self.client.get(
            reverse("patient-detail", args=[patient_id]), **self._auth(self.access_a)
        )
        self.assertTrue(detail_response.data["consent_data_sharing"])
        self.assertIsNotNone(detail_response.data["consent_captured_at"])

        revoke_response = self.client.post(
            reverse("patient-consent", args=[patient_id]),
            {
                "granted": False,
                "consent_text_version": "v1-2026-01",
                "consent_text_snapshot": "I consent to sharing my data via the national HIE.",
            },
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(revoke_response.status_code, 201, revoke_response.data)

        history_response = self.client.get(
            reverse("patient-consent", args=[patient_id]), **self._auth(self.access_a)
        )
        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(len(history_response.data), 2)  # both grant and revoke kept

        detail_after_revoke = self.client.get(
            reverse("patient-detail", args=[patient_id]), **self._auth(self.access_a)
        )
        self.assertFalse(detail_after_revoke.data["consent_data_sharing"])

    def test_consent_needs_a_decision_and_the_facilitys_wording(self):
        create_response = self.client.post(
            reverse("patient-list"),
            {
                "first_name": "Test",
                "last_name": "Patient",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
            },
            format="json",
            **self._auth(self.access_a),
        )
        patient_id = create_response.data["id"]

        response = self.client.post(
            reverse("patient-consent", args=[patient_id]),
            {},
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "MISSING_FIELDS")
        # Wording supplied by the browser is not enough: none is configured here.
        no_wording = self.client.post(
            reverse("patient-consent", args=[patient_id]),
            {"granted": True, "consent_text_version": "v1", "consent_text_snapshot": "Typed"},
            format="json",
            **self._auth(self.access_a),
        )
        self.assertEqual(no_wording.status_code, 409)
        self.assertEqual(no_wording.data["error"]["code"], "NO_WORDING")


class RightToErasureTests(APITestCase):
    """docs/09-SECURITY-COMPLIANCE.md §9.5 — Right-to-Erasure request workflow."""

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
                national_id="12345678",
                gender="FEMALE",
                date_of_birth="1997-03-14",
            )
            self.records_officer = User.objects.create_user(
                email="records@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.records_officer.roles.add(
                Role.objects.get(name="Records Officer", organization__isnull=True)
            )
            self.org_admin = User.objects.create_user(
                email="orgadmin@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.org_admin.roles.add(Role.objects.get(name="Org Admin", organization__isnull=True))
            self.auditor = User.objects.create_user(
                email="auditor@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.auditor.roles.add(Role.objects.get(name="Auditor", organization__isnull=True))
        self.records_officer_auth = self._auth(self.records_officer)
        self.org_admin_auth = self._auth(self.org_admin)
        self.auditor_auth = self._auth(self.auditor)

    def _auth(self, user):
        access, _ = issue_tokens(user)
        return {"HTTP_AUTHORIZATION": f"Bearer {access}"}

    def _create_request(self):
        response = self.client.post(
            reverse("erasure-request-list"),
            {"patient": str(self.patient.id), "reason": "Patient requested erasure."},
            format="json",
            **self.records_officer_auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def test_execute_requires_both_sign_offs(self):
        request_id = self._create_request()
        response = self.client.post(
            reverse("erasure-request-execute", args=[request_id]), **self.org_admin_auth
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "APPROVALS_INCOMPLETE")

    def _approve_both(self, request_id):
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )

    def test_approved_request_cannot_be_pointed_at_another_client(self):
        with platform_admin_context():
            other = Patient.objects.create(
                organization=self.org,
                first_name="Grace",
                last_name="Otieno",
                gender="FEMALE",
                date_of_birth="1990-01-01",
            )
        request_id = self._create_request()
        self._approve_both(request_id)
        response = self.client.patch(
            reverse("erasure-request-detail", args=[request_id]),
            {"patient": str(other.id)},
            format="json",
            **self.records_officer_auth,
        )
        self.assertEqual(response.status_code, 400)
        with platform_admin_context():
            other.refresh_from_db()
            self.assertEqual(other.first_name, "Grace")

    def test_only_admin_or_auditor_executes_and_only_once(self):
        request_id = self._create_request()
        self._approve_both(request_id)
        url = reverse("erasure-request-execute", args=[request_id])
        self.assertEqual(self.client.post(url, **self.records_officer_auth).status_code, 403)
        self.assertEqual(self.client.post(url, **self.org_admin_auth).status_code, 200)
        self.assertEqual(self.client.post(url, **self.org_admin_auth).status_code, 400)

    def test_one_person_cannot_give_both_sign_offs(self):
        with platform_admin_context():
            self.org_admin.roles.add(Role.objects.get(name="Auditor", organization__isnull=True))
        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        response = self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]),
            **self.org_admin_auth,
        )
        self.assertEqual(response.status_code, 403)

    def test_only_org_admin_can_approve_as_org_admin(self):
        request_id = self._create_request()
        response = self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]),
            **self.records_officer_auth,
        )
        self.assertEqual(response.status_code, 403)

    def test_only_auditor_can_approve_as_compliance_officer(self):
        request_id = self._create_request()
        response = self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]),
            **self.records_officer_auth,
        )
        self.assertEqual(response.status_code, 403)

    def test_execute_anonymizes_patient_without_leaking_pii_into_generic_audit_diff(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )

        response = self.client.post(
            reverse("erasure-request-execute", args=[request_id]), **self.org_admin_auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "COMPLETED")

        with platform_admin_context():
            self.patient.refresh_from_db()
        self.assertEqual(self.patient.first_name, "[ERASED]")
        self.assertEqual(self.patient.national_id, "")

        with platform_admin_context():
            erasure_entries = AuditLogEntry.objects.filter(
                model="client_registry.patient",
                object_id=str(self.patient.id),
                action=AuditLogEntry.ACTION_ERASURE,
            )
            self.assertEqual(erasure_entries.count(), 1)
            # The generic write-signal UPDATE entry must NOT exist for this
            # change (it would have captured the pre-erasure PII in its
            # field_diff) — execute_erasure() uses .update(), not .save(),
            # specifically to avoid that signal firing.
            update_entries_with_this_change = AuditLogEntry.objects.filter(
                model="client_registry.patient",
                object_id=str(self.patient.id),
                action=AuditLogEntry.ACTION_UPDATE,
                field_diff__first_name__new="[ERASED]",
            )
            self.assertEqual(update_entries_with_this_change.count(), 0)

    def test_recent_encounter_blocks_execution_with_retention_conflict(self):
        from apps.clinical_encounter.models import Encounter

        with platform_admin_context():
            Encounter.objects.create(
                organization=self.org, patient=self.patient, opened_at=timezone.now()
            )

        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )

        response = self.client.post(
            reverse("erasure-request-execute", args=[request_id]), **self.org_admin_auth
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "RETENTION_CONFLICT")
        self.assertIn("statutory minimum retention", response.data["retention_conflict_detail"])

        with platform_admin_context():
            self.patient.refresh_from_db()
        self.assertEqual(self.patient.first_name, "Faith")  # not erased

    def test_compliance_officer_can_override_retention_conflict(self):
        from apps.clinical_encounter.models import Encounter

        with platform_admin_context():
            Encounter.objects.create(
                organization=self.org, patient=self.patient, opened_at=timezone.now()
            )

        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )

        response = self.client.post(
            reverse("erasure-request-execute", args=[request_id]),
            {"override_retention_conflict": True},
            format="json",
            **self.auditor_auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "COMPLETED")

    def test_non_compliance_officer_cannot_override_retention_conflict(self):
        from apps.clinical_encounter.models import Encounter

        with platform_admin_context():
            Encounter.objects.create(
                organization=self.org, patient=self.patient, opened_at=timezone.now()
            )

        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )

        response = self.client.post(
            reverse("erasure-request-execute", args=[request_id]),
            {"override_retention_conflict": True},
            format="json",
            **self.org_admin_auth,
        )
        self.assertEqual(response.status_code, 403)


class ErasureCoverageTests(APITestCase):
    """The PII erasure removes, beyond the Patient's own name/ID fields."""

    # Same fixture as RightToErasureTests, without re-running its tests.
    setUp = RightToErasureTests.setUp
    _auth = RightToErasureTests._auth
    _create_request = RightToErasureTests._create_request

    def _approve_and_execute(self, **payload):
        request_id = self._create_request()
        self.client.post(
            reverse("erasure-request-approve-org-admin", args=[request_id]), **self.org_admin_auth
        )
        self.client.post(
            reverse("erasure-request-approve-compliance", args=[request_id]), **self.auditor_auth
        )
        return self.client.post(
            reverse("erasure-request-execute", args=[request_id]),
            payload,
            format="json",
            **self.auditor_auth,
        )

    def test_related_identifying_data_is_erased_too(self):
        from apps.client_registry.models import EmergencyContact, InsuranceCoverage

        with platform_admin_context():
            EmergencyContact.objects.create(
                organization=self.org, patient=self.patient, name="Mama Faith", phone="0711111111"
            )
            InsuranceCoverage.objects.create(
                organization=self.org,
                patient=self.patient,
                scheme_type="PRIVATE",
                policy_number="POL-998877",
            )
        response = self._approve_and_execute()
        self.assertEqual(response.data["status"], "COMPLETED", response.data)
        with platform_admin_context():
            self.patient.refresh_from_db()
            contact = EmergencyContact.objects.get(patient=self.patient)
            coverage = InsuranceCoverage.objects.get(patient=self.patient)
        self.assertEqual(str(self.patient.date_of_birth), "1997-01-01")
        self.assertEqual(contact.name, "[ERASED]")
        self.assertEqual(contact.phone, "")
        self.assertEqual(coverage.policy_number, "")

    def test_legal_hold_is_a_conflict(self):
        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(
                legal_hold=True, legal_hold_reason="Court order"
            )
            self.patient.refresh_from_db()
        response = self._approve_and_execute()
        self.assertEqual(response.data["status"], "RETENTION_CONFLICT")
        self.assertIn("legal hold", response.data["retention_conflict_detail"])

    def test_mental_health_activity_counts_towards_the_statutory_minimum(self):
        from apps.mhp_program.models import PsychotherapySession

        with platform_admin_context():
            PsychotherapySession.objects.create(
                organization=self.org, patient=self.patient, session_type="INDIVIDUAL"
            )
        response = self._approve_and_execute()
        self.assertEqual(response.data["status"], "RETENTION_CONFLICT")


class AttachmentAppointmentDashboardTests(APITestCase):
    """Document manager, appointments calendar, and dashboard summary aggregates."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-history", facility_type="MENTAL_HEALTH_MHP"
            )
            self.clinician = User.objects.create_user(
                email="clinician@org-history.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.clinician.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Grace",
                last_name="Njeri",
                gender="FEMALE",
                date_of_birth="1989-06-14",
            )
        self.access, _ = issue_tokens(self.clinician)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def test_attachment_create_requires_patient_and_defaults_category(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile("consent.pdf", b"%PDF-1.4 test", content_type="application/pdf")
        response = self.client.post(
            reverse("attachment-list"),
            {
                "patient": str(self.patient.id),
                "file": upload,
                "classification": "CURRENT",
                "category": "CONSENT",
            },
            format="multipart",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["category"], "CONSENT")
        self.assertEqual(response.data["doc_status"], "ACTIVE")

    def test_attachment_can_link_to_an_admission_and_be_filtered_by_it(self):
        """
        drifting-baking-falcon.md — Admission's "Attachments & handover"
        section links a document to a specific admission, not just the
        patient. Real end-to-end check of the field + `?admission=` filter.
        """
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.ipd_ward.models import Admission, Bed, Ward

        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Female Ward")
            bed = Bed.objects.create(organization=self.org, ward=ward, bed_number="FW-01")
            admission = Admission.objects.create(
                organization=self.org,
                patient=self.patient,
                bed=bed,
                admitted_by=self.clinician,
                admission_type="VOLUNTARY",
            )

        upload = SimpleUploadedFile(
            "handover.pdf", b"%PDF-1.4 test", content_type="application/pdf"
        )
        response = self.client.post(
            reverse("attachment-list"),
            {
                "patient": str(self.patient.id),
                "admission": str(admission.id),
                "file": upload,
                "classification": "CURRENT",
                "category": "CLINICAL",
            },
            format="multipart",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(str(response.data["admission"]), str(admission.id))

        filtered = self.client.get(
            reverse("attachment-list") + f"?admission={admission.id}", **self.auth
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data["count"], 1)

    def test_attachment_rejects_an_admission_belonging_to_a_different_patient(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.ipd_ward.models import Admission, Bed, Ward

        with platform_admin_context():
            other_patient = Patient.objects.create(
                organization=self.org,
                first_name="Other",
                last_name="Patient",
                gender="MALE",
                date_of_birth="1990-01-01",
                # Plain `unique=True` (no conditional exclusion for blank
                # like `uhid_number` has) — a second same-org patient with
                # the default blank citramac_number collides with `self.patient`.
                citramac_number="TESTNUM-OTHER",
            )
            ward = Ward.objects.create(organization=self.org, name="Male Ward")
            bed = Bed.objects.create(organization=self.org, ward=ward, bed_number="MW-01")
            admission = Admission.objects.create(
                organization=self.org,
                patient=other_patient,
                bed=bed,
                admitted_by=self.clinician,
                admission_type="VOLUNTARY",
            )

        upload = SimpleUploadedFile(
            "mismatch.pdf", b"%PDF-1.4 test", content_type="application/pdf"
        )
        response = self.client.post(
            reverse("attachment-list"),
            {
                "patient": str(self.patient.id),
                "admission": str(admission.id),
                "file": upload,
                "classification": "CURRENT",
                "category": "CLINICAL",
            },
            format="multipart",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("admission", response.data)

    def test_attachment_rejects_a_file_over_the_upload_ceiling(self):
        """Attachment uploads were previously unbounded — now capped at UPLOAD_MAX_SIZE_BYTES."""
        from django.conf import settings
        from django.core.files.uploadedfile import SimpleUploadedFile

        oversized = SimpleUploadedFile(
            "scan.pdf", b"x" * (settings.UPLOAD_MAX_SIZE_BYTES + 1), content_type="application/pdf"
        )
        response = self.client.post(
            reverse("attachment-list"),
            {
                "patient": str(self.patient.id),
                "file": oversized,
                "classification": "CURRENT",
                "category": "CONSENT",
            },
            format="multipart",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)

    def test_attachment_insights_aggregates_by_category(self):
        with platform_admin_context():
            Attachment.objects.create(
                organization=self.org,
                patient=self.patient,
                file="attachments/2026/09/a.pdf",
                classification="CURRENT",
                category="LAB_RESULT",
            )
            Attachment.objects.create(
                organization=self.org,
                patient=self.patient,
                file="attachments/2026/09/b.pdf",
                classification="CURRENT",
                category="LAB_RESULT",
                is_favorite=True,
            )
        response = self.client.get(reverse("attachment-insights"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(response.data["by_category"]["LAB_RESULT"], 2)
        self.assertEqual(response.data["favourites"], 1)

    def test_appointment_list_filters_by_date_range(self):
        with platform_admin_context():
            Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for="2026-06-06T10:00:00Z",
                appointment_type="Individual therapy session",
            )
            Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for="2026-06-20T09:30:00Z",
                appointment_type="Psychiatric review",
            )
        response = self.client.get(
            reverse("appointment-list") + "?from=2026-06-06&to=2026-06-06", **self.auth
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(
            response.data["results"][0]["appointment_type"], "Individual therapy session"
        )

    def _agree_to_email(self):
        from apps.care_pathway.models import ConsentTemplate

        from .consent import capture_appointment_consent

        ConsentTemplate.objects.create(
            organization=self.org,
            consent_type="APPOINTMENT_MESSAGES",
            version="1",
            text="Facility wording for appointment messages.",
        )
        capture_appointment_consent(self.patient, None, {"email": "YES"})

    def test_send_appointment_reminders_emails_patients_in_the_window(self):
        from django.test import override_settings

        from apps.notifications.models import NotificationDelivery

        from .tasks import send_appointment_reminders

        with platform_admin_context():
            self.patient.contact_email = "grace@example.com"
            self.patient.save(update_fields=["contact_email"])
            self._agree_to_email()
            due_soon = Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=2),
                appointment_type="Psychiatric review",
                status="SCHEDULED",
            )
            too_far_out = Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=48),
                appointment_type="Follow-up",
                status="SCHEDULED",
            )
            Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=1),
                appointment_type="Group therapy",
                status="SCHEDULED",
                reminder_sent_at=timezone.now(),
            )
            cancelled = Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=1),
                appointment_type="Cancelled slot",
                status="CANCELLED",
            )

        with override_settings(APPOINTMENT_REMINDER_HOURS_BEFORE=24):
            sent = send_appointment_reminders()

        self.assertEqual(sent, 1)
        with platform_admin_context():
            delivery = NotificationDelivery.objects.get(
                dedupe_key__startswith=f"appointment:{due_soon.pk}:REMINDER"
            )
            self.assertEqual(delivery.address, "grace@example.com")
            # Discreet: no appointment type in the message.
            self.assertNotIn("Psychiatric", delivery.body_text)
            due_soon.refresh_from_db()
            too_far_out.refresh_from_db()
            cancelled.refresh_from_db()
        self.assertIsNotNone(due_soon.reminder_sent_at)
        self.assertIsNone(too_far_out.reminder_sent_at)
        self.assertIsNone(cancelled.reminder_sent_at)

    def test_send_appointment_reminders_sends_nothing_without_consent(self):
        from apps.notifications.models import NotificationDelivery

        from .tasks import send_appointment_reminders

        with platform_admin_context():
            self.patient.contact_email = "grace@example.com"
            self.patient.contact_phone = "+254700000001"
            self.patient.save(update_fields=["contact_email", "contact_phone"])
            Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=2),
                appointment_type="Psychiatric review",
                status="SCHEDULED",
            )

        sent = send_appointment_reminders()

        self.assertEqual(sent, 0)
        with platform_admin_context():
            self.assertFalse(NotificationDelivery.objects.exists())

    def test_rescheduling_an_appointment_resets_its_reminder(self):
        with platform_admin_context():
            self.patient.contact_email = "grace@example.com"
            self.patient.save(update_fields=["contact_email"])
            appointment = Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=2),
                appointment_type="Psychiatric review",
                status="SCHEDULED",
                reminder_sent_at=timezone.now(),
            )
        new_time = (timezone.now() + timezone.timedelta(days=3)).isoformat()

        response = self.client.patch(
            reverse("appointment-detail", args=[appointment.id]),
            {"scheduled_for": new_time},
            **self.auth,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["reminder_sent_at"])

    def test_updating_an_appointment_without_moving_it_keeps_its_reminder(self):
        with platform_admin_context():
            self.patient.contact_email = "grace@example.com"
            self.patient.save(update_fields=["contact_email"])
            appointment = Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now() + timezone.timedelta(hours=2),
                appointment_type="Psychiatric review",
                status="SCHEDULED",
                reminder_sent_at=timezone.now(),
            )

        response = self.client.patch(
            reverse("appointment-detail", args=[appointment.id]),
            {"notes": "Patient requested a reminder call too."},
            **self.auth,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.data["reminder_sent_at"])

    def test_dashboard_summary_returns_real_counts(self):
        with platform_admin_context():
            Appointment.objects.create(
                organization=self.org,
                patient=self.patient,
                scheduled_for=timezone.now(),
                appointment_type="Follow-up",
            )
        response = self.client.get(reverse("clinical-dashboard-summary"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["registered_clients"], 1)
        self.assertEqual(response.data["appointments_today"], 1)
        self.assertEqual(response.data["active_admissions"], 0)

    def test_dashboard_summary_includes_ward_occupancy_and_honest_fhir_status(self):
        """
        drifting-baking-falcon.md Phase 2 item 3 — bed/ward occupancy and an
        honest (never-fabricated) FHIR transmission status.
        """
        from apps.dha_interop.models import FhirResourceCache
        from apps.ipd_ward.models import Bed, Ward

        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Female Ward")
            Bed.objects.create(
                organization=self.org, ward=ward, bed_number="FW-01", status="OCCUPIED"
            )
            Bed.objects.create(
                organization=self.org, ward=ward, bed_number="FW-02", status="AVAILABLE"
            )

        response = self.client.get(reverse("clinical-dashboard-summary"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["beds_total"], 2)
        self.assertEqual(response.data["beds_occupied"], 1)
        self.assertEqual(
            response.data["ward_occupancy"],
            [{"ward": "Female Ward", "occupied": 1, "total": 2}],
        )
        # No transmissions recorded yet for this org — must say so honestly,
        # never fabricate a "healthy, synced N minutes ago" status.
        self.assertEqual(response.data["fhir_status"]["configured"], False)

        with platform_admin_context():
            FhirResourceCache.objects.create(
                organization_id=self.org.id,
                resource_type="Bundle",
                direction="OUTBOUND",
                fhir_json={},
                status="SENT",
            )
        response = self.client.get(reverse("clinical-dashboard-summary"), **self.auth)
        self.assertTrue(response.data["fhir_status"]["configured"])
        self.assertEqual(response.data["fhir_status"]["status"], "SENT")


class CaseloadTests(APITestCase):
    """docs/15-CLINICAL-WORKSPACE-V3.md §1.12 — My Caseload (mapping M9)."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-caseload", facility_type="MENTAL_HEALTH_MHP"
            )
            self.clinician = User.objects.create_user(
                email="clinician@org-caseload.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.clinician.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
            self.colleague = User.objects.create_user(
                email="colleague@org-caseload.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.colleague.roles.add(Role.objects.get(name="Nurse", organization__isnull=True))
        self.access, _ = issue_tokens(self.clinician)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def _patient(self, first_name, **extra):
        with platform_admin_context():
            return Patient.objects.create(
                organization=self.org,
                first_name=first_name,
                last_name="Test",
                gender="FEMALE",
                date_of_birth="1990-01-01",
                **extra,
            )

    def test_caseload_lists_only_clients_assigned_to_the_user(self):
        from apps.mhp_program.models import CareTeamMembership

        mine_as_doctor = self._patient("Doctor", doctor=self.clinician)
        mine_via_team = self._patient("Team")
        self._patient("Colleague", doctor=self.colleague)
        self._patient("Archived", doctor=self.clinician, archived_at=timezone.now())
        with platform_admin_context():
            CareTeamMembership.objects.create(
                organization=self.org, patient=mine_via_team, user=self.clinician, role="THERAPIST"
            )

        response = self.client.get(reverse("clinical-caseload"), **self.auth)

        self.assertEqual(response.status_code, 200)
        ids = {row["id"] for row in response.data["results"]}
        self.assertEqual(ids, {str(mine_as_doctor.id), str(mine_via_team.id)})

    def test_caseload_row_reports_bed_diagnosis_and_next_appointment(self):
        from apps.clinical_encounter.models import DiagnosisCode, Encounter
        from apps.dha_interop.models import IcdCodeIndex
        from apps.ipd_ward.models import Admission, Bed, Ward

        patient = self._patient("Inpatient", doctor=self.clinician)
        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Ward A")
            bed = Bed.objects.create(
                organization=self.org, ward=ward, bed_number="12", status="OCCUPIED"
            )
            Admission.objects.create(
                organization=self.org, patient=patient, bed=bed, admission_type="VOLUNTARY"
            )
            encounter = Encounter.objects.create(organization=self.org, patient=patient)
            icd = IcdCodeIndex.objects.create(code="TEST-1", description="Test condition")
            DiagnosisCode.objects.create(
                organization=self.org, encounter=encounter, icd11_code=icd, is_primary=True
            )
            Appointment.objects.create(
                organization=self.org,
                patient=patient,
                scheduled_for=timezone.now() + timedelta(days=2),
                appointment_type="Medication review",
            )

        response = self.client.get(reverse("clinical-caseload"), **self.auth)

        row = response.data["results"][0]
        self.assertEqual(row["care_setting"], "INPATIENT")
        self.assertEqual((row["ward"], row["bed"]), ("Ward A", "12"))
        self.assertEqual(row["diagnosis"], {"code": "TEST-1", "description": "Test condition"})
        self.assertEqual(row["next_appointment"]["appointment_type"], "Medication review")

    def test_client_registry_rows_combine_current_care_and_allergy_data(self):
        from apps.client_registry.models import AllergyRecord
        from apps.ipd_ward.models import Admission, Bed, Ward

        patient = self._patient("Amina", doctor=self.clinician, allergy_status="ACTIVE_ALLERGIES")
        with platform_admin_context():
            ward = Ward.objects.create(organization=self.org, name="Ward A")
            bed = Bed.objects.create(
                organization=self.org, ward=ward, bed_number="12", status="OCCUPIED"
            )
            Admission.objects.create(
                organization=self.org,
                patient=patient,
                bed=bed,
                consultant=self.clinician,
                clinical_priority="ORANGE",
            )
            AllergyRecord.objects.create(
                organization=self.org,
                patient=patient,
                substance="Penicillin",
                allergy_type="ALLERGY",
                clinical_status="ACTIVE",
                verification_status="CONFIRMED",
            )

        response = self.client.get(reverse("patient-registry"), **self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        self.assertEqual(row["name"], "Amina Test")
        self.assertEqual(row["setting"], "INPATIENT")
        self.assertEqual(row["priority"], "ORANGE")
        self.assertEqual(row["status"], "Admitted")
        self.assertEqual(row["allergies"], ["Penicillin"])
        self.assertEqual(row["responsible_team"], "clinician@org-caseload.test · Ward A team")

    def test_client_registry_lists_newest_first_on_request_and_searches(self):
        with platform_admin_context():
            older = Patient.objects.create(
                organization=self.org,
                first_name="Baraka",
                last_name="Achieng",
                gender="MALE",
                date_of_birth="1990-01-01",
                registered_at=timezone.now() - timedelta(days=3),
            )
            newest = Patient.objects.create(
                organization=self.org,
                first_name="Wanjiru",
                last_name="Zuma",
                gender="FEMALE",
                date_of_birth="1990-01-01",
            )
        by_name = self.client.get(reverse("patient-registry"), **self.auth).data["results"]
        self.assertEqual([r["id"] for r in by_name], [str(older.pk), str(newest.pk)])
        recent = self.client.get(reverse("patient-registry") + "?sort=recent", **self.auth)
        self.assertEqual([r["id"] for r in recent.data["results"]], [str(newest.pk), str(older.pk)])
        found = self.client.get(reverse("patient-registry") + "?q=wanj", **self.auth).data
        self.assertEqual([r["id"] for r in found["results"]], [str(newest.pk)])

    def test_client_registry_shows_a_due_recheck_as_the_triage_queue_does(self):
        from apps.care_pathway.models import EpisodeOfCare, TriageEncounter
        from apps.clinical_encounter.models import Encounter

        patient = self._patient("Recheck", doctor=self.clinician)
        now = timezone.now()
        with platform_admin_context():
            episode = EpisodeOfCare.objects.create(
                organization=self.org, patient=patient, status="active", period_start=now
            )
            encounter = Encounter.objects.create(
                organization=self.org, patient=patient, episode=episode
            )
            TriageEncounter.objects.create(
                organization=self.org,
                patient=patient,
                episode=episode,
                encounter=encounter,
                client_request_id=str(encounter.id),
                due_at=now - timedelta(hours=2),
                status=TriageEncounter.STATUS_COMPLETED,
                priority="YELLOW",
                triage_version=1,
                last_triaged_at=now - timedelta(hours=2),
                next_recheck_at=now - timedelta(minutes=5),
            )

        response = self.client.get(reverse("patient-registry"), **self.auth)
        self.assertEqual(response.data["results"][0]["status"], "Re-check due")

        queue = self.client.get(
            reverse("patient-registry"), {"category": "awaiting-triage"}, **self.auth
        )
        self.assertEqual([row["name"] for row in queue.data["results"]], ["Recheck Test"])

    def test_client_record_triage_opens_the_visit_the_dashboard_opens(self):
        from apps.care_pathway.models import EpisodeOfCare, TriageEncounter
        from apps.clinical_encounter.models import Encounter

        patient = self._patient("Queued", doctor=self.clinician)
        now = timezone.now()
        with platform_admin_context():
            episode = EpisodeOfCare.objects.create(
                organization=self.org, patient=patient, status="active", period_start=now
            )

            def visit(**fields):
                encounter = Encounter.objects.create(
                    organization=self.org, patient=patient, episode=episode
                )
                return TriageEncounter.objects.create(
                    organization=self.org,
                    patient=patient,
                    episode=episode,
                    encounter=encounter,
                    client_request_id=str(encounter.id),
                    **fields,
                )

            # Waiting in the triage queue (a re-check due), then a later visit
            # that is already completed and not due.
            queued = visit(
                arrival_at=now - timedelta(hours=3),
                due_at=now - timedelta(hours=3),
                status=TriageEncounter.STATUS_COMPLETED,
                triage_version=1,
                last_triaged_at=now - timedelta(hours=3),
                next_recheck_at=now - timedelta(minutes=5),
            )
            visit(
                arrival_at=now - timedelta(hours=1),
                due_at=now - timedelta(hours=1),
                status=TriageEncounter.STATUS_COMPLETED,
                triage_version=1,
                last_triaged_at=now - timedelta(hours=1),
            )

        dashboard = self.client.get(reverse("care-dashboard"), **self.auth).data
        (arrival,) = [r for r in dashboard["triage_arrivals"] if r["patient_id"] == str(patient.pk)]
        self.assertEqual(arrival["id"], str(queued.pk))
        # The client record's Triage tab opens the same visit.
        banner = self.client.get(reverse("care-client-banner", args=[patient.pk]), **self.auth)
        self.assertEqual(banner.data["latest_triage_encounter_id"], str(queued.pk))


class IdentifiedPatientValidationTests(APITestCase):
    """Names became optional for the unidentified/unknown tiers (docs/15 §1.4);
    the plain patients endpoint must still require them for identified clients."""

    setUp = CaseloadTests.setUp

    def test_identified_client_needs_name_sex_and_date_of_birth(self):
        response = self.client.post(reverse("patient-list"), {}, format="json", **self.auth)
        self.assertEqual(response.status_code, 400)

    def test_unknown_identity_client_can_be_created_without_them(self):
        response = self.client.post(
            reverse("patient-list"), {"identity_status": "UNKNOWN"}, format="json", **self.auth
        )
        self.assertEqual(response.status_code, 201)

    def test_unknown_identity_client_gets_a_temporary_number(self):
        response = self.client.post(
            reverse("patient-list"), {"identity_status": "UNKNOWN"}, format="json", **self.auth
        )
        self.assertRegex(response.data["citramac_number"], r"^CIT-ER-\d{6}$")

    def test_social_details_take_the_served_codes_not_a_boolean(self):
        client = {
            "first_name": "Amina",
            "last_name": "Kamau",
            "gender": "NOT_SAID",
            "date_of_birth": "1990-01-01",
            "marital_status": "PARTNERED",
            "employment_status": "UNABLE_TO_WORK",
        }
        created = self.client.post(
            reverse("patient-list"),
            {**client, "living_with_disability": "YES", "disability_details": "Low vision"},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["living_with_disability"], "YES")
        self.assertEqual(created.data["disability_details"], "Low vision")
        boolean = self.client.post(
            reverse("patient-list"),
            {**client, "living_with_disability": True},
            format="json",
            **self.auth,
        )
        self.assertEqual(boolean.status_code, 400)
        self.assertIn("living_with_disability", boolean.data)


class TemporaryNumberTests(APITestCase):
    """CIT-ER temporary numbers (registration v4); ER- numbers issued earlier
    are kept unchanged and still read as temporary."""

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org T", slug="orgt", facility_type="MENTAL_HEALTH_MHP"
            )

    def test_new_temporary_numbers_are_a_running_six_digit_series(self):
        from .identity import generate_citramac_number

        with platform_admin_context():
            first = generate_citramac_number(self.org, temporary=True)
            second = generate_citramac_number(self.org, temporary=True)
            permanent = generate_citramac_number(self.org)
        self.assertRegex(first, r"^CIT-ER-\d{6}$")
        self.assertEqual(int(second[-6:]), int(first[-6:]) + 1)
        self.assertFalse(permanent.startswith(("CIT-ER-", "ER-")))

    def test_permanent_number_skips_another_orgs_number_with_the_same_prefix(self):
        """Live 500, 2026-10-27: two slugs sharing their first four letters
        share a prefix, and RLS hid the other organisation's -001."""
        from .identity import generate_citramac_number

        with platform_admin_context():
            twin = Organization.objects.create(
                name="Org T Two", slug="orgt-two", facility_type="MENTAL_HEALTH_MHP"
            )
            taken = generate_citramac_number(twin)
            Patient.objects.create(
                organization=twin, first_name="A", last_name="B", citramac_number=taken
            )
        set_tenant_context(organization_id=self.org.id)
        number = generate_citramac_number(self.org)
        self.assertEqual(number.rsplit("-", 1)[0], taken.rsplit("-", 1)[0])
        self.assertNotEqual(number, taken)

    def test_old_and_new_prefixes_are_both_temporary(self):
        from .identity import is_temporary_number

        self.assertTrue(is_temporary_number("ER-202610ORGT-003"))
        self.assertTrue(is_temporary_number("CIT-ER-000001"))
        self.assertFalse(is_temporary_number("202610ORGT-003"))
        self.assertFalse(is_temporary_number(""))

    def test_an_existing_er_number_keeps_its_value_and_its_temporary_slice(self):
        from .identity import sync_identifiers
        from .models import PatientIdentifier

        with platform_admin_context():
            old = Patient.objects.create(
                organization=self.org,
                identity_status="UNKNOWN",
                citramac_number="ER-202609ORGT-001",
            )
            new = Patient.objects.create(
                organization=self.org, identity_status="UNKNOWN", citramac_number="CIT-ER-000042"
            )
            for patient in (old, new):
                sync_identifiers(patient)
            kinds = dict(
                PatientIdentifier.objects.filter(patient__in=[old, new]).values_list(
                    "value", "kind"
                )
            )
            old.refresh_from_db()
        self.assertEqual(old.citramac_number, "ER-202609ORGT-001")
        self.assertEqual(kinds, {"ER-202609ORGT-001": "TEMPORARY", "CIT-ER-000042": "TEMPORARY"})

    def test_unknown_display_name_shows_the_temporary_number(self):
        patient = Patient(identity_status="UNKNOWN", citramac_number="CIT-ER-000007")
        self.assertEqual(patient.get_full_name(), "UNKNOWN CLIENT — CIT-ER-000007")


class RegistrationSocialMigrationTests(APITestCase):
    """Migration 0022's column conversions, run against the live database so
    the exact SQL expressions are what is tested."""

    def migration(self):
        import importlib

        return importlib.import_module(
            "apps.client_registry.migrations.0022_registration_social_emergency"
        )

    def test_disability_boolean_becomes_a_code(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT {self.migration().DISABILITY_USING} FROM (VALUES (true), (false), "
                "(NULL::boolean)) AS t(living_with_disability)"
            )
            self.assertEqual([row[0] for row in cursor.fetchall()], ["YES", "NO", ""])

    def test_free_text_employment_maps_to_codes_and_unknown_text_is_kept(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT {self.migration().EMPLOYMENT_USING} FROM (VALUES ('Employed'), "
                "('Self-employed'), ('Student'), ('Other'), ('')) AS t(employment_status)"
            )
            self.assertEqual(
                [row[0] for row in cursor.fetchall()],
                ["EMPLOYED", "SELF_EMPLOYED", "STUDENT", "Other", ""],
            )

    def test_column_is_now_coded(self):
        field = Patient._meta.get_field("living_with_disability")
        self.assertEqual(field.get_internal_type(), "CharField")
        self.assertEqual(
            [code for code, _ in field.choices], ["NO", "YES", "NOT_SAID", "NOT_KNOWN"]
        )


class AppointmentLinkTests(APITestCase):
    """Opening an appointment goes to where its work is done (serializers.appointment_link)."""

    def link(self, **fields):
        from types import SimpleNamespace

        from .serializers import appointment_link

        base = {
            "patient_id": "p1",
            "care_plan_activity": None,
            "reason": "",
            "origin": "MANUAL",
            "appointment_type": "",
        }
        return appointment_link(SimpleNamespace(**{**base, **fields}))

    def test_each_kind_of_appointment_opens_its_own_screen(self):
        from types import SimpleNamespace

        record = "/clinical/clients/p1"
        action = SimpleNamespace(action_key="psych_review")
        self.assertEqual(
            self.link(care_plan_activity=action, origin="CARE_PLAN", reason="CARE_PLAN_SESSION"),
            f"{record}/actions/psych_review",
        )
        self.assertEqual(
            self.link(origin="CARE_PLAN", reason="CONTACT_72H"),
            f"{record}/interventions?module=observation_safety",
        )
        self.assertEqual(self.link(origin="DISCHARGE"), f"{record}/follow-up")
        self.assertEqual(
            self.link(appointment_type="Psychiatry review"),
            f"{record}/interventions?module=psychiatry",
        )
        self.assertEqual(
            self.link(appointment_type="Family psychotherapy"),
            f"{record}/interventions?module=family_psychotherapy",
        )
        self.assertEqual(self.link(appointment_type="Something else"), f"{record}/snapshot")
