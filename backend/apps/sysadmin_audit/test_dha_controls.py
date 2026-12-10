"""DHA gap register controls on the audit trail: G21 personal data kept only as
keyed fingerprints, G22 sealing, G24-G26 security events, G27 many-to-many
changes, G28 session / outcome / environment / service."""

import hashlib
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import OneTimePassword, Permission, Role, User
from apps.accounts.test_branch_access import BranchAccessTestCase
from apps.client_registry.models import EmergencyContact, Patient, PatientIdentifier
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from . import integrity
from .audit import write_event
from .models import AuditLogEntry, AuditSeal

WRONG_CODE = mock.patch(
    "apps.accounts.models.OneTimePassword.consume", return_value=OneTimePassword.RESULT_INCORRECT
)


def _entries(**filters):
    with platform_admin_context():
        return list(AuditLogEntry.objects.filter(**filters).order_by("timestamp"))


class PersonalDataFingerprintTests(TestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="pii-org", facility_type="CLINIC"
            )
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Amina",
                last_name="Wanjiru",
                gender="FEMALE",
                national_id="23456789",
                contact_phone="+254711000111",
                contact_email="amina@example.test",
                address="Plot 4, Thika Road",
            )

    def _diff(self, instance, action=AuditLogEntry.ACTION_CREATE):
        (entry,) = _entries(
            model=instance._meta.label_lower, object_id=str(instance.pk), action=action
        )
        return entry.field_diff

    def test_patient_identifiers_and_contacts_are_never_in_the_trail(self):
        diff = self._diff(self.patient)
        text = str(diff)
        for value in ("23456789", "+254711000111", "amina@example.test", "Thika Road"):
            self.assertNotIn(value, text)
        self.assertTrue(diff["national_id"]["new"].startswith("[personal data "))
        self.assertEqual(diff["first_name"]["new"], "Amina")  # names are not in scope

    def test_the_fingerprint_is_keyed_not_a_plain_hash(self):
        recorded = self._diff(self.patient)["national_id"]["new"]
        self.assertNotIn(hashlib.sha256(b"23456789").hexdigest()[:8], recorded)

    def test_a_changed_identifier_still_shows_as_changed(self):
        with platform_admin_context():
            self.patient.national_id = "34567890"
            self.patient.save()
        diff = self._diff(self.patient, AuditLogEntry.ACTION_UPDATE)
        self.assertNotEqual(diff["national_id"]["old"], diff["national_id"]["new"])
        self.assertNotIn("34567890", str(diff))

    def test_emergency_contact_and_identifier_rows(self):
        with platform_admin_context():
            contact = EmergencyContact.objects.create(
                organization=self.org,
                patient=self.patient,
                name="Grace",
                relationship="Sister",
                phone="+254722000222",
                id_number="11223344",
            )
            identifier = PatientIdentifier.objects.create(
                organization=self.org,
                patient=self.patient,
                kind=PatientIdentifier.KIND_NATIONAL_ID,
                value="23456789",
            )
        text = str(self._diff(contact))
        self.assertNotIn("+254722000222", text)
        self.assertNotIn("11223344", text)
        self.assertNotIn(identifier.value, str(self._diff(identifier)))


class RuntimeFieldTests(TestCase):
    @override_settings(ENVIRONMENT_NAME="live")
    def test_background_rows_carry_environment_service_and_outcome(self):
        entry = write_event(None, AuditLogEntry.ACTION_VIEW, "test.thing", "1")
        self.assertEqual(entry.environment, "live")
        self.assertEqual(entry.service, "background")
        self.assertEqual(entry.outcome, AuditLogEntry.OUTCOME_SUCCESS)


class SignInEventTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="evt-org", facility_type="CLINIC")
            self.user = User.objects.create_user(
                email="jane@evt.test",
                password="Correct!Horse99",  # pragma: allowlist secret
                organization=org,
                is_active=True,
            )

    def login(self, password):
        return self.client.post(
            reverse("auth-login"), {"email": "jane@evt.test", "password": password}
        )

    def test_failed_sign_in_carries_request_id_and_failure(self):
        response = self.login("wrong-password")
        (entry,) = _entries(action=AuditLogEntry.ACTION_LOGIN_FAILED)
        self.assertEqual(entry.request_id, response["X-Request-ID"])
        self.assertEqual(entry.outcome, AuditLogEntry.OUTCOME_FAILURE)
        self.assertEqual(entry.service, "api")

    def test_lockout_is_recorded_when_reached_and_while_locked(self):
        for _ in range(5):
            self.login("wrong-password")
        self.assertEqual(self.login("Correct!Horse99").status_code, 423)
        self.assertEqual(self.login("Correct!Horse99").status_code, 423)
        locked = _entries(action=AuditLogEntry.ACTION_ACCOUNT_LOCKED)
        self.assertEqual(
            [e.field_diff["state"]["new"] for e in locked], ["LOCKED", "REFUSED_WHILE_LOCKED"]
        )
        self.assertEqual(locked[0].actor_user_id, self.user.id)
        self.assertEqual(locked[0].outcome, AuditLogEntry.OUTCOME_DENIED)
        self.assertNotIn("Correct!Horse99", str(locked[0].field_diff))

    def test_a_wrong_code_is_mfa_failed_without_the_code(self):
        otp_token = self.login("Correct!Horse99").data["otp_token"]
        with WRONG_CODE:
            response = self.client.post(
                reverse("auth-login-verify-otp"), {"otp_token": otp_token, "otp": "123456"}
            )
        self.assertEqual(response.data["error"]["code"], "OTP_INCORRECT")
        (entry,) = _entries(action=AuditLogEntry.ACTION_MFA_FAILED)
        self.assertEqual(entry.field_diff["reason"]["new"], "INCORRECT")
        self.assertNotIn("123456", str(entry.field_diff))
        self.assertEqual(entry.outcome, AuditLogEntry.OUTCOME_FAILURE)

    def test_the_daily_code_cap_records_one_lockout(self):
        from apps.accounts.auth_views import OTP_FAILURES_PER_DAY

        otp_token = self.login("Correct!Horse99").data["otp_token"]
        with WRONG_CODE:
            for _ in range(OTP_FAILURES_PER_DAY + 2):
                self.client.post(
                    reverse("auth-login-verify-otp"), {"otp_token": otp_token, "otp": "000000"}
                )
        locked = _entries(action=AuditLogEntry.ACTION_ACCOUNT_LOCKED)
        self.assertEqual(len(locked), 1)
        self.assertEqual(locked[0].field_diff["reason"]["new"], "MFA_FAILURES")


