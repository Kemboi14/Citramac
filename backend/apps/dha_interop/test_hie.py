"""DHA HIE integration: transport, registries, Super Admin settings, the
Shared Health Record exporter and its Kenya Core conformance. The HIE itself
is the scripted FakeHie (test_support) — every request is asserted against
the vendored specification's paths and fields."""

import json
import uuid
from datetime import timedelta
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import PractitionerCredential, Role, User
from apps.accounts.tokens import issue_tokens
from apps.care_pathway.models import EpisodeOfCare
from apps.client_registry.consent import (
    HIE_GENERAL,
    HIE_MENTAL_HEALTH,
    capture_consent,
)
from apps.client_registry.models import Patient, PatientIdentifier
from apps.clinical_encounter.models import DiagnosisCode, Encounter
from apps.mhp_program.models import CareTeamMembership
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.crypto import decrypt_value
from apps.tenancy.models import Branch, Organization, PlatformHieSettings

from . import hie_api, hie_client, registries, shr
from .fhir_validation import kenya_core, validate_resource
from .models import FhirResourceCache, IcdCodeIndex, ShaTransactionLog, ShrConsent
from .test_support import FakeHie

FR = "TEST-FR-1"  # test fixture, not a real facility code
CR = "TEST-CR-0001"  # test fixture, not a real Client Registry ID
LABELS = {
    "data": [
        {"label": "N", "system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"},
        {"label": "R", "system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"},
        {"label": "PSY", "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode"},
        {"label": "SUD", "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode"},
    ]
}
EXAMPLES = Path(__file__).parent / "fhir_examples"


class HieFixture(APITestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug=f"hie-{uuid.uuid4().hex[:6]}", facility_type="MENTAL_HEALTH_MHP"
            )
            self.branch = Branch.objects.create(
                organization=self.org,
                name="Main",
                facility_level="L4",
                sha_claims_enabled=True,
                sha_fr_code=FR,
            )
            self.clinician = User.objects.create_user(
                email=f"dr-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                first_name="Wanjiru",
                last_name="Otieno",
            )
            self.clinician.roles.add(Role.objects.get(name="Psychiatrist", organization=None))
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Amina",
                last_name="Kamau",
                gender="FEMALE",
                date_of_birth="1992-03-14",
                payer="SHA",
            )
            CareTeamMembership.objects.create(
                organization=self.org, patient=self.patient, user=self.clinician, role="THERAPIST"
            )
            self.episode = EpisodeOfCare.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.branch,
                status="active",
                period_start=timezone.now() - timezone.timedelta(days=3),
            )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.clinician)[0]}"}

    def verified_cr(self):
        with platform_admin_context():
            PatientIdentifier.objects.create(
                organization=self.org,
                patient=self.patient,
                kind=PatientIdentifier.KIND_CLIENT_REGISTRY,
                value=CR,
                verified_at=timezone.now(),
                verified_by_source=registries.CLIENT_REGISTRY_SOURCE,
            )


# ── Transport ──


class HieTransportTests(HieFixture):
    def test_not_configured_is_refused_and_logged_never_silent(self):
        with FakeHie(configured=False):
            with platform_admin_context(), self.assertRaises(hie_api.HieNotConfigured):
                hie_api.call("GET", "/patients", transaction_type="CLIENT_LOOKUP", platform=True)
            with platform_admin_context():
                log = ShaTransactionLog.objects.get()
        self.assertEqual(log.status, "FAILED")
        self.assertIn("not configured", log.error_detail)

    def test_token_is_cached_and_refreshed_once_on_401(self):
        with FakeHie() as hie:
            hie.sequence(
                "GET",
                "/facilities/search",
                (200, {"frCode": FR}),
                (401, {"error": "Unauthorized", "message": "expired"}),
                (200, {"frCode": FR}),
            )
            with platform_admin_context():
                hie_api.call(
                    "GET", "/facilities/search", transaction_type="FACILITY_LOOKUP", platform=True
                )
                hie_api.call(
                    "GET", "/facilities/search", transaction_type="FACILITY_LOOKUP", platform=True
                )
        # One sign-in served the first call; the 401 forced exactly one more.
        self.assertEqual(hie.token_calls, 2)
        self.assertEqual(len(hie.calls), 3)
        self.assertEqual(hie.calls[-1][2]["headers"]["Authorization"], "Bearer tok-2")

    def test_service_account_names_the_facility_by_fr_code(self):
        with FakeHie() as hie:
            hie.on("GET", "/patients/eligibility", {"memberCrNumber": CR})
            with platform_admin_context():
                hie_api.call(
                    "GET",
                    "/patients/eligibility",
                    transaction_type="MEMBER_VERIFICATION",
                    branch=self.branch,
                )
        headers = hie.calls[0][2]["headers"]
        self.assertEqual(headers["X-Facility-Id"], FR)
        self.assertEqual(headers["X-Facility-Id-Type"], "fr-code")

    def test_a_branch_with_its_own_credentials_sends_no_facility_headers(self):
        from apps.tenancy.crypto import encrypt_value

        with platform_admin_context():
            Branch.objects.filter(pk=self.branch.pk).update(
                sha_api_credentials_encrypted=encrypt_value(
                    json.dumps({"client_id": "facility", "client_secret": "s"})
                )
            )
            self.branch.refresh_from_db()
        with FakeHie() as hie:
            hie.on("GET", "/patients/eligibility", {})
            with platform_admin_context():
                hie_api.call(
                    "GET",
                    "/patients/eligibility",
                    transaction_type="MEMBER_VERIFICATION",
                    branch=self.branch,
                )
        self.assertNotIn("X-Facility-Id", hie.calls[0][2]["headers"])

    def test_errors_keep_the_message_and_trace_id_and_otps_are_redacted(self):
        with FakeHie() as hie:
            hie.on(
                "POST",
                "/claims/visit",
                {"error": "Bad Request", "message": "OTP is invalid", "trace_id": "abc123"},
                status=400,
            )
            with platform_admin_context(), self.assertRaises(hie_api.HieError) as raised:
                hie_api.call(
                    "POST",
                    "/claims/visit",
                    transaction_type="CLAIM_VISIT",
                    branch=self.branch,
                    json_body={"patient_id": CR, "otp": "123456"},
                )
            with platform_admin_context():
                log = ShaTransactionLog.objects.get()
        self.assertEqual(raised.exception.message, "OTP is invalid")
        self.assertEqual(raised.exception.trace_id, "abc123")
        self.assertEqual(log.trace_id, "abc123")
        self.assertEqual(log.request_payload["json"]["otp"], "[redacted]")
        self.assertNotIn("123456", json.dumps(log.request_payload))

    def test_identifier_numbers_and_client_bodies_never_reach_the_log_or_the_audit(self):
        national_id = "29384756"
        with FakeHie() as hie:
            hie.on(
                "GET",
                "/patients/eligibility",
                {"id_number": national_id, "full_name": "Grace Wanjiru", "phone": "0712000111"},
            )
            hie.on("POST", "/claims/otp", {"status": "sent"})
            with platform_admin_context():
                hie_api.call(
                    "GET",
                    "/patients/eligibility",
                    transaction_type="MEMBER_VERIFICATION",
                    branch=self.branch,
                    params={
                        "identification_type": "National ID",
                        "identification_number": national_id,
                    },
                )
                hie_api.call(
                    "POST",
                    "/claims/otp",
                    transaction_type="CLAIM_CONSENT",
                    branch=self.branch,
                    json_body={
                        "identification_number": national_id,
                        "identification_type": "National ID",
                    },
                )
                logs = list(ShaTransactionLog.objects.order_by("created_at"))
                entries = list(AuditLogEntry.objects.filter(model="dha_interop.shatransactionlog"))
        everything = json.dumps(
            [(log.request_payload, log.response_payload) for log in logs]
            + [entry.field_diff for entry in entries],
            default=str,
        )
        self.assertTrue(entries)
        self.assertNotIn(national_id, everything)
        self.assertNotIn("0712000111", everything)
        self.assertNotIn("Grace", everything)
        # The client lookup keeps a fingerprint; the other call keeps its shape.
        self.assertIn("fingerprint_sha256", logs[0].request_payload)
        self.assertEqual(logs[1].request_payload["json"]["identification_type"], "National ID")

    def test_a_write_is_not_retried_on_timeout_unless_marked_retry_safe(self):
        with FakeHie() as hie:
            hie.on("POST", "/claims/lines", requests.Timeout("slow"))
            with platform_admin_context(), self.assertRaises(hie_api.HieError):
                hie_api.call(
                    "POST", "/claims/lines", transaction_type="E_CLAIM", branch=self.branch
                )
            self.assertEqual(len(hie.calls), 1)
            hie.on("POST", "/claims/submit", requests.Timeout("slow"))
            with platform_admin_context(), self.assertRaises(hie_api.HieError):
                hie_api.call(
                    "POST",
                    "/claims/submit",
                    transaction_type="E_CLAIM",
                    branch=self.branch,
                    retry_safe=True,
                )
        # HIE_API_MAX_ATTEMPTS (3), with a pause between attempts.
        self.assertEqual(len(hie.call("POST", "/claims/submit")), 3)
        self.assertEqual(len(hie.sleeps), 2)


