"""SHA through the DHA HIE: eligibility, the consented visit (OTP and
fingerprint), billing and dispatch, preauthorisation, status callbacks and
remittances. The HIE is the scripted FakeHie; every request is checked
against the vendored eClaims / Consent specifications."""

import uuid
from decimal import Decimal

import requests
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.billing.gate import payer_clearance
from apps.care_pathway.models import BillingService, ChargeItem
from apps.client_registry.models import InsuranceCoverage, Patient, PatientIdentifier
from apps.clinical_encounter.models import DiagnosisCode, Encounter
from apps.dha_interop.models import (
    IcdCodeIndex,
    ShaCallbackEvent,
    ShaCallbackRegistration,
    ShaTransactionLog,
)
from apps.dha_interop.test_support import FakeHie
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.crypto import encrypt_value
from apps.tenancy.models import Branch, Organization, PlatformHieSettings

from .models import InsuranceClaim, ServicePayerCode, ShaIntervention, ShaVisit

FR = "TEST-FR-1"  # test fixtures — not real SHA, CR or intervention codes
CR = "TEST-CR-0001"
REHAB = "TEST-10-005"  # a package-10 code shape (benefit-intervention-codes.md)
OTHER = "TEST-07-001"


class ShaFixture(APITestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug=f"sha-{uuid.uuid4().hex[:6]}", facility_type="MENTAL_HEALTH_MHP"
            )
            self.branch = Branch.objects.create(
                organization=self.org,
                name="Main",
                facility_level="L4",
                sha_claims_enabled=True,
                sha_fr_code=FR,
            )
            self.finance = User.objects.create_user(
                email=f"fin-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Finance",
                last_name="Clerk",
            )
            self.finance.roles.add(Role.objects.get(name="Billing Clerk", organization=None))
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Amina",
                last_name="Kamau",
                gender="FEMALE",
                date_of_birth="1992-03-14",
                payer="SHA",
            )
            PatientIdentifier.objects.create(
                organization=self.org,
                patient=self.patient,
                kind="CLIENT_REGISTRY_ID",
                value=CR,
                verified_at=timezone.now(),
                verified_by_source="DHA Client Registry",
            )
            PatientIdentifier.objects.create(
                organization=self.org,
                patient=self.patient,
                kind="NATIONAL_ID",
                value="TEST-NID-1",
                verified_at=timezone.now(),
            )
            self.service = BillingService.objects.create(
                organization=self.org, name="Rehabilitation programme", rate=Decimal("67200.00")
            )
            ServicePayerCode.objects.create(
                organization=self.org, service=self.service, payer="SHA", payer_code=REHAB
            )
            ShaIntervention.objects.update_or_create(
                code=REHAB,
                defaults={
                    "name": "Rehabilitation (test)",
                    "applicable_document_types": ["DISCHARGE_SUMMARY"],
                },
            )
            self.charge = ChargeItem.objects.create(
                organization=self.org,
                patient=self.patient,
                service=self.service,
                unit_price=Decimal("67200.00"),
                delivered_at=timezone.now(),
            )
            icd, _ = IcdCodeIndex.objects.get_or_create(
                code="TEST-DX", defaults={"description": "Test"}
            )
            encounter = Encounter.objects.create(organization=self.org, patient=self.patient)
            DiagnosisCode.objects.create(
                organization=self.org, encounter=encounter, icd11_code=icd, is_primary=True
            )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.finance)[0]}"}

    def post(self, name, args, data=None):
        return self.client.post(reverse(name, args=args), data or {}, format="json", **self.auth)

    def eligibility(self, hie, **extra):
        hie.on(
            "GET",
            "/patients/eligibility",
            {
                "memberCrNumber": CR,
                "isAlive": True,
                "whitelistedForOTP": True,
                "facilityBiometricsEnforced": False,
                "schemes": [
                    {"schemeId": 1, "schemeName": "SHIF", "coverage": {"status": "COVERED"}}
                ],
                "statusCode": "10",
                **extra,
            },
        )
        return self.post(
            "client-sha-eligibility", [self.patient.id], {"branch": str(self.branch.id)}
        )

    def open_visit(self, hie, codes=(REHAB,), service_type="INPATIENT"):
        hie.on(
            "POST",
            "/claims/visit",
            {"authorization_code": "TOKEN1", "edi_claim_guid": "g-1", "workflow_state": "DRAFT"},
        )
        return self.post(
            "client-sha-visits",
            [self.patient.id],
            {
                "branch": str(self.branch.id),
                "service_type": service_type,
                "intervention_codes": list(codes),
                "consent_method": "OTP",
                "otp": "123456",
            },
        )


class ShaEligibilityTests(ShaFixture):
    def test_eligibility_is_checked_by_cr_id_and_kept_as_received(self):
        with FakeHie() as hie:
            response = self.eligibility(hie)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            hie.calls[0][2]["params"],
            {"identification_type": "ClientRegistry ID", "identification_number": CR},
        )
        sha = response.data["sha"]["eligibility"]
        self.assertTrue(sha["found"])
        # No coverage-status vocabulary is published: nothing is "active"
        # until the deployment configures which values mean active.
        self.assertFalse(sha["active"])
        self.assertFalse(sha["active_rule_configured"])
        self.assertEqual(sha["schemes"][0]["coverage_status"], "COVERED")

    def test_configured_active_status_clears_billing_and_mirrors_coverage(self):
        with platform_admin_context():
            InsuranceCoverage.objects.create(
                organization=self.org, patient=self.patient, scheme_type="SHA_SHIF"
            )
            self.assertIsNone(payer_clearance(self.patient))
        with self.settings(SHA_ACTIVE_COVERAGE_STATUSES=["COVERED"]), FakeHie() as hie:
            self.eligibility(hie)
        with platform_admin_context():
            coverage = InsuranceCoverage.objects.get(patient=self.patient)
            self.assertTrue(coverage.sha_verified)
            self.assertTrue(coverage.sha_premium_compliant)
            self.assertEqual(payer_clearance(self.patient)["basis"], "SHA")

    def test_a_deceased_member_blocks_every_sha_transaction(self):
        with FakeHie() as hie:
            self.eligibility(hie, isAlive=False)
            refused = self.open_visit(hie)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("deceased", refused.data["error"]["message"])
        self.assertEqual(hie.call("POST", "/claims/visit"), [])