class AccessDeniedAndSessionTests(BranchAccessTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.desk = self._user(
                "desk@cafric.test",
                [(Role.objects.get(name="Front Desk", organization__isnull=True), self.thika)],
            )

    def test_a_refused_request_is_access_denied_with_session(self):
        response = self.client.get(
            reverse("pharmacy-store-list"), **self.auth(self.desk, self.thika.id)
        )
        self.assertEqual(response.status_code, 403)
        (entry,) = _entries(action=AuditLogEntry.ACTION_ACCESS_DENIED)
        self.assertEqual(entry.outcome, AuditLogEntry.OUTCOME_DENIED)
        self.assertEqual(entry.actor_user_id, self.desk.id)
        self.assertEqual(entry.organization_id, self.org.id)
        self.assertEqual(entry.field_diff["method"]["new"], "GET")
        self.assertEqual(len(entry.session_id), 32)
        self.assertEqual(entry.request_id, response["X-Request-ID"])


class ManyToManyAuditTests(TestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="m2m-org", facility_type="CLINIC"
            )
            self.user = User.objects.create_user(
                email="m2m@org.test",
                password="Correct!Horse99",  # pragma: allowlist secret
                organization=self.org,
            )
            self.role = Role.objects.create(organization=self.org, name="Custom role")

    def _changes(self, instance):
        return [
            e.field_diff
            for e in _entries(model=instance._meta.label_lower, object_id=str(instance.pk))
            if any("_" in k and "." in k for k in e.field_diff)
        ]

    def test_role_grant_revoke_and_clear(self):
        with platform_admin_context():
            self.user.roles.add(self.role)
            self.user.roles.remove(self.role)
            self.user.roles.add(self.role)
            self.user.roles.clear()
        ops = [d["accounts.user_roles"]["new"] for d in self._changes(self.user)]
        self.assertEqual([o["operation"] for o in ops], ["ADD", "REMOVE", "ADD", "CLEAR"])
        self.assertTrue(all(o["ids"] == [str(self.role.pk)] for o in ops))

    def test_role_permission_change(self):
        with platform_admin_context():
            permission = Permission.objects.first()
            self.role.permissions.add(permission)
        (diff,) = self._changes(self.role)
        self.assertEqual(diff["accounts.role_permissions"]["new"]["ids"], [str(permission.pk)])


class AuditSealTests(TestCase):
    def setUp(self):
        self.t0 = timezone.now() - timedelta(hours=3)
        for minutes in (0, 1, 2):
            self._entry_at(self.t0 + timedelta(minutes=minutes))

    def _entry_at(self, when):
        with mock.patch("django.utils.timezone.now", return_value=when):
            return write_event(None, AuditLogEntry.ACTION_VIEW, "test.thing", str(when))

    def test_seal_then_verify(self):
        first = integrity.seal(now=self.t0 + integrity.SEAL_LAG + timedelta(minutes=5))
        self.assertEqual(first.entry_count, 3)
        self.assertIsNone(integrity.seal())  # nothing new
        self._entry_at(timezone.now() - timedelta(minutes=90))
        second = integrity.seal()
        self.assertEqual(second.entry_count, 1)
        self.assertEqual(second.prev_seal_hash, first.seal_hash)
        self.assertTrue(integrity.verify()["ok"])

    def test_rows_newer_than_the_lag_are_left_for_later(self):
        recent = write_event(None, AuditLogEntry.ACTION_VIEW, "test.thing", "recent")
        integrity.seal()
        last = AuditSeal.objects.order_by("-period_end").first()
        self.assertLess(last.period_end, recent.timestamp)

    def test_a_backdated_row_is_detected(self):
        integrity.seal()
        self._entry_at(self.t0 + timedelta(seconds=30))
        result = integrity.verify()
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["problem"], "rows do not match seal")

    def test_an_edited_row_is_detected(self):
        integrity.seal()
        table = AuditLogEntry._meta.db_table
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER auditlogentry_append_only")
            cursor.execute(f"UPDATE {table} SET actor_role = 'someone else'")
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER auditlogentry_append_only")
        self.assertFalse(integrity.verify()["ok"])

    def test_the_nightly_check_reads_each_seals_rows_within_the_cycle(self):
        integrity.seal()
        self._entry_at(self.t0 + timedelta(seconds=30))  # backdated into the seal
        seal_day = AuditSeal.objects.order_by("period_end").first().period_end.date()
        cycle = integrity.ROW_CYCLE_DAYS
        # Recent seals are always re-read.
        self.assertFalse(integrity.verify(full=False, today=seal_day)["ok"])
        # An older one only on its day of the cycle; its link is checked every night.
        later = seal_day + timedelta(days=cycle * 2 + 1)
        self.assertTrue(integrity.verify(full=False, today=later)["ok"])
        self.assertFalse(
            integrity.verify(full=False, today=seal_day + timedelta(days=cycle * 2))["ok"]
        )

    def test_a_rotated_key_still_verifies_old_seals(self):
        with override_settings(AUDIT_SEAL_KEY="old-key-0123456789abcdef0123456789"):
            integrity.seal()
        with override_settings(
            AUDIT_SEAL_KEY="new-key-0123456789abcdef0123456789",
            AUDIT_SEAL_PREVIOUS_KEYS="old-key-0123456789abcdef0123456789",
        ):
            self.assertTrue(integrity.verify()["ok"])
        with override_settings(AUDIT_SEAL_KEY="new-key-0123456789abcdef0123456789"):
            problems = integrity.verify()["problems"]
        self.assertEqual(problems[0]["problem"], "sealed under an unknown key")

    def test_seals_are_append_only(self):
        seal = integrity.seal()
        with self.assertRaises(PermissionError):
            seal.save()
        with self.assertRaises(PermissionError):
            AuditSeal.objects.all().delete()

    def test_a_failed_check_alerts_platform_admins(self):
        from apps.notifications.models import Notification

        with platform_admin_context():
            User.objects.create_superuser(
                email="root@platform.test",
                password="Correct!Horse99",  # pragma: allowlist secret
            )
        integrity.seal()
        self._entry_at(self.t0 + timedelta(seconds=30))
        from .tasks import verify_audit_trail

        self.assertFalse(verify_audit_trail()["ok"])
        with platform_admin_context():
            self.assertTrue(
                Notification.objects.filter(title="Audit trail integrity check failed").exists()
            )