class HieCallLogTests(HieFixture):
    """What the HIE call log records: who made a call, in which request, under
    which facility, and that it is written before anything is sent."""

    def test_a_call_is_logged_before_it_is_sent_with_who_and_which_request(self):
        from apps.sysadmin_audit.context import (
            clear_audit_context,
            set_audit_actor,
            set_audit_request_meta,
        )

        seen = []
        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", {"id": "F1"})
            original = hie._request

            def request(method, url, **kwargs):
                seen.extend(ShaTransactionLog.objects.values_list("status", flat=True))
                return original(method, url, **kwargs)

            hie._request = request
            hie_api._session().request.side_effect = request
            set_audit_request_meta(source_ip="10.0.0.1", request_id="req-123")
            set_audit_actor(self.clinician)
            try:
                with platform_admin_context():
                    hie_api.call(
                        "GET",
                        "/facilities/search",
                        transaction_type="FACILITY_LOOKUP",
                        organization_id=self.org.id,
                        branch=self.branch,
                        platform=True,
                    )
            finally:
                clear_audit_context()
        self.assertEqual(seen, ["PENDING"])
        with platform_admin_context():
            log = ShaTransactionLog.objects.get()
        self.assertEqual(log.status, "SUCCESS")
        self.assertEqual(log.actor_user_id, self.clinician.id)
        self.assertEqual(log.request_id, "req-123")
        self.assertEqual(log.branch_id, self.branch.id)

    def test_scheduled_work_is_logged_with_no_actor(self):
        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", {"id": "F1"})
            with platform_admin_context():
                hie_api.call(
                    "GET", "/facilities/search", transaction_type="FACILITY_LOOKUP", platform=True
                )
                log = ShaTransactionLog.objects.get()
        self.assertIsNone(log.actor_user_id)
        self.assertEqual(log.request_id, "")

    def test_a_branch_facility_check_is_logged_under_the_branch(self):
        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", {"facility_name": "Test"})
            with platform_admin_context():
                registries.verify_branch_facility(self.branch)
                log = ShaTransactionLog.objects.get()
        self.assertEqual(log.transaction_type, "FACILITY_LOOKUP")
        self.assertEqual(log.branch_id, self.branch.id)
        self.assertEqual(log.organization_id, self.org.id)

    def test_a_repeat_is_held_to_what_is_left_of_the_deadline(self):
        with FakeHie() as hie:
            hie.sequence(
                "GET",
                "/facilities/search",
                (0, requests.ReadTimeout("slow")),
                (200, {"id": "F1"}),
            )
            with self.settings(HIE_API_TIMEOUT_SECONDS=30, HIE_API_RETRY_DEADLINE_SECONDS=20):
                with platform_admin_context():
                    hie_api.call(
                        "GET",
                        "/facilities/search",
                        transaction_type="FACILITY_LOOKUP",
                        platform=True,
                    )
        first, second = [c[2]["timeout"] for c in hie.call("GET", "/facilities/search")]
        self.assertEqual(first[1], 30)
        self.assertLessEqual(second[1], 20)

    def test_every_transaction_type_belongs_to_a_dha_service(self):
        for code, _ in ShaTransactionLog.TRANSACTION_TYPE_CHOICES:
            self.assertTrue(ShaTransactionLog.service_of(code), code)