class ShaVisitTests(ShaFixture):
    def test_otp_visit_is_opened_and_the_authorization_code_kept_as_consent_token(self):
        with FakeHie() as hie:
            self.eligibility(hie)
            opened = self.open_visit(hie)
        self.assertEqual(opened.status_code, 201, opened.data)
        body = hie.call("POST", "/claims/visit")[0][2]["json"]
        self.assertEqual(
            body,
            {
                "intervention_codes": [REHAB],
                "patient_id": CR,
                "service_type": "INPATIENT",
                "otp": "123456",
            },
        )
        visit = opened.data["sha"]["visits"][0]
        self.assertEqual(visit["status"], "OPEN")
        self.assertEqual(visit["consent_token"], "TOKEN1")

    def test_mental_wellness_must_be_billed_alone(self):
        with FakeHie() as hie:
            refused = self.open_visit(hie, codes=("SHA-10-005", "SHA-07-001"))
        self.assertEqual(refused.status_code, 400)
        self.assertIn("billed alone", refused.data["error"]["message"])
        self.assertEqual(hie.calls, [])

    def test_biometric_facility_refuses_otp_unless_whitelisted(self):
        with FakeHie() as hie:
            self.eligibility(hie, facilityBiometricsEnforced=True, whitelistedForOTP=False)
            refused = self.open_visit(hie)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.data["error"]["field"], "consent_method")

    def test_fingerprint_consent_opens_the_visit_once_authorized(self):
        with FakeHie() as hie:
            hie.on(
                "POST",
                "/claims/authorize",
                {
                    "guid": "auth-1",
                    "token": "AUTHTOK",
                    "status": "PENDING",
                    "shaVerificationRequest": {"requestUrl": "https://capture.example.test/x"},
                },
            )
            started = self.post(
                "client-sha-visits",
                [self.patient.id],
                {
                    "branch": str(self.branch.id),
                    "service_type": "OUTPATIENT",
                    "intervention_codes": [OTHER],
                    "consent_method": "BIOMETRIC",
                    "agent_id": "TEST-AGENT-ID",
                    "work_station_id": "WS-TEST",
                },
            )
            self.assertEqual(started.status_code, 201, started.data)
            visit = started.data["sha"]["visits"][0]
            self.assertEqual(visit["status"], "AWAITING_CONSENT")
            self.assertEqual(visit["biometric_capture_url"], "https://capture.example.test/x")
            authorize = hie.call("POST", "/claims/authorize")[0][2]["json"]
            self.assertEqual(authorize["provider"], FR)
            self.assertEqual(authorize["factors"], ["SHA"])
            self.assertTrue(authorize["is_integration"])

            hie.on("GET", "/claims/authorizations", {"status": "AUTHORIZED", "guid": "auth-1"})
            hie.on(
                "POST", "/claims/visit", {"authorization_code": "TOKEN2", "workflow_state": "DRAFT"}
            )
            refreshed = self.post("sha-visit-action", [visit["id"], "refresh"])
        self.assertEqual(refreshed.data["sha"]["visits"][0]["status"], "OPEN")
        self.assertEqual(hie.call("POST", "/claims/visit")[0][2]["json"]["auth_guid"], "auth-1")

    def test_no_usable_fingerprints_points_to_otp(self):
        with platform_admin_context():
            visit = ShaVisit.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.branch,
                cr_id=CR,
                service_type="OUTPATIENT",
                intervention_codes=[OTHER],
                consent_method="BIOMETRIC",
                authorization_guid="auth-9",
                opened_by=self.finance,
            )
        with FakeHie() as hie:
            hie.on(
                "GET",
                "/claims/authorizations",
                {"status": "REJECTED", "authorizationReason": "BIOMETRICS_NOT_FOUND_OTP_ALLOWED"},
            )
            refreshed = self.post("sha-visit-action", [visit.id, "refresh"])
        data = refreshed.data["sha"]["visits"][0]
        self.assertEqual(data["status"], "REJECTED")
        self.assertTrue(data["otp_fallback_allowed"])


class ShaVisitLogTests(ShaFixture):
    def test_a_refused_visit_keeps_its_hie_log(self):
        """The HIE call used to run inside a transaction that the refusal rolled
        back, taking the call's log with it."""
        with FakeHie() as hie:
            self.eligibility(hie)
            hie.on("POST", "/claims/visit", {"message": "OTP is invalid"}, 400)
            refused = self.post(
                "client-sha-visits",
                [self.patient.id],
                {
                    "branch": str(self.branch.id),
                    "service_type": "OUTPATIENT",
                    "intervention_codes": [REHAB],
                    "consent_method": "OTP",
                    "otp": "000000",
                },
            )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("OTP is invalid", refused.data["error"]["message"])
        with platform_admin_context():
            log = ShaTransactionLog.objects.get(endpoint="/claims/visit")
            self.assertEqual((log.status, log.http_status), ("FAILED", 400))
            self.assertFalse(ShaVisit.objects.exists())