class HieConnectivityTests(HieFixture):
    """Connection handling: what is retried, how errors read, the circuit breaker."""

    def get_facility(self, **kwargs):
        with platform_admin_context():
            return hie_api.call(
                "GET",
                "/facilities/search",
                transaction_type="FACILITY_LOOKUP",
                platform=True,
                **kwargs,
            )

    def test_never_connected_is_told_apart_from_no_answer(self):
        from urllib3.exceptions import NameResolutionError, NewConnectionError

        refused = requests.ConnectionError(NewConnectionError(None, "refused"))
        dns = requests.ConnectionError(NameResolutionError("hie.test", None, "no such host"))
        self.assertTrue(hie_api._never_sent(requests.ConnectTimeout("slow to connect")))
        self.assertTrue(hie_api._never_sent(refused))
        self.assertTrue(hie_api._never_sent(dns))
        self.assertFalse(hie_api._never_sent(requests.ReadTimeout("slow to answer")))
        self.assertFalse(hie_api._never_sent(requests.ConnectionError("Connection aborted")))

    def test_a_write_that_never_connected_is_sent_again(self):
        with FakeHie() as hie:
            hie.sequence(
                "POST",
                "/claims/otp",
                (0, requests.ConnectTimeout("connect timeout")),
                (200, {"message": "sent"}),
            )
            with platform_admin_context():
                body = hie_api.call(
                    "POST", "/claims/otp", transaction_type="CLAIM_CONSENT", branch=self.branch
                )
                log = ShaTransactionLog.objects.get()
        self.assertEqual(body, {"message": "sent"})
        self.assertEqual(len(hie.call("POST", "/claims/otp")), 2)
        self.assertEqual((log.status, log.retry_count), ("SUCCESS", 1))

    def test_a_write_with_no_answer_is_not_repeated_and_says_so(self):
        with FakeHie() as hie:
            hie.on("POST", "/claims/lines", requests.ReadTimeout("read timed out"))
            with platform_admin_context(), self.assertRaises(hie_api.HieError) as raised:
                hie_api.call(
                    "POST", "/claims/lines", transaction_type="E_CLAIM", branch=self.branch
                )
        self.assertEqual(len(hie.calls), 1)
        self.assertTrue(raised.exception.sent)
        self.assertTrue(raised.exception.outcome_unknown)
        self.assertIn("may have carried this out", raised.exception.describe())

    def test_a_read_waits_for_retry_after_and_a_long_wait_is_not_held(self):
        with FakeHie() as hie:
            hie.sequence(
                "GET",
                "/facilities/search",
                (503, {"message": "busy"}, {"Retry-After": "2"}),
                (200, {"frCode": FR}),
            )
            self.assertEqual(self.get_facility(), {"frCode": FR})
            self.assertEqual(hie.sleeps, [2.0])
            hie.on("GET", "/facilities/search", {"message": "busy"}, 503, {"Retry-After": "120"})
            with self.assertRaises(hie_api.HieError) as raised:
                self.get_facility()
        self.assertEqual(len(hie.call("GET", "/facilities/search")), 3)
        self.assertIn("unavailable", raised.exception.describe())

    def test_a_write_is_not_repeated_after_a_server_error(self):
        with FakeHie() as hie:
            hie.on("POST", "/claims/lines", {"message": "boom"}, 500)
            with platform_admin_context(), self.assertRaises(hie_api.HieError):
                hie_api.call(
                    "POST", "/claims/lines", transaction_type="E_CLAIM", branch=self.branch
                )
        self.assertEqual(len(hie.calls), 1)
        self.assertEqual(hie.sleeps, [])

    def test_dha_details_and_who_can_fix_it_reach_the_message(self):
        with FakeHie() as hie:
            hie.on(
                "POST",
                "/claims/lines",
                {
                    "code": 400,
                    "error": "Bad Request",
                    "message": "validation failed",
                    "details": ["unit_price must be positive", "quantity is required"],
                    "source": "claims",
                },
                400,
            )
            hie.on("GET", "/patients/eligibility", {"error": "Forbidden", "message": "no"}, 403)
            with platform_admin_context():
                with self.assertRaises(hie_api.HieError) as bad:
                    hie_api.call(
                        "POST", "/claims/lines", transaction_type="E_CLAIM", branch=self.branch
                    )
                with self.assertRaises(hie_api.HieError) as forbidden:
                    hie_api.call(
                        "GET",
                        "/patients/eligibility",
                        transaction_type="MEMBER_VERIFICATION",
                        branch=self.branch,
                    )
                logs = list(ShaTransactionLog.objects.order_by("created_at"))
        self.assertEqual(bad.exception.message, "validation failed")
        self.assertIn("unit_price must be positive; quantity is required", bad.exception.describe())
        self.assertIn("HIE log", bad.exception.describe())  # a reference with no DHA trace id
        self.assertIn("FR code", forbidden.exception.describe())
        self.assertIn("unit_price must be positive", logs[0].error_detail)

    def test_a_success_that_is_not_json_is_an_error(self):
        from .test_support import RawBody

        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", RawBody("<html>docs</html>"))
            with self.assertRaises(hie_api.HieError) as raised:
                self.get_facility()
            with platform_admin_context():
                log = ShaTransactionLog.objects.get()
        self.assertIn("/api/v1", raised.exception.describe())
        self.assertEqual(log.status, "FAILED")

    def test_a_sign_in_page_instead_of_json_is_explained_and_nothing_is_sent(self):
        from .test_support import RawBody

        with FakeHie() as hie:
            hie.tokens((200, RawBody("<html>login</html>")))
            with self.assertRaises(hie_api.HieError) as raised:
                self.get_facility()
        self.assertFalse(raised.exception.sent)
        self.assertIn("not JSON", raised.exception.message)
        self.assertEqual(hie.calls, [])

    def test_a_token_without_a_lifetime_is_still_reused(self):
        with FakeHie() as hie:
            hie.tokens((200, {"access_token": "short"}))
            hie.on("GET", "/facilities/search", {"frCode": FR})
            self.get_facility()
            self.get_facility()
        self.assertEqual(hie.token_calls, 1)

    def test_repeated_failures_pause_calls_and_a_connection_test_resumes_them(self):
        with self.settings(HIE_API_BREAKER_THRESHOLD=2, HIE_API_MAX_ATTEMPTS=1):
            with FakeHie() as hie:
                hie.on("GET", "/facilities/search", requests.ConnectionError("reset"))
                for _ in range(2):
                    with self.assertRaises(hie_api.HieError):
                        self.get_facility()
                with self.assertRaises(hie_api.HieUnavailable) as paused:
                    self.get_facility()
                self.assertEqual(len(hie.calls), 2)  # the third was never sent
                self.assertFalse(paused.exception.sent)
                with platform_admin_context():
                    refused = ShaTransactionLog.objects.order_by("-created_at").first()
                self.assertTrue(refused.error_detail.startswith("Not sent"))
                with platform_admin_context():
                    self.assertTrue(hie_api.test_connection()["success"])
                hie.on("GET", "/facilities/search", {"frCode": FR})
                self.assertEqual(self.get_facility(), {"frCode": FR})

    def test_a_sign_in_repeat_is_held_to_what_is_left_of_the_deadline(self):
        with FakeHie() as hie:
            hie.tokens(requests.ConnectTimeout("slow"), (200, {"access_token": "t"}))
            hie.on("GET", "/facilities/search", {"frCode": FR})
            with self.settings(HIE_API_TIMEOUT_SECONDS=30, HIE_API_RETRY_DEADLINE_SECONDS=20):
                self.get_facility()
        first, second = [r["timeout"] for r in hie.token_requests]
        self.assertEqual(first[1], 30)
        self.assertLessEqual(second[1], 20)

    def test_a_write_with_too_little_time_left_is_not_sent(self):
        with FakeHie() as hie:
            hie.on("POST", "/claims/otp", requests.ConnectTimeout("connect timeout"))
            # 14 s allowed: a repeat may still connect (10 s) but has < 5 s to hear back.
            with self.settings(
                HIE_API_CONNECT_TIMEOUT_SECONDS=10, HIE_API_RETRY_DEADLINE_SECONDS=14
            ):
                with platform_admin_context(), self.assertRaises(hie_api.HieError) as raised:
                    hie_api.call(
                        "POST", "/claims/otp", transaction_type="CLAIM_CONSENT", branch=self.branch
                    )
                with platform_admin_context():
                    log = ShaTransactionLog.objects.get()
        self.assertEqual(len(hie.call("POST", "/claims/otp")), 1)
        self.assertFalse(raised.exception.sent)
        self.assertFalse(raised.exception.outcome_unknown)
        self.assertTrue(log.error_detail.startswith("Not sent"))

    def test_a_sign_in_gateway_failure_is_retried_and_counts_towards_the_pause(self):
        gateway = (502, {"message": "Bad Gateway"})
        with FakeHie() as hie:
            hie.tokens(gateway, (200, {"access_token": "t"}))
            hie.on("GET", "/facilities/search", {"frCode": FR})
            self.assertEqual(self.get_facility(), {"frCode": FR})
            self.assertEqual(hie.token_calls, 2)
            cache.clear()  # no cached token: the next call signs in again
            hie.tokens(gateway, gateway, gateway)
            with self.settings(HIE_API_BREAKER_THRESHOLD=10):
                with self.assertRaises(hie_api.HieError) as raised:
                    self.get_facility()
                state = hie_api.breaker_state(hie_api.platform_credentials_base_url())
        self.assertEqual(state["failures"], 3)
        self.assertFalse(raised.exception.sent)
        self.assertIn("sign-in failed", raised.exception.message)
        self.assertIn("gateway", raised.exception.describe())

    def test_a_sign_in_503_is_retried_but_does_not_count_towards_the_pause(self):
        busy = (503, {"message": "Service Unavailable"})
        with FakeHie() as hie:
            hie.tokens(busy, busy, busy)
            with self.assertRaises(hie_api.HieError):
                self.get_facility()
            state = hie_api.breaker_state(hie_api.platform_credentials_base_url())
        self.assertEqual(hie.token_calls, 3)
        self.assertEqual(state["failures"], 0)

    def test_refused_credentials_are_not_retried(self):
        with FakeHie() as hie:
            hie.tokens((401, {"message": "invalid client"}))
            with self.assertRaises(hie_api.HieError) as raised:
                self.get_facility()
        self.assertEqual(hie.token_calls, 1)
        self.assertIn("refused the client credentials", raised.exception.message)

    def test_the_connection_test_is_logged_before_it_signs_in(self):
        from unittest.mock import patch

        seen = []

        def sign_in(creds, **kwargs):
            seen.extend(ShaTransactionLog.objects.values_list("status", flat=True))
            return "tok"

        with FakeHie(), platform_admin_context():
            with patch.object(hie_api, "get_token", side_effect=sign_in):
                self.assertTrue(hie_api.test_connection()["success"])
            log = ShaTransactionLog.objects.get()
        self.assertEqual(seen, ["PENDING"])
        self.assertEqual(log.status, "SUCCESS")

    def test_a_facility_call_is_logged_under_the_branchs_organisation(self):
        with FakeHie() as hie:
            hie.on("GET", "/patients/eligibility", {"schemes": []})
            with platform_admin_context():
                hie_api.call(
                    "GET",
                    "/patients/eligibility",
                    transaction_type="MEMBER_VERIFICATION",
                    branch=self.branch,
                )
                log = ShaTransactionLog.objects.get()
        self.assertEqual(log.organization_id, self.org.id)

    def test_the_connection_test_flags_a_base_url_that_is_not_the_api(self):
        with FakeHie():
            with self.settings(HIE_API_BASE_URL="http://hie.example.test"):
                with platform_admin_context():
                    result = hie_api.test_connection()
        self.assertEqual(len(result["warnings"]), 2)


# ── Registries ──


class RegistryTests(HieFixture):
    def test_facility_found_is_recorded_verbatim_and_not_found_says_so(self):
        record = {"frCode": FR, "officialName": "Test Facility", "shaContractStatus": "As worded"}
        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", record)
            with platform_admin_context():
                registries.verify_branch_facility(self.branch)
        self.assertEqual(
            hie.calls[0][2]["params"], {"identifier": FR, "identifier-type": "fr-code"}
        )
        self.assertEqual(self.branch.registry_status, Branch.REGISTRY_VERIFIED)
        self.assertEqual(
            registries.facility_summary(self.branch)["sha_contract_status"], "As worded"
        )
        with FakeHie() as hie:
            hie.on("GET", "/facilities/search", {"error": "Not Found"}, status=404)
            with platform_admin_context():
                registries.verify_branch_facility(self.branch)
        self.assertEqual(self.branch.registry_status, Branch.REGISTRY_NOT_FOUND)
        self.assertIn(FR, self.branch.registry_problem)

    def test_client_registry_search_then_confirm_adds_a_verified_slice(self):
        with platform_admin_context():
            PatientIdentifier.objects.create(
                organization=self.org, patient=self.patient, kind="NATIONAL_ID", value="TEST-NID-1"
            )
        record = {
            "id": CR,
            "first_name": "Amina",
            "last_name": "Kamau",
            "identification_type": "National ID",
            "identification_number": "TEST-NID-1",
        }
        url = reverse("patient-client-registry", args=[self.patient.id])
        with FakeHie() as hie:
            hie.on("GET", "/patients", record)
            shown = self.client.post(url, {}, format="json", **self.auth)
            self.assertEqual(shown.status_code, 200, shown.data)
            self.assertEqual(shown.data["match"]["cr_id"], CR)
            self.assertEqual(
                hie.calls[0][2]["params"],
                {"identification_type": "National ID", "identification_number": "TEST-NID-1"},
            )
            with platform_admin_context():
                self.assertFalse(
                    PatientIdentifier.objects.filter(kind="CLIENT_REGISTRY_ID").exists()
                )
            wrong = self.client.post(
                url, {"confirm": True, "cr_id": "SOMEONE-ELSE"}, format="json", **self.auth
            )
            self.assertEqual(wrong.status_code, 400)
            confirmed = self.client.post(
                url, {"confirm": True, "cr_id": CR}, format="json", **self.auth
            )
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        with platform_admin_context():
            cr = PatientIdentifier.objects.get(kind="CLIENT_REGISTRY_ID")
            nid = PatientIdentifier.objects.get(kind="NATIONAL_ID")
            self.assertEqual(Patient.objects.get(pk=self.patient.pk).first_name, "Amina")
        self.assertEqual(cr.value, CR)
        self.assertIsNotNone(cr.verified_at)
        self.assertEqual(nid.verified_by_source, registries.CLIENT_REGISTRY_SOURCE)
        with platform_admin_context():
            lookups = AuditLogEntry.objects.filter(
                action=AuditLogEntry.ACTION_HIE_DISCLOSURE, object_id=str(self.patient.id)
            )
            # One per lookup sent (shown, wrong, confirmed); the type, never the number.
            self.assertEqual(lookups.count(), 3)
            self.assertNotIn("TEST-NID-1", json.dumps([e.field_diff for e in lookups]))

    def test_practitioner_lookup_uses_the_published_regulator_enum(self):
        with platform_admin_context():
            credential = PractitionerCredential.objects.create(
                organization=self.org, user=self.clinician, registration_number="TEST-REG-1"
            )
            with self.assertRaises(registries.RegistryError):
                registries.verify_practitioner(credential)
            credential.hwr_regulator = "KMPDC"
            with FakeHie() as hie:
                hie.on(
                    "GET",
                    "/professionals",
                    {"message": {"membership": {"full_name": "Wanjiru Otieno", "is_active": 1}}},
                )
                registries.verify_practitioner(credential)
        self.assertEqual(hie.calls[0][2]["params"]["regulator"], "KMPDC")
        self.assertEqual(registries.practitioner_summary(credential)["full_name"], "Wanjiru Otieno")
        self.assertEqual(
            registries.claim_practitioner_fields(self.clinician)["practitioner_regulation_body"],
            "KMPDC",
        )


# ── Super Admin settings ──