class ShaClaimTests(ShaFixture):
    def ready_claim(self, hie):
        self.eligibility(hie)
        opened = self.open_visit(hie)
        visit_id = opened.data["sha"]["visits"][0]["id"]
        claim = self.post("client-billing-claims", [self.patient.id]).data["claims"][0]
        self.client.patch(
            reverse("billing-claim", args=[claim["id"]]),
            {"guarantor": "Next of kin"},
            format="json",
            **self.auth,
        )
        attached = self.post("billing-claim-sha", [claim["id"], "visit"], {"visit": visit_id})
        self.assertEqual(attached.status_code, 200, attached.data)
        return claim

    def attach_discharge_summary(self, claim):
        from django.core.files.base import ContentFile

        from apps.client_registry.models import Attachment

        with platform_admin_context():
            filed = Attachment.objects.create(
                organization=self.org,
                patient=self.patient,
                classification="CURRENT",
                category="CLINICAL",
                file=ContentFile(b"%PDF-1.4 test", name="discharge.pdf"),
            )
        return self.post(
            "billing-claim-attachments",
            [claim["id"]],
            {
                "category": "DISCHARGE_SUMMARY",
                "file": str(filed.id),
                "sha_document_type": "DISCHARGE_SUMMARY",
            },
        )

    def test_a_claim_already_being_sent_is_not_sent_again(self):
        from django.core.cache import cache

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            key = f"sha-claim-submit:{claim['id']}"
            cache.add(key, 1)  # a first submission still in flight
            calls_before = len(hie.calls)
            try:
                second = self.post("billing-claim-submit", [claim["id"]], {"lines_checked": True})
            finally:
                cache.delete(key)
            self.assertEqual(second.status_code, 400)
            self.assertIn("already being sent", second.data["error"]["message"])
            self.assertEqual(len(hie.calls), calls_before)  # nothing went to the HIE
            # The lock is released whatever the outcome, so a retry is not stuck.
            refused = self.post("billing-claim-submit", [claim["id"]], {"lines_checked": True})
            self.assertNotIn("already being sent", refused.data["error"]["message"])
            self.assertIsNone(cache.get(key))

    def test_dispatch_pushes_lines_diagnoses_documents_then_discharges(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            missing = self.post("billing-claim-submit", [claim["id"]], {"lines_checked": True})
            self.assertEqual(missing.status_code, 400)
            self.assertEqual(missing.data["error"]["field"], "sha_documents")
            workspace = self.client.get(
                reverse("client-billing-workspace", args=[self.patient.id]), **self.auth
            )
            documents = next(
                i for i in workspace.data["claims"][0]["checklist"] if i["key"] == "sha_documents"
            )
            self.assertIn("DISCHARGE_SUMMARY", documents["detail"])
            self.assertEqual(self.attach_discharge_summary(claim).status_code, 201)

            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", {"id": "att-1"})
            hie.on(
                "POST",
                "/claims/discharge",
                {"workflow_state": "SUBMITTED", "edi_claim_guid": "g-1"},
            )
            no_otp = self.post(
                "billing-claim-submit",
                [claim["id"]],
                {"lines_checked": True, "sha": {"discharge_reason": "RECOVERED"}},
            )
            self.assertEqual(no_otp.status_code, 400)
            self.assertEqual(no_otp.data["error"]["field"], "otp")
            submitted = self.post(
                "billing-claim-submit",
                [claim["id"]],
                {"lines_checked": True, "sha": {"discharge_reason": "RECOVERED", "otp": "654321"}},
            )
        self.assertEqual(submitted.status_code, 200, submitted.data)
        line = hie.call("POST", "/claims/lines")[0][2]["json"]
        self.assertEqual(line["consent_token"], "TOKEN1")
        self.assertEqual(line["intervention_code"], REHAB)
        self.assertEqual(line["unit_price"], "67200.00")
        dx = hie.call("POST", "/claims/diagnoses")[0][2]["json"]
        self.assertEqual(dx["icd_code"], "TEST-DX")
        attachment = hie.call("POST", "/claims/attachments")[0][2]
        self.assertEqual(attachment["data"]["document_type"], "DISCHARGE_SUMMARY")
        self.assertIn("file_blob", attachment["files"])
        discharge = hie.call("POST", "/claims/discharge")[0][2]["json"]
        self.assertEqual(discharge["invoice_number"], claim["claim_number"])
        self.assertEqual(discharge["otp"], "654321")
        # Lines are sent once: the first (refused) attempt pushed them already.
        self.assertEqual(len(hie.call("POST", "/claims/lines")), 1)
        data = submitted.data["claims"][0]
        self.assertEqual(data["status"], "SUBMITTED")
        self.assertIn("DHA HIE", data["status_history"][-1]["note"])

    def test_a_line_with_no_answer_is_checked_on_shas_claim_before_any_resend(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", requests.ReadTimeout("no answer"))
            first = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(first.status_code, 400)
            self.assertIn("checks SHA's claim first", first.data["error"]["message"])
            # SHA did add it: its claim lists a line with the same values.
            hie.on(
                "POST",
                "/claims/preview",
                {
                    "invoices": [
                        {
                            "lines": [
                                {
                                    "id": "sha-line-9",
                                    "intervention_code": REHAB,
                                    "unit_price": 67200,
                                    "quantity": 1,
                                }
                            ]
                        }
                    ]
                },
            )
            hie.on("POST", "/claims/lines", {"id": "line-2"})
            hie.on("POST", "/claims/diagnoses", {})
            second = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(len(hie.call("POST", "/claims/lines")), 1)  # never posted twice
        self.assertEqual(
            hie.call("POST", "/claims/preview")[0][2]["json"]["consent_token"], "TOKEN1"
        )
        with platform_admin_context():
            line = InsuranceClaim.objects.get(pk=claim["id"]).lines.get()
        self.assertEqual(line.sha_line_guid, "sha-line-9")

    def test_a_line_sha_never_received_is_sent_again_after_the_check(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", requests.ReadTimeout("no answer"))
            self.post("billing-claim-sha", [claim["id"], "sync"])
            hie.on("POST", "/claims/preview", {"invoices": [{"lines": []}]})
            hie.on("POST", "/claims/lines", {"id": "line-2"})
            hie.on("POST", "/claims/diagnoses", {})
            synced = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(synced.status_code, 200, synced.data)
        self.assertEqual(len(hie.call("POST", "/claims/lines")), 2)
        with platform_admin_context():
            line = InsuranceClaim.objects.get(pk=claim["id"]).lines.get()
        self.assertEqual(line.sha_line_guid, "line-2")

    def claim_row(self, claim):
        with platform_admin_context():
            return InsuranceClaim.objects.get(pk=claim["id"])

    def line_guid(self, claim):
        with platform_admin_context():
            return InsuranceClaim.objects.get(pk=claim["id"]).lines.get().sha_line_guid

    def attachment_id(self, claim):
        with platform_admin_context():
            claim = InsuranceClaim.objects.get(pk=claim["id"])
            return claim.attachments.get(category="DISCHARGE_SUMMARY").sha_attachment_id

    def test_a_line_is_marked_before_it_is_sent_so_a_stopped_worker_never_resends_it(self):
        from . import sha_claims

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            # The worker stops while the line's POST is in flight.
            hie.on("POST", "/claims/lines", RuntimeError("worker stopped"))
            with platform_admin_context(), self.assertRaises(RuntimeError):
                sha_claims.sync_claim(self.claim_row(claim), self.finance)
            self.assertEqual(self.line_guid(claim), "unconfirmed")
            hie.on(
                "POST",
                "/claims/preview",
                {
                    "invoices": [
                        {
                            "lines": [
                                {
                                    "id": "sha-line-3",
                                    "intervention_code": REHAB,
                                    "unit_price": "67200.00",
                                    "quantity": "1",
                                }
                            ]
                        }
                    ]
                },
            )
            hie.on("POST", "/claims/lines", {"id": "line-2"})
            hie.on("POST", "/claims/diagnoses", {})
            synced = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(synced.status_code, 200, synced.data)
        self.assertEqual(len(hie.call("POST", "/claims/lines")), 1)
        self.assertEqual(self.line_guid(claim), "sha-line-3")

    def test_a_line_is_cleared_only_when_sha_certainly_does_not_hold_it(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", {"message": "unit_price invalid"}, status=400)
            refused = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(refused.status_code, 400)
            self.assertEqual(self.line_guid(claim), "")
            hie.on("POST", "/claims/lines", requests.ConnectTimeout("never connected"))
            never = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(never.status_code, 400)
            self.assertEqual(self.line_guid(claim), "")
            hie.on("POST", "/claims/lines", {"message": "boom"}, status=500)
            failed = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(failed.status_code, 400)
        self.assertIn("checks SHA's claim first", failed.data["error"]["message"])
        self.assertEqual(self.line_guid(claim), "unconfirmed")

    def test_a_diagnosis_with_no_answer_is_checked_on_shas_claim_not_resent(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", requests.ReadTimeout("no answer"))
            first = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(first.status_code, 400)
            self.assertIn("checks SHA's claim first", first.data["error"]["message"])
            self.assertEqual(self.claim_row(claim).sha_diagnoses, [f"?TEST-DX@{REHAB}"])
            hie.on(
                "POST",
                "/claims/preview",
                {"claim_diagnoses": [{"diagnosis_code": "test-dx", "intervention_code": REHAB}]},
            )
            hie.on("POST", "/claims/diagnoses", {})
            second = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(len(hie.call("POST", "/claims/diagnoses")), 1)
        self.assertEqual(self.claim_row(claim).sha_diagnoses, ["TEST-DX"])
        with platform_admin_context():
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_HIE_DISCLOSURE, object_id=str(self.patient.id)
                ).exists()
            )

    def test_a_diagnosis_sha_never_received_is_sent_again_after_the_check(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", requests.ReadTimeout("no answer"))
            self.post("billing-claim-sha", [claim["id"], "sync"])
            hie.on("POST", "/claims/preview", {"claim_diagnoses": []})
            hie.on("POST", "/claims/diagnoses", {})
            synced = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(synced.status_code, 200, synced.data)
        self.assertEqual(len(hie.call("POST", "/claims/diagnoses")), 2)
        self.assertEqual(self.claim_row(claim).sha_diagnoses, ["TEST-DX"])

    def test_a_document_with_no_answer_is_checked_on_shas_claim_not_resent(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.assertEqual(self.attach_discharge_summary(claim).status_code, 201)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", requests.ReadTimeout("no answer"))
            first = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(first.status_code, 400)
            self.assertIn("checks SHA's claim first", first.data["error"]["message"])
            self.assertEqual(self.attachment_id(claim), "unconfirmed")
            hie.on(
                "POST",
                "/claims/preview",
                {
                    "claim_attachments": [
                        {
                            "id": "sha-att-7",
                            "attachment_type": "DISCHARGE_SUMMARY",
                            "intervention_code": REHAB,
                        }
                    ]
                },
            )
            hie.on("POST", "/claims/attachments", {"id": "att-2"})
            second = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(len(hie.call("POST", "/claims/attachments")), 1)
        self.assertEqual(self.attachment_id(claim), "sha-att-7")

    def test_a_document_sha_never_received_is_sent_again_and_a_refused_one_is_cleared(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.attach_discharge_summary(claim)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", {"message": "bad file"}, status=400)
            self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(self.attachment_id(claim), "")
            hie.on("POST", "/claims/attachments", requests.ReadTimeout("no answer"))
            self.post("billing-claim-sha", [claim["id"], "sync"])
            hie.on("POST", "/claims/preview", {"claim_attachments": []})
            hie.on("POST", "/claims/attachments", {"id": "att-3"})
            synced = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(synced.status_code, 200, synced.data)
        self.assertEqual(len(hie.call("POST", "/claims/attachments")), 3)
        self.assertEqual(self.attachment_id(claim), "att-3")

    def test_a_submission_sha_took_without_answering_is_recorded_as_submitted(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.attach_discharge_summary(claim)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", {"id": "att-1"})
            # The first attempt reached SHA but no answer came back; the repeat
            # (same invoice_number) is refused as a duplicate.
            hie.sequence(
                "POST",
                "/claims/discharge",
                (0, requests.ReadTimeout("no answer")),
                (400, {"message": "Claim already submitted"}),
            )
            hie.on(
                "GET", "/claims/preview/payer", {"results": [{"workflowState": "SUBMITTED_PAYER"}]}
            )
            submitted = self.post(
                "billing-claim-submit",
                [claim["id"]],
                {"lines_checked": True, "sha": {"discharge_reason": "RECOVERED", "otp": "654321"}},
            )
        self.assertEqual(submitted.status_code, 200, submitted.data)
        self.assertEqual(len(hie.call("POST", "/claims/discharge")), 2)
        payer = hie.call("GET", "/claims/preview/payer")[0][2]["params"]
        self.assertEqual(payer, {"provider_claim_no": claim["claim_number"]})
        with platform_admin_context():
            stored = InsuranceClaim.objects.select_related("sha_visit").get(pk=claim["id"])
        self.assertEqual(stored.status, "SUBMITTED")
        self.assertIn("payer preview", stored.sha_visit.status_history[-1]["note"])

    def test_a_refused_submission_sha_does_not_hold_stays_a_draft(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.attach_discharge_summary(claim)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", {"id": "att-1"})
            hie.sequence(
                "POST",
                "/claims/discharge",
                (0, requests.ReadTimeout("no answer")),
                (400, {"message": "Invalid discharge OTP"}),
            )
            hie.on("GET", "/claims/preview/payer", {"results": []})
            refused = self.post(
                "billing-claim-submit",
                [claim["id"]],
                {"lines_checked": True, "sha": {"discharge_reason": "RECOVERED", "otp": "000000"}},
            )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Invalid discharge OTP", refused.data["error"]["message"])
        with platform_admin_context():
            self.assertEqual(InsuranceClaim.objects.get(pk=claim["id"]).status, "DRAFT")

    def test_only_this_visits_diagnoses_and_charges_go_to_sha(self):
        """An old episode's diagnosis is never disclosed with this claim, and a
        charge from before the visit is refused, naming it."""
        month_ago = timezone.now() - timezone.timedelta(days=30)
        with platform_admin_context():
            old_icd, _ = IcdCodeIndex.objects.get_or_create(
                code="TEST-OLD", defaults={"description": "Old"}
            )
            old = Encounter.objects.create(organization=self.org, patient=self.patient)
            Encounter.objects.filter(pk=old.pk).update(opened_at=month_ago)
            DiagnosisCode.objects.create(organization=self.org, encounter=old, icd11_code=old_icd)
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            synced = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(synced.status_code, 200, synced.data)
            sent = [c[2]["json"]["icd_code"] for c in hie.call("POST", "/claims/diagnoses")]
            self.assertEqual(sent, ["TEST-DX"])
            with platform_admin_context():
                from apps.sysadmin_audit.models import AuditLogEntry

                disclosure = AuditLogEntry.objects.get(
                    action=AuditLogEntry.ACTION_HIE_DISCLOSURE, object_id=str(self.patient.id)
                )
                self.assertEqual(disclosure.field_diff["icd11_codes"], ["TEST-DX"])

            with platform_admin_context():
                ChargeItem.objects.create(
                    organization=self.org,
                    patient=self.patient,
                    service=self.service,
                    unit_price=Decimal("100.00"),
                    delivered_at=month_ago,
                )
            self.post("client-billing-claims", [self.patient.id])
            refused = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn("Not part of this SHA visit", refused.data["error"]["message"])

    def test_an_hie_refusal_leaves_the_claim_a_draft(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.attach_discharge_summary(claim)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.on("POST", "/claims/diagnoses", {})
            hie.on("POST", "/claims/attachments", {"id": "att-1"})
            hie.on(
                "POST",
                "/claims/discharge",
                {"error": "Bad Request", "message": "Invalid discharge OTP", "trace_id": "t-9"},
                status=400,
            )
            refused = self.post(
                "billing-claim-submit",
                [claim["id"]],
                {"lines_checked": True, "sha": {"discharge_reason": "RECOVERED", "otp": "000000"}},
            )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Invalid discharge OTP", refused.data["error"]["message"])
        self.assertIn("t-9", refused.data["error"]["message"])
        with platform_admin_context():
            self.assertEqual(InsuranceClaim.objects.get(pk=claim["id"]).status, "DRAFT")

    def test_payer_decisions_are_never_typed_in_for_sha(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
        refused = self.post(
            "billing-claim-status", [claim["id"]], {"status": "APPROVED", "approved_amount": "1"}
        )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("SHA posts its own decision", refused.data["error"]["message"])


class ShaCallbackTests(ShaFixture):
    def setUp(self):
        super().setUp()
        settings_row = PlatformHieSettings.get_solo()
        settings_row.callback_token_encrypted = encrypt_value("secret-path-token")
        settings_row.save()
        self.addCleanup(lambda: PlatformHieSettings.objects.all().delete())
        with platform_admin_context():
            visit = ShaVisit.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.branch,
                cr_id=CR,
                service_type="INPATIENT",
                intervention_codes=[REHAB],
                consent_method="OTP",
                status="SUBMITTED",
                consent_token="TOKEN1",
                opened_by=self.finance,
                payer_workflow_state="SUBMITTED_PAYER",
            )
            self.claim = InsuranceClaim.objects.create(
                organization=self.org,
                patient=self.patient,
                payer="SHA",
                status="SUBMITTED",
                claim_number="CLM-TEST-1",
                sha_visit=visit,
                total_claimed_amount=Decimal("67200"),
            )

    def deliver(self, payload, token="secret-path-token", entity="claim"):
        return self.client.post(
            f"/api/v1/integrations/dha/{token}/callbacks/{entity}-status/", payload, format="json"
        )

    def test_a_wrong_token_is_not_found(self):
        self.assertEqual(self.deliver({}, token="guess").status_code, 404)
        self.assertFalse(ShaCallbackEvent.objects.exists())

    def test_claim_callback_is_acknowledged_applied_and_deduplicated(self):
        payload = {
            "subject_guid": "claim-guid-1",
            "provider_claim_no": "CLM-TEST-1",
            "from_state": "SUBMITTED_PAYER",
            "to_state": "APPROVED",
            "entity_type": "claim",
            "facility_fr_code": FR,
            "timestamp": "2026-10-23T10:00:00+00:00",
            "notes": "Approved in full",
        }
        with FakeHie() as hie:
            # The callback is a notice: the claim's state is read back from the HIE.
            hie.on(
                "GET",
                "/claims/preview/payer",
                {"results": [{"workflowState": "APPROVED", "providerClaimNo": "CLM-TEST-1"}]},
            )
            with self.captureOnCommitCallbacks(execute=True):
                first = self.deliver(payload)
            with self.captureOnCommitCallbacks(execute=True):
                second = self.deliver(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(ShaCallbackEvent.objects.count(), 1)
        self.assertEqual(len(hie.call("GET", "/claims/preview/payer")), 1)
        event = ShaCallbackEvent.objects.get()
        self.assertIsNotNone(event.processed_at)
        self.assertEqual(event.organization_id, self.org.id)
        with platform_admin_context():
            claim = InsuranceClaim.objects.get(pk=self.claim.pk)
        self.assertEqual(claim.status, "APPROVED")

    def test_a_callback_never_sets_a_state_the_hie_does_not_hold(self):
        # A forged "REJECTED" is re-read; the HIE still says submitted, so nothing changes.
        payload = {
            "subject_guid": "claim-guid-9",
            "provider_claim_no": "CLM-TEST-1",
            "to_state": "REJECTED",
            "entity_type": "claim",
        }
        with FakeHie() as hie:
            hie.on(
                "GET",
                "/claims/preview/payer",
                {
                    "results": [
                        {"workflowState": "SUBMITTED_PAYER", "providerClaimNo": "CLM-TEST-1"}
                    ]
                },
            )
            with self.captureOnCommitCallbacks(execute=True):
                self.deliver(payload)
        with platform_admin_context():
            claim = InsuranceClaim.objects.get(pk=self.claim.pk)
        self.assertNotEqual(claim.status, "REJECTED")

    def test_a_failed_re_read_is_retried_then_given_up(self):
        """Audit 2026-12-07: a failed re-read was marked processed and never retried."""
        from .sha_callbacks import MAX_ATTEMPTS, apply_pending

        payload = {
            "subject_guid": "claim-guid-7",
            "provider_claim_no": "CLM-TEST-1",
            "to_state": "APPROVED",
            "entity_type": "claim",
        }
        with FakeHie() as hie:
            hie.on("GET", "/claims/preview/payer", {"error": "Unavailable"}, status=503)
            with self.captureOnCommitCallbacks(execute=True):
                self.deliver(payload)
            event = ShaCallbackEvent.objects.get()
            self.assertIsNone(event.processed_at)
            self.assertEqual(event.attempts, 1)
            for _ in range(MAX_ATTEMPTS):
                apply_pending()
        event.refresh_from_db()
        self.assertIsNotNone(event.processed_at)
        self.assertEqual(event.attempts, MAX_ATTEMPTS)
        self.assertIn("Gave up", event.outcome)

    def test_a_callback_for_another_facility_is_not_acted_on(self):
        payload = {
            "subject_guid": "claim-guid-8",
            "provider_claim_no": "CLM-TEST-1",
            "to_state": "REJECTED",
            "entity_type": "claim",
            "facility_fr_code": "FID-00-000000-0",
        }
        with FakeHie() as hie, self.captureOnCommitCallbacks(execute=True):
            self.deliver(payload)
        self.assertEqual(hie.call("GET", "/claims/preview/payer"), [])
        event = ShaCallbackEvent.objects.get()
        self.assertIn("does not match", event.outcome)

    def test_an_out_of_order_callback_rereads_instead_of_applying(self):
        payload = {
            "subject_guid": "claim-guid-1",
            "provider_claim_no": "CLM-TEST-1",
            "from_state": "IN_REVIEW",
            "to_state": "APPROVED",
            "entity_type": "claim",
        }
        with FakeHie() as hie:
            hie.on(
                "GET",
                "/claims/preview/payer",
                {"results": [{"workflowState": "MEDICAL_REVIEW", "providerClaimNo": "CLM-TEST-1"}]},
            )
            with self.captureOnCommitCallbacks(execute=True):
                self.deliver(payload)
        self.assertEqual(
            hie.call("GET", "/claims/preview/payer")[0][2]["params"],
            {"provider_claim_no": "CLM-TEST-1"},
        )
        with platform_admin_context():
            claim = InsuranceClaim.objects.get(pk=self.claim.pk)
        self.assertEqual(
            claim.status, "UNDER_REVIEW"
        )  # the HIE's current state, not the callback's

    def test_registration_names_the_facility_and_never_a_placeholder(self):
        settings_row = PlatformHieSettings.get_solo()
        settings_row.tenant_code = "tenant-code"
        settings_row.public_api_base_url = "https://app.example.test/api/v1"
        settings_row.save()
        from .sha_callbacks import register_callbacks

        with FakeHie() as hie:
            hie.on("GET", f"/tenants/{FR}/endpoints", [])
            hie.on("POST", "/tenants/tenant-code/endpoints", {"endpoint_id": "ep-1"})
            hie.on("POST", f"/tenants/{FR}/endpoints/ep-1/operations", {"operation_id": "op-1"})
            with platform_admin_context():
                results = register_callbacks(self.branch)
        self.assertEqual([r["entity_type"] for r in results], ["claim", "preauth", "authorization"])
        endpoint = hie.call("POST", "/tenants/tenant-code/endpoints")[0][2]["json"]
        self.assertEqual(endpoint["auth_type"], "none")
        self.assertEqual(endpoint["facility_fr_code"], FR)
        self.assertEqual(endpoint["environment"], "sandbox")
        self.assertTrue(endpoint["base_url"].endswith("/integrations/dha/secret-path-token"))
        operation = hie.call("POST", f"/tenants/{FR}/endpoints/ep-1/operations")[0][2]["json"]
        self.assertEqual(operation["action"], "status_changed")


class ShaCallbackRegistrationTests(ShaFixture):
    def setUp(self):
        super().setUp()
        settings_row = PlatformHieSettings.get_solo()
        settings_row.tenant_code = "tenant-code"
        settings_row.public_api_base_url = "https://app.example.test/api/v1"
        settings_row.callback_token_encrypted = encrypt_value("secret-path-token")
        settings_row.save()
        self.url = "https://app.example.test/api/v1/integrations/dha/secret-path-token"

    def endpoint(self, entity, endpoint_id, operations, **extra):
        return {
            "endpoint_id": endpoint_id,
            "entity_type": entity,
            "base_url": self.url,
            "auth_type": "none",
            "environment": "sandbox",
            "tenant_code": "tenant-code",
            "facility_fr_code": FR,
            "is_active": True,
            "operations": operations,
            **extra,
        }

    def operation(self, entity, operation_id):
        return {
            "operation_id": operation_id,
            "action": "status_changed",
            "method": "POST",
            "path": f"/callbacks/{entity}-status/",
            "is_active": True,
        }

    def test_registering_again_repairs_what_is_there_instead_of_adding_endpoints(self):
        from .sha_callbacks import register_callbacks

        with FakeHie() as hie:
            hie.on(
                "GET",
                f"/tenants/{FR}/endpoints",
                [
                    # Registered, but step two never completed: no operation.
                    self.endpoint("claim", "ep-claim", []),
                    # Posting to an old address.
                    self.endpoint(
                        "preauth",
                        "ep-pre",
                        [self.operation("preauth", "op-pre")],
                        base_url="https://old.example.test/hie",
                    ),
                ],
            )
            hie.on(
                "POST", f"/tenants/{FR}/endpoints/ep-claim/operations", {"operation_id": "op-claim"}
            )
            hie.on(
                "PATCH",
                "/tenants/endpoints/ep-pre",
                self.endpoint("preauth", "ep-pre", [self.operation("preauth", "op-pre")]),
            )
            hie.on("POST", "/tenants/tenant-code/endpoints", {"endpoint_id": "ep-auth"})
            hie.on(
                "POST", f"/tenants/{FR}/endpoints/ep-auth/operations", {"operation_id": "op-auth"}
            )
            with platform_admin_context():
                results = register_callbacks(self.branch)
                stored = {
                    r.entity_type: (r.endpoint_id, r.operation_id, r.healthy)
                    for r in ShaCallbackRegistration.objects.all()
                }
        self.assertEqual(
            [r["status"] for r in results], ["repaired", "repaired", "registered"], results
        )
        # Only the entity type with no endpoint got a new one.
        created = hie.call("POST", "/tenants/tenant-code/endpoints")
        self.assertEqual([c[2]["json"]["entity_type"] for c in created], ["authorization"])
        self.assertEqual(
            hie.call("PATCH", "/tenants/endpoints/ep-pre")[0][2]["json"], {"base_url": self.url}
        )
        self.assertEqual(
            stored,
            {
                "claim": ("ep-claim", "op-claim", True),
                "preauth": ("ep-pre", "op-pre", True),
                "authorization": ("ep-auth", "op-auth", True),
            },
        )

    def test_a_paused_endpoint_is_resumed_by_its_kept_id(self):
        from .sha_callbacks import register_callbacks

        with platform_admin_context():
            for entity in ("claim", "preauth", "authorization"):
                ShaCallbackRegistration.objects.create(
                    organization_id=self.org.id,
                    branch=self.branch,
                    entity_type=entity,
                    endpoint_id=f"ep-{entity}",
                    operation_id=f"op-{entity}",
                )
        with FakeHie() as hie:
            hie.on("GET", f"/tenants/{FR}/endpoints", [])  # paused records are not listed
            for entity in ("claim", "preauth", "authorization"):
                hie.on(
                    "PATCH",
                    f"/tenants/endpoints/ep-{entity}",
                    self.endpoint(entity, f"ep-{entity}", [self.operation(entity, f"op-{entity}")]),
                )
            with platform_admin_context():
                results = register_callbacks(self.branch)
        self.assertEqual({r["status"] for r in results}, {"repaired"})
        self.assertEqual(hie.call("POST", "/tenants/tenant-code/endpoints"), [])
        self.assertEqual(
            hie.call("PATCH", "/tenants/endpoints/ep-claim")[0][2]["json"], {"is_active": True}
        )

    def test_the_health_check_names_what_stops_callbacks_arriving(self):
        from .sha_callbacks import check_callbacks

        with FakeHie() as hie:
            hie.on(
                "GET",
                f"/tenants/{FR}/endpoints",
                [
                    self.endpoint("claim", "ep-claim", [], facility_fr_code="_"),
                    self.endpoint("preauth", "ep-pre", [self.operation("preauth", "op-pre")]),
                ],
            )
            with platform_admin_context():
                report = {r["entity_type"]: r for r in check_callbacks(self.branch)}
        self.assertTrue(report["preauth"]["healthy"], report["preauth"])
        claim_problems = " ".join(report["claim"]["problems"])
        self.assertIn("no active status_changed operation", claim_problems)
        self.assertIn("fallback selector", claim_problems)
        self.assertFalse(report["authorization"]["healthy"])
        # Only reads: nothing registered or changed at the HIE.
        self.assertEqual({c[0] for c in hie.calls}, {"GET"})


class ShaRemittanceTests(ShaFixture):
    def test_unpublished_remittance_path_is_refused_not_guessed(self):
        with FakeHie() as hie:
            response = self.client.post(
                reverse("sha-remittances"),
                {"branch": str(self.branch.id)},
                format="json",
                **self.auth,
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("not configured", response.data["error"]["message"])
        self.assertEqual(hie.calls, [])


class ShaClaimCorrectionTests(ShaFixture):
    """What SHA holds follows what the claim and the record say (2026-12-14)."""

    ready_claim = ShaClaimTests.ready_claim

    def sync(self, hie, claim):
        hie.on("POST", "/claims/lines", {"id": "line-1"})
        hie.on("POST", "/claims/diagnoses", {})
        synced = self.post("billing-claim-sha", [claim["id"], "sync"])
        self.assertEqual(synced.status_code, 200, synced.data)

    def claim_row(self, claim):
        with platform_admin_context():
            return InsuranceClaim.objects.get(pk=claim["id"])

    def test_a_line_already_on_shas_claim_is_removed_there_first(self):
        from .models import ClaimLine

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.sync(hie, claim)
            with platform_admin_context():
                line = ClaimLine.objects.get(claim_id=claim["id"])
            hie.on("PATCH", "/claims/lines", {"message": "removed"})
            removed = self.client.delete(
                reverse("billing-claim-line", args=[claim["id"], line.id]), **self.auth
            )
        self.assertEqual(removed.status_code, 200, removed.data)
        sent = hie.call("PATCH", "/claims/lines")[0][2]["json"]
        self.assertEqual(sent, {"consent_token": "TOKEN1", "line_guid": "line-1"})
        with platform_admin_context():
            self.assertFalse(ClaimLine.objects.filter(pk=line.pk).exists())

    def test_a_line_sha_refuses_to_remove_stays_on_the_claim(self):
        from .models import ClaimLine

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.sync(hie, claim)
            with platform_admin_context():
                line = ClaimLine.objects.get(claim_id=claim["id"])
            hie.on(
                "PATCH",
                "/claims/lines",
                {"error": "Bad Request", "message": "Per diem line"},
                status=400,
            )
            refused = self.client.delete(
                reverse("billing-claim-line", args=[claim["id"], line.id]), **self.auth
            )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Per diem line", refused.data["error"]["message"])
        with platform_admin_context():
            self.assertTrue(ClaimLine.objects.filter(pk=line.pk).exists())

    def test_a_withdrawn_diagnosis_is_taken_off_shas_claim_a_resolved_one_is_not(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.sync(hie, claim)
            with platform_admin_context():
                DiagnosisCode.objects.filter(encounter__patient=self.patient).update(
                    status="RESOLVED"
                )
            self.sync(hie, claim)
            self.assertEqual(hie.call("PATCH", "/claims/diagnoses"), [])
            self.assertEqual(self.claim_row(claim).sha_diagnoses, ["TEST-DX"])

            with platform_admin_context():
                DiagnosisCode.objects.filter(encounter__patient=self.patient).update(
                    verification_status="ENTERED_IN_ERROR"
                )
            hie.on("PATCH", "/claims/diagnoses", {"message": "removed"})
            self.sync(hie, claim)
        removed = hie.call("PATCH", "/claims/diagnoses")[0][2]["json"]
        self.assertEqual(
            removed, {"consent_token": "TOKEN1", "icd_code": "TEST-DX", "intervention_code": REHAB}
        )
        self.assertEqual(self.claim_row(claim).sha_diagnoses, [])

    def test_diagnoses_sha_accepted_before_a_failure_are_kept_and_audited(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        with platform_admin_context():
            second, _ = IcdCodeIndex.objects.get_or_create(
                code="TEST-DX2", defaults={"description": "Second"}
            )
            encounter = Encounter.objects.create(organization=self.org, patient=self.patient)
            DiagnosisCode.objects.create(
                organization=self.org, encounter=encounter, icd11_code=second
            )
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.sequence(
                "POST",
                "/claims/diagnoses",
                (200, {}),
                (400, {"error": "Bad Request", "message": "HIE refused"}),
            )
            failed = self.post("billing-claim-sha", [claim["id"], "sync"])
            self.assertEqual(failed.status_code, 400)
            self.assertEqual(self.claim_row(claim).sha_diagnoses, ["TEST-DX"])
            hie.on("POST", "/claims/diagnoses", {})
            self.post("billing-claim-sha", [claim["id"], "sync"])
        sent = [c[2]["json"]["icd_code"] for c in hie.call("POST", "/claims/diagnoses")]
        # TEST-DX was sent once; the retry sends only the one SHA refused.
        self.assertEqual(sent, ["TEST-DX", "TEST-DX2", "TEST-DX2"])
        with platform_admin_context():
            audited = [
                e.field_diff["icd11_codes"]
                for e in AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_HIE_DISCLOSURE, object_id=str(self.patient.id)
                )
            ]
        self.assertCountEqual(audited, [["TEST-DX"], ["TEST-DX2"]])

    def test_sync_waits_for_a_send_in_flight(self):
        from django.core.cache import cache

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            calls_before = len(hie.calls)
            key = f"sha-claim-submit:{claim['id']}"
            cache.add(key, 1)
            try:
                busy = self.post("billing-claim-sha", [claim["id"], "sync"])
            finally:
                cache.delete(key)
        self.assertEqual(busy.status_code, 400)
        self.assertIn("already being sent", busy.data["error"]["message"])
        self.assertEqual(len(hie.calls), calls_before)

    def test_the_diagnosis_check_needs_one_from_this_visit(self):
        with platform_admin_context():
            Encounter.objects.filter(patient=self.patient).update(
                opened_at=timezone.now() - timezone.timedelta(days=30)
            )
        with FakeHie() as hie:
            self.ready_claim(hie)
        workspace = self.client.get(
            reverse("client-billing-workspace", args=[self.patient.id]), **self.auth
        )
        dx = next(i for i in workspace.data["claims"][0]["checklist"] if i["key"] == "diagnosis")
        self.assertFalse(dx["ok"])
        self.assertIn("this SHA visit", dx["detail"])

    def test_an_appealed_rejection_is_owed_by_sha_again(self):
        from . import sha_claims

        with FakeHie() as hie:
            claim = self.ready_claim(hie)
        with platform_admin_context():
            InsuranceClaim.objects.filter(pk=claim["id"]).update(status="SUBMITTED")
            row = InsuranceClaim.objects.select_related("sha_visit").get(pk=claim["id"])
            sha_claims.apply_payer_state(row, "REJECTED")
            self.assertEqual(row.approved_amount, 0)
            sha_claims.apply_payer_state(row, "APPEALED")
            row.refresh_from_db()
            self.assertEqual(row.status, "UNDER_REVIEW")
            self.assertIsNone(row.approved_amount)
            self.assertIsNone(row.adjudicated_at)
            sha_claims.apply_payer_state(row, "APPROVED")
            row.refresh_from_db()
        self.assertEqual(row.status, "APPROVED")
        self.assertIsNone(row.approved_amount)  # the claimed amount, not the client's to pay
        self.assertIsNotNone(row.adjudicated_at)

    def test_a_rejected_sha_claims_charges_are_not_claimed_again(self):
        """SHA can approve it on appeal: a second claim would cover the same services."""
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
        with platform_admin_context():
            InsuranceClaim.objects.filter(pk=claim["id"]).update(status="REJECTED")
        again = self.post("client-billing-claims", [self.patient.id])
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["error"]["field"], "lines")

    def two_intervention_claim(self, hie):
        self.eligibility(hie)
        opened = self.open_visit(hie, codes=(REHAB, OTHER))
        visit_id = opened.data["sha"]["visits"][0]["id"]
        claim = self.post("client-billing-claims", [self.patient.id]).data["claims"][0]
        attached = self.post("billing-claim-sha", [claim["id"], "visit"], {"visit": visit_id})
        self.assertEqual(attached.status_code, 200, attached.data)
        return claim

    def test_a_diagnosis_sha_holds_under_one_intervention_is_not_sent_again(self):
        with FakeHie() as hie:
            claim = self.two_intervention_claim(hie)
            hie.on("POST", "/claims/lines", {"id": "line-1"})
            hie.sequence(
                "POST",
                "/claims/diagnoses",
                (200, {}),
                (400, {"error": "Bad Request", "message": "HIE refused"}),
            )
            self.assertEqual(self.post("billing-claim-sha", [claim["id"], "sync"]).status_code, 400)
            self.assertEqual(self.claim_row(claim).sha_diagnoses, [f"TEST-DX@{REHAB}"])
            hie.on("POST", "/claims/diagnoses", {})
            self.sync(hie, claim)
        sent = [c[2]["json"]["intervention_code"] for c in hie.call("POST", "/claims/diagnoses")]
        self.assertEqual(sent, [REHAB, OTHER, OTHER])
        self.assertEqual(self.claim_row(claim).sha_diagnoses, ["TEST-DX"])

    def test_the_visit_cant_change_once_sha_holds_items(self):
        with FakeHie() as hie:
            claim = self.ready_claim(hie)
            self.sync(hie, claim)
            hie.on(
                "POST",
                "/claims/visit",
                {
                    "authorization_code": "TOKEN2",
                    "edi_claim_guid": "g-2",
                    "workflow_state": "DRAFT",
                },
            )
            second = self.post(
                "client-sha-visits",
                [self.patient.id],
                {
                    "branch": str(self.branch.id),
                    "service_type": "INPATIENT",
                    "intervention_codes": [REHAB],
                    "consent_method": "OTP",
                    "otp": "123456",
                },
            )
            new_visit = next(
                v["id"] for v in second.data["sha"]["visits"] if v["consent_token"] == "TOKEN2"
            )
            moved = self.post("billing-claim-sha", [claim["id"], "visit"], {"visit": new_visit})
        self.assertEqual(moved.status_code, 400)
        self.assertIn("already on SHA's claim", moved.data["error"]["message"])