class PlatformHieSettingsApiTests(APITestCase):
    def setUp(self):
        self.addCleanup(lambda: PlatformHieSettings.objects.all().delete())
        with platform_admin_context():
            self.admin = User.objects.create_superuser(
                email=f"sa-{uuid.uuid4().hex[:6]}@platform.test", password="Password123!"
            )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.admin)[0]}"}

    def test_secret_is_write_only_and_encrypted_and_callback_url_is_shown(self):
        response = self.client.patch(
            reverse("platform-hie-settings"),
            {
                "base_url": "https://hie.example.test/api/v1/",
                "client_id": "client",
                "client_secret": "s3cret",  # pragma: allowlist secret
                "public_api_base_url": "https://app.example.test/api/v1",
                "rotate_callback_token": True,
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn("client_secret", response.data)
        self.assertTrue(response.data["has_credentials"])
        self.assertEqual(response.data["source"], "saved")
        self.assertTrue(
            response.data["callback_url"].startswith(
                "https://app.example.test/api/v1/integrations/dha/"
            )
        )
        stored = PlatformHieSettings.get_solo()
        self.assertEqual(stored.base_url, "https://hie.example.test/api/v1")
        self.assertNotIn("s3cret", stored.client_secret_encrypted)
        self.assertEqual(decrypt_value(stored.client_secret_encrypted), "s3cret")

    def test_test_connection_reports_the_hie_refusal(self):
        with FakeHie():
            with self.settings(HIE_API_CLIENT_SECRET=""):
                result = self.client.post(reverse("platform-hie-settings-test"), {}, **self.auth)
        self.assertFalse(result.data["success"])
        self.assertIn("not configured", result.data["message"])

    def test_log_is_searchable_by_the_reference_staff_see_and_shows_the_pause(self):
        with platform_admin_context():
            failed = ShaTransactionLog.objects.create(
                transaction_type="E_CLAIM",
                method="POST",
                endpoint="/claims",
                status="FAILED",
                http_status=504,
                trace_id="trace-abc-123",
                retry_count=2,
            )
            ShaTransactionLog.objects.create(
                transaction_type="FACILITY_LOOKUP",
                method="GET",
                endpoint="/registry/facilities",
                status="SUCCESS",
                http_status=200,
            )
        url = reverse("platform-hie-log")
        with FakeHie():
            for _ in range(settings.HIE_API_BREAKER_THRESHOLD):
                hie_api._breaker_failure(hie_api.platform_credentials_base_url())
            response = self.client.get(url, {"status": "FAILED"}, **self.auth)
            by_trace = self.client.get(url, {"q": "trace-abc"}, **self.auth)
            by_reference = self.client.get(url, {"q": str(failed.id)[:8]}, **self.auth)
            # As quoted from a message: "(trace <id>)" and "(HIE log <id>)".
            as_quoted = self.client.get(url, {"q": " (trace trace-abc-123) "}, **self.auth)
            log_quoted = self.client.get(url, {"q": f"(HIE log {str(failed.id)[:8]})"}, **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([t["id"] for t in response.data["transactions"]], [str(failed.id)])
        self.assertEqual(response.data["transactions"][0]["retries"], 2)
        self.assertEqual([t["id"] for t in by_trace.data["transactions"]], [str(failed.id)])
        self.assertEqual([t["id"] for t in by_reference.data["transactions"]], [str(failed.id)])
        self.assertEqual([t["id"] for t in as_quoted.data["transactions"]], [str(failed.id)])
        self.assertEqual([t["id"] for t in log_quoted.data["transactions"]], [str(failed.id)])
        connection = response.data["connection"]
        self.assertEqual(connection["recent_failures"], settings.HIE_API_BREAKER_THRESHOLD)
        self.assertGreater(connection["paused_for_seconds"], 0)

    def test_log_filters_by_dha_service_and_names_who_and_where(self):
        with platform_admin_context():
            org = Organization.objects.create(
                name="Log Org",
                slug=f"log-{uuid.uuid4().hex[:6]}",
                facility_type="MENTAL_HEALTH_MHP",
            )
            branch = Branch.objects.create(organization=org, name="Log Branch", facility_level="L4")
            client_call = ShaTransactionLog.objects.create(
                transaction_type="CLIENT_LOOKUP",
                method="GET",
                endpoint="/patients",
                status="SUCCESS",
                organization_id=org.id,
                branch_id=branch.id,
                actor_user_id=self.admin.id,
                request_id="req-9",
            )
            ShaTransactionLog.objects.create(
                transaction_type="E_CLAIM", method="POST", endpoint="/claims", status="SUCCESS"
            )
        with FakeHie():
            response = self.client.get(
                reverse("platform-hie-log"), {"service": "CLIENT_REGISTRY"}, **self.auth
            )
            by_request = self.client.get(reverse("platform-hie-log"), {"q": "req-9"}, **self.auth)
            unknown = self.client.get(reverse("platform-hie-log"), {"service": "X"}, **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        (row,) = response.data["transactions"]
        self.assertEqual(row["id"], str(client_call.id))
        self.assertEqual(row["service"], "CLIENT_REGISTRY")
        self.assertEqual(row["organization"], "Log Org")
        self.assertEqual(row["branch"], "Log Branch")
        self.assertEqual(row["actor"], self.admin.get_full_name() or self.admin.email)
        self.assertEqual(response.data["count"], 1)
        self.assertIn(
            {"key": "ECLAIMS", "label": "SHA e-claims and pre-authorisation"},
            response.data["services"],
        )
        self.assertEqual([t["id"] for t in by_request.data["transactions"]], [str(client_call.id)])
        self.assertEqual(unknown.status_code, 400)

    def test_a_call_whose_process_stopped_shows_as_interrupted(self):
        with platform_admin_context():
            stuck = ShaTransactionLog.objects.create(
                transaction_type="E_CLAIM", method="POST", endpoint="/claims", status="PENDING"
            )
            ShaTransactionLog.objects.filter(pk=stuck.pk).update(
                created_at=timezone.now() - timedelta(minutes=10)
            )
            ShaTransactionLog.objects.create(
                transaction_type="E_CLAIM", method="POST", endpoint="/claims", status="PENDING"
            )
        with FakeHie():
            interrupted = self.client.get(
                reverse("platform-hie-log"), {"status": "INTERRUPTED"}, **self.auth
            )
            pending = self.client.get(
                reverse("platform-hie-log"), {"status": "PENDING"}, **self.auth
            )
        (row,) = interrupted.data["transactions"]
        self.assertEqual(row["id"], str(stuck.id))
        self.assertEqual(row["status"], "INTERRUPTED")
        self.assertIn("outcome is unknown", row["error"])
        self.assertEqual(len(pending.data["transactions"]), 1)
        self.assertNotEqual(pending.data["transactions"][0]["id"], str(stuck.id))

    def test_saving_the_settings_lifts_the_pause(self):
        with FakeHie():
            base_url = hie_api.platform_credentials_base_url()
            for _ in range(settings.HIE_API_BREAKER_THRESHOLD):
                hie_api._breaker_failure(base_url)
            self.assertGreater(hie_api._breaker_open_for(base_url), 0)
            response = self.client.patch(
                reverse("platform-hie-settings"), {"tenant_code": "T1"}, format="json", **self.auth
            )
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(hie_api._breaker_open_for(base_url), 0)


# ── Kenya Core ──


class KenyaCorePackageTests(SimpleTestCase):
    def test_identifier_system_defaults_are_the_kenya_core_slices(self):
        systems = settings.FHIR_NATIONAL_IDENTIFIER_SYSTEMS
        self.assertEqual(systems["NATIONAL_ID"], kenya_core.identifier_system("nationalId"))
        self.assertEqual(systems["SHA_MEMBER"], kenya_core.identifier_system("shaNumber"))

    def test_codes_only_come_from_the_package(self):
        self.assertEqual(
            kenya_core.coding(shr.CONDITION_CLINICAL_VS, "ACTIVE")["system"],
            "https://fhir.dha.go.ke/terminology/CodeSystem/condition-clinical-status-cs",
        )
        with self.assertRaises(KeyError):
            kenya_core.coding(shr.CONDITION_CLINICAL_VS, "active")

    def test_profile_check_catches_missing_required_and_unbound_codes(self):
        problems = kenya_core.check(
            {
                "resourceType": "Condition",
                "id": "x",
                "meta": {"profile": [kenya_core.condition_profile()]},
                "clinicalStatus": {"coding": [{"system": "urn:wrong", "code": "ACTIVE"}]},
            },
            kenya_core.condition_profile(),
        )
        joined = " ".join(problems)
        self.assertIn("Condition.code: required", joined)
        self.assertIn("Condition.recordedDate: required", joined)
        self.assertIn("Condition.clinicalStatus: not in required ValueSet", joined)


# ── Shared Health Record ──


class ShrTests(HieFixture):
    def setUp(self):
        super().setUp()
        self.verified_cr()
        with platform_admin_context():
            icd, _ = IcdCodeIndex.objects.get_or_create(
                code="TEST-DX", defaults={"description": "Test condition"}
            )
            self.encounter = Encounter.objects.create(
                organization=self.org,
                patient=self.patient,
                episode=self.episode,
                opened_by=self.clinician,
                encounter_type="PSYCHIATRY",
                status="CLOSED",
                closed_at=timezone.now(),
            )
            self.dx = DiagnosisCode.objects.create(
                organization=self.org,
                encounter=self.encounter,
                icd11_code=icd,
                is_primary=True,
                verification_status="CONFIRMED",
            )

    def test_a_visit_opened_just_after_midnight_is_in_the_consents_day(self):
        """01:30 Nairobi is 22:30 UTC the day before; a UTC date cut it off."""
        from datetime import time
        from types import SimpleNamespace

        from apps.care_pathway import facility_time

        from .shr import _shared_encounters

        day = facility_time.local_date()
        with platform_admin_context():
            Encounter.objects.filter(pk=self.encounter.pk).update(
                opened_at=facility_time.combine_local(day, time(1, 30))
            )
            consent = SimpleNamespace(
                patient=self.patient,
                episode=self.episode,
                created_at=facility_time.combine_local(day, time(9, 0)),
            )
            self.assertIn(self.encounter, _shared_encounters(consent))

    def consent_yes(self, *types):
        with platform_admin_context():
            for consent_type in types:
                capture_consent(
                    self.patient,
                    self.clinician,
                    True,
                    "v1",
                    "wording",
                    consent_type=consent_type,
                    decision="YES",
                )

    def open_visit(self, hie):
        hie.on("POST", "/shr/consents", {"consent_id": "c-1", "otp_record": "o-1"})
        hie.on(
            "POST",
            "/shr/consents/c-1/verify",
            {"consent_token": "token-1", "visit_id": "v-1", "consent_status": "Approved"},
        )
        hie.on("GET", "/shr/security-labels", LABELS)
        hie.on("GET", "/shr/resource-labels", {"data": {"labels": [{"label": "R"}]}})
        requested = self.client.post(
            reverse("shr-client", args=[self.patient.id]),
            {"branch": str(self.branch.id), "episode": str(self.episode.id), "visit_type": "OP"},
            format="json",
            **self.auth,
        )
        self.assertEqual(requested.status_code, 201, requested.data)
        verified = self.client.post(
            reverse("shr-consent-action", args=[requested.data["id"], "verify"]),
            {"otp": "4321"},
            format="json",
            **self.auth,
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertEqual(verified.data["status"], "APPROVED")
        return requested.data["id"]

    def test_consent_request_carries_the_cr_id_and_the_token_is_stored_encrypted(self):
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
        body = hie.call("POST", "/shr/consents")[0][2]["json"]
        self.assertEqual(body["cr_id"], CR)
        self.assertEqual(body["facility_id"], FR)
        self.assertEqual(body["visit_type"], "OP")
        with platform_admin_context():
            consent = ShrConsent.objects.get(pk=consent_id)
        self.assertNotIn("token-1", consent.consent_token_encrypted)
        self.assertEqual(decrypt_value(consent.consent_token_encrypted), "token-1")

    def test_a_refusal_is_recorded_upstream_not_dropped(self):
        with FakeHie() as hie:
            hie.on("POST", "/shr/consents", {"consent_id": "c-2", "otp_record": "o-2"})
            hie.on("POST", "/shr/consents/c-2/verify", {"consent_status": "Rejected"})
            requested = self.client.post(
                reverse("shr-client", args=[self.patient.id]),
                {
                    "branch": str(self.branch.id),
                    "episode": str(self.episode.id),
                    "visit_type": "OP",
                },
                format="json",
                **self.auth,
            )
            refused = self.client.post(
                reverse("shr-consent-action", args=[requested.data["id"], "refuse"]),
                {"rejection_reason": "Does not want records shared"},
                format="json",
                **self.auth,
            )
        self.assertEqual(refused.data["status"], "REJECTED")
        body = hie.call("POST", "/shr/consents/c-2/verify")[0][2]["json"]
        self.assertEqual(body["consent_decision"], "Reject")
        self.assertEqual(body["rejection_reason"], "Does not want records shared")

    def test_nothing_is_sent_without_explicit_mental_health_consent(self):
        self.consent_yes(HIE_GENERAL)
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            sent = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
            )
        self.assertEqual(sent.status_code, 400)
        self.assertIn("mental-health", sent.data["error"]["message"])
        self.assertEqual(hie.call("POST", "/shr/bundles"), [])

    def test_substance_use_content_needs_its_own_yes(self):
        from apps.mhp_program.models import SudRehabPlan

        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with platform_admin_context():
            SudRehabPlan.objects.create(organization=self.org, patient=self.patient)
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            sent = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
            )
        self.assertEqual(sent.status_code, 400)
        self.assertIn("substance-use", sent.data["error"]["message"])
        self.assertEqual(hie.call("POST", "/shr/bundles"), [])

    def test_a_conformant_labelled_bundle_is_sent_once_and_audited(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with platform_admin_context():
            Encounter.objects.create(
                organization=self.org,
                patient=self.patient,
                episode=self.episode,
                encounter_type="PSYCHOTHERAPY",
            )
            # A blank (legacy) type is not on the SHR allow-list either.
            Encounter.objects.create(
                organization=self.org, patient=self.patient, episode=self.episode
            )
            # Certainty never stated: not sent as "provisional", listed as omitted.
            DiagnosisCode.objects.create(
                organization=self.org,
                encounter=self.encounter,
                icd11_code=self.dx.icd11_code,
                verification_status="",
            )
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.on("POST", "/shr/bundles", {"mediator_id": "x", "status": "accepted"})
            preview = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "preview"]), {}, **self.auth
            )
            self.assertEqual(preview.data["problems"], [])
            self.assertTrue(
                any("no recorded certainty" in o for o in preview.data["omissions"]),
                preview.data["omissions"],
            )
            sent = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
            )
            again = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
            )
        self.assertEqual(sent.status_code, 200, sent.data)
        self.assertEqual(again.status_code, 200)
        posts = hie.call("POST", "/shr/bundles")
        self.assertEqual(len(posts), 1)  # same content, same bundle id → not re-sent
        bundle = posts[0][2]["json"]
        self.assertEqual(bundle["type"], "collection")
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        # Only the PSYCHIATRY encounter: no psychotherapy, no untyped encounter.
        self.assertEqual(types, ["EpisodeOfCare", "Encounter", "Condition"])
        encounter = bundle["entry"][1]["resource"]
        self.assertEqual(
            encounter["episodeOfCare"], [{"reference": f"EpisodeOfCare/{self.episode.id}"}]
        )
        self.assertEqual(encounter["subject"], {"reference": f"Patient/{CR}"})
        for entry in bundle["entry"]:
            codes = {s["code"] for s in entry["resource"]["meta"]["security"]}
            self.assertEqual(codes, {"R", "PSY"})
        self.assertEqual(shr.conformance_problems(bundle), [])
        self.assertEqual(sent.data["sends"][0]["status"], "SENT")
        with platform_admin_context():
            audit = AuditLogEntry.objects.filter(action=AuditLogEntry.ACTION_HIE_DISCLOSURE)
            self.assertEqual(audit.count(), 1)
            self.assertEqual(audit.get().field_diff["labels"], ["R", "PSY"])

    def send(self, consent_id):
        return self.client.post(
            reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
        )

    def test_a_failed_send_can_be_resent_and_a_correction_is_a_new_bundle(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.sequence(
                "POST",
                "/shr/bundles",
                (503, {"message": "upstream timeout"}),
                (200, {"mediator_id": "m-1", "status": "accepted"}),
                (200, {"mediator_id": "m-2", "status": "accepted"}),
            )
            failed = self.send(consent_id)
            self.assertEqual(failed.data["sends"][0]["status"], "FAILED", failed.data)
            with platform_admin_context():
                # Nothing was disclosed, so nothing is audited as a disclosure.
                self.assertFalse(
                    AuditLogEntry.objects.filter(
                        action=AuditLogEntry.ACTION_HIE_DISCLOSURE
                    ).exists()
                )
            resent = self.send(consent_id)
            self.assertEqual(resent.data["sends"][0]["status"], "SENT", resent.data)
            with platform_admin_context():
                DiagnosisCode.objects.filter(pk=self.dx.pk).update(status="RESOLVED")
            corrected = self.send(consent_id)
        posts = hie.call("POST", "/shr/bundles")
        self.assertEqual(len(posts), 3)
        first, second, third = (p[2]["json"]["id"] for p in posts)
        self.assertEqual(first, second)  # the resend is the same bundle
        self.assertNotEqual(second, third)  # the correction is a new one
        self.assertEqual(corrected.status_code, 200, corrected.data)
        with platform_admin_context():
            self.assertEqual(
                AuditLogEntry.objects.filter(action=AuditLogEntry.ACTION_HIE_DISCLOSURE).count(),
                2,
            )

    def test_a_queued_bundle_is_not_sent_after_the_client_withdraws(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        from unittest.mock import patch

        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            # The HIE is unreachable when the bundle is sent: it waits in the outbox.
            real_call = hie_api.call

            def bundles_down(method, path, **kwargs):
                if path == "/shr/bundles":
                    raise hie_api.HieNotConfigured("down for the test")
                return real_call(method, path, **kwargs)

            with patch("apps.dha_interop.hie_client.hie_api.call", side_effect=bundles_down):
                queued = self.send(consent_id)
        self.assertEqual(queued.data["sends"][0]["status"], "CACHED", queued.data)
        with platform_admin_context():
            capture_consent(
                self.patient,
                self.clinician,
                False,
                "v1",
                "wording",
                consent_type=HIE_MENTAL_HEALTH,
                decision="NO",
            )
        with platform_admin_context():
            # The send claimed the row for 10 minutes; the next drain comes after that.
            FhirResourceCache.objects.filter(related_object_id=consent_id).update(
                next_attempt_at=timezone.now()
            )
        with FakeHie() as hie:
            hie.on("POST", "/shr/bundles", {"mediator_id": "x", "status": "accepted"})
            hie_client.drain_outbox()
        self.assertEqual(hie.call("POST", "/shr/bundles"), [])
        with platform_admin_context():
            entry = FhirResourceCache.objects.get(related_object_id=consent_id)
            self.assertEqual(entry.status, "FAILED")
            self.assertIn("no longer agrees", entry.transmission_detail)
            self.assertFalse(
                AuditLogEntry.objects.filter(action=AuditLogEntry.ACTION_HIE_DISCLOSURE).exists()
            )

    def test_a_missing_psy_label_in_the_catalogue_blocks_sending(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            from django.core.cache import cache

            cache.delete("shr-security-labels")
            hie.on("GET", "/shr/security-labels", {"data": LABELS["data"][:2]})
            sent = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "send"]), {}, **self.auth
            )
        self.assertEqual(sent.status_code, 400)
        self.assertIn("PSY", sent.data["error"]["message"])

    def test_resend_and_refresh_take_the_consent_lock_and_reread_it(self):
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.on("POST", "/shr/consents/c-1/resend-otp", {"otp_record": "o-9"})
            hie.on("POST", "/shr/visits/v-1/refresh", {"consent_token": "token-2"})
            with platform_admin_context():
                consent = ShrConsent.objects.get(pk=consent_id)
                key = f"shr-consent:{consent.pk}"
                cache.add(key, "another-update")
                try:
                    for action in (shr.resend_otp, shr.refresh_token):
                        with self.assertRaises(shr.ShrError) as busy:
                            action(consent)
                        self.assertIn("already being updated", busy.exception.message)
                finally:
                    cache.delete(key)
                # A stale copy still says PENDING; the row says APPROVED.
                stale = ShrConsent.objects.get(pk=consent_id)
                stale.status = ShrConsent.STATUS_PENDING
                with self.assertRaises(shr.ShrError):
                    shr.resend_otp(stale)
                ShrConsent.objects.filter(pk=consent_id).update(status=ShrConsent.STATUS_CLOSED)
                with self.assertRaises(shr.ShrError):
                    shr.refresh_token(consent)  # this copy still says APPROVED
            self.assertEqual(hie.call("POST", "/shr/consents/c-1/resend-otp"), [])
            self.assertEqual(hie.call("POST", "/shr/visits/v-1/refresh"), [])

    def test_the_label_catalogue_can_be_read_fresh(self):
        with FakeHie() as hie:
            hie.on("GET", "/shr/security-labels", LABELS)
            with platform_admin_context():
                shr.label_catalogue(self.branch, self.org.id)
                shr.label_catalogue(self.branch, self.org.id)
                self.assertEqual(len(hie.call("GET", "/shr/security-labels")), 1)
                catalogue = shr.label_catalogue(self.branch, self.org.id, fresh=True)
        self.assertEqual(len(hie.call("GET", "/shr/security-labels")), 2)
        self.assertIn("PSY", catalogue)

    def test_reading_the_national_record_needs_a_puid_and_is_audited(self):
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.on("GET", "/shr/patient-records", {"resourceType": "Bundle", "type": "searchset"})
            refused = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "records"]), {}, **self.auth
            )
            self.assertEqual(refused.status_code, 400)
            with platform_admin_context():
                PractitionerCredential.objects.create(
                    organization=self.org, user=self.clinician, hwr_puid="TEST-PUID-1"
                )
            read = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "records"]),
                {"resources": ["Condition"]},
                format="json",
                **self.auth,
            )
        self.assertEqual(read.status_code, 200, read.data)
        call = hie.call("GET", "/shr/patient-records")[0][2]
        self.assertEqual(call["headers"]["X-Consent-Token"], "token-1")
        self.assertEqual(call["params"]["practitioner_id"], "TEST-PUID-1")
        with platform_admin_context():
            log = ShaTransactionLog.objects.filter(endpoint="/shr/patient-records").get()
            self.assertNotIn("searchset", json.dumps(log.response_payload))
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_VIEW, object_id=str(self.patient.id)
                ).exists()
            )

    def test_a_sent_bundle_is_confirmed_by_reading_its_resources_back(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with platform_admin_context():
            PractitionerCredential.objects.create(
                organization=self.org, user=self.clinician, hwr_puid="TEST-PUID-1"
            )
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.on("POST", "/shr/bundles", {"mediator_id": "m-1", "status": "accepted"})
            sent = self.send(consent_id)
            send = sent.data["sends"][0]
            self.assertIn("not yet confirmed", send["detail"])
            bundle = hie.call("POST", "/shr/bundles")[0][2]["json"]
            stored = {
                "resourceType": "Bundle",
                "type": "searchset",
                "entry": [{"resource": e["resource"]} for e in bundle["entry"]],
            }
            hie.on("GET", "/shr/patient-records", stored)
            confirmed = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "confirm"]),
                {"send": send["id"]},
                format="json",
                **self.auth,
            )
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.assertIsNotNone(confirmed.data["sends"][0]["confirmed_at"])
        reads = hie.call("GET", "/shr/patient-records")
        self.assertEqual(
            sorted(r[2]["params"]["resources"] for r in reads),
            ["Condition", "Encounter", "EpisodeOfCare"],
        )
        for read in reads:
            self.assertEqual(read[2]["params"]["practitioner_id"], "TEST-PUID-1")
            self.assertEqual(read[2]["headers"]["X-Consent-Token"], "token-1")
            self.assertTrue(read[2]["params"]["_id"])

    def test_a_send_with_no_answer_that_did_arrive_is_recorded_and_audited(self):
        self.consent_yes(HIE_GENERAL, HIE_MENTAL_HEALTH)
        with platform_admin_context():
            PractitionerCredential.objects.create(
                organization=self.org, user=self.clinician, hwr_puid="TEST-PUID-1"
            )
        with FakeHie() as hie:
            consent_id = self.open_visit(hie)
            hie.on("POST", "/shr/bundles", requests.ReadTimeout("no answer"))
            failed = self.send(consent_id).data["sends"][0]
            self.assertEqual(failed["status"], "FAILED")
            bundle = hie.call("POST", "/shr/bundles")[0][2]["json"]
            hie.on(
                "GET",
                "/shr/patient-records",
                {"entry": [{"resource": e["resource"]} for e in bundle["entry"]]},
            )
            checked = self.client.post(
                reverse("shr-consent-action", args=[consent_id, "confirm"]),
                {"send": failed["id"]},
                format="json",
                **self.auth,
            )
        self.assertEqual(checked.data["sends"][0]["status"], "SENT", checked.data)
        with platform_admin_context():
            self.assertEqual(
                AuditLogEntry.objects.filter(action=AuditLogEntry.ACTION_HIE_DISCLOSURE).count(),
                1,
            )

    def test_only_the_care_team_may_use_the_shr(self):
        with platform_admin_context():
            outsider = User.objects.create_user(
                email=f"x-{uuid.uuid4().hex[:6]}@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(outsider)[0]}"}
        response = self.client.get(reverse("shr-client", args=[self.patient.id]), **auth)
        self.assertEqual(response.status_code, 403)


class ShrOutboxTests(HieFixture):
    def test_only_shr_bundles_are_deliverable(self):
        with platform_admin_context():
            entry = hie_client.enqueue(self.org.id, "Patient", {"id": "1"}, "k-1")
            hie_client.deliver(entry)
        self.assertEqual(entry.status, "FAILED")
        self.assertIn("Shared Health Record", entry.transmission_detail)

    def test_unconfigured_hie_holds_the_bundle(self):
        with platform_admin_context():
            consent = ShrConsent.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.branch,
                episode=self.episode,
                cr_id=CR,
                visit_type="OP",
                requested_by=self.clinician,
                status=ShrConsent.STATUS_APPROVED,
            )
            for consent_type in (HIE_GENERAL, HIE_MENTAL_HEALTH):
                capture_consent(
                    self.patient,
                    self.clinician,
                    True,
                    "v1",
                    "wording",
                    consent_type=consent_type,
                    decision="YES",
                )
            entry = hie_client.enqueue(
                self.org.id,
                hie_client.SHR_BUNDLE,
                {"resourceType": "Bundle", "id": "b"},
                "k-2",
                related=("ShrConsent", consent.id),
            )
        with FakeHie(configured=False):
            with platform_admin_context():
                hie_client.deliver(entry)
        self.assertEqual(entry.status, "CACHED")
        self.assertIn("not configured", entry.transmission_detail)
        with platform_admin_context():
            self.assertEqual(FhirResourceCache.objects.get(pk=entry.pk).attempts, 0)


class ShrOutboxConnectivityTests(HieFixture):
    def queued(self, key):
        with platform_admin_context():
            consent = ShrConsent.objects.create(
                organization=self.org,
                patient=self.patient,
                branch=self.branch,
                episode=self.episode,
                cr_id=CR,
                visit_type="OP",
                requested_by=self.clinician,
                status=ShrConsent.STATUS_APPROVED,
            )
            for consent_type in (HIE_GENERAL, HIE_MENTAL_HEALTH):
                capture_consent(
                    self.patient,
                    self.clinician,
                    True,
                    "v1",
                    "wording",
                    consent_type=consent_type,
                    decision="YES",
                )
            return hie_client.enqueue(
                self.org.id,
                hie_client.SHR_BUNDLE,
                {"resourceType": "Bundle", "id": key},
                key,
                related=("ShrConsent", consent.id),
            )

    def test_a_bundle_that_never_left_is_queued_again_not_failed(self):
        entry = self.queued("b-unreachable")
        with FakeHie() as hie:
            hie.on("POST", "/shr/bundles", requests.ConnectTimeout("no route"))
            with platform_admin_context():
                hie_client.deliver(entry)
        self.assertEqual(entry.status, "RETRY")
        self.assertEqual(entry.attempts, 0)
        self.assertIsNotNone(entry.next_attempt_at)
        self.assertIn("Nothing was sent", entry.transmission_detail)

    def test_a_bundle_with_no_answer_asks_for_a_check_before_a_resend(self):
        entry = self.queued("b-no-answer")
        with FakeHie() as hie:
            hie.on("POST", "/shr/bundles", requests.ReadTimeout("no answer"))
            with platform_admin_context():
                hie_client.deliver(entry)
        self.assertEqual(len(hie.call("POST", "/shr/bundles")), 1)  # never repeated blind
        self.assertEqual(entry.status, "FAILED")
        self.assertIn("Confirm", entry.transmission_detail)


class ShrClaimTests(HieFixture):
    def test_a_queued_bundle_is_claimed_once_and_a_resend_does_not_unclaim_it(self):
        """Audit 2026-12-07: a click and the drain (or two clicks) both sent it."""
        with platform_admin_context():
            entry = hie_client.enqueue(
                self.org.id, hie_client.SHR_BUNDLE, {"resourceType": "Bundle"}, "k-claim"
            )
            self.assertIsNotNone(hie_client.claim(entry))
            self.assertIsNone(hie_client.claim(entry))
            # A second Send while the first is delivering queues the same row
            # without making it due again.
            again = hie_client.enqueue(
                self.org.id, hie_client.SHR_BUNDLE, {"resourceType": "Bundle"}, "k-claim"
            )
            self.assertEqual(again.pk, entry.pk)
            self.assertIsNone(hie_client.claim(again))


class FhirR4ConformanceShrExamplesTests(SimpleTestCase):
    """Published SHR examples (guide.md §3 item 8): a routine visit, an edge
    case (inpatient, substance use) and an omission. Each must be valid base
    R4 4.0.1 and conform to its Kenya Core profile."""

    def test_three_examples_are_r4_and_kenya_core_conformant(self):
        files = sorted(EXAMPLES.glob("shr-*.json"))
        self.assertGreaterEqual(len(files), 3)
        kinds = {f.name.split("-")[1] for f in files}
        self.assertTrue({"routine", "edge"} <= kinds and ({"omission", "refusal"} & kinds))
        for path in files:
            bundle = json.loads(path.read_text())
            self.assertEqual(validate_resource(bundle), [], path.name)
            self.assertEqual(shr.conformance_problems(bundle), [], path.name)
            for entry in bundle["entry"]:
                codes = {s["code"] for s in entry["resource"]["meta"]["security"]}
                self.assertTrue({"R", "PSY"} <= codes, path.name)

    def test_substance_use_example_carries_the_sud_label(self):
        bundle = json.loads((EXAMPLES / "shr-edge-inpatient-substance-use.json").read_text())
        for entry in bundle["entry"]:
            self.assertIn("SUD", {s["code"] for s in entry["resource"]["meta"]["security"]})
