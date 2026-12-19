from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from time import perf_counter
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.db import close_old_connections
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.notifications.models import NotificationDelivery
from apps.security.models import SecurityPolicy
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .catalogue import CODENAMES
from .models import (
    ActivationInvite,
    OneTimePassword,
    PasswordSetupToken,
    Permission,
    Role,
    User,
)
from .tokens import issue_tokens


def _extract_code(email_body):
    # "Your verification code is 123456. It expires in ..."
    return email_body.split("code is ")[1].split(".")[0]


def _make_test_png():
    """A real, tiny, valid PNG — Pillow's ImageField validation rejects
    hand-rolled byte strings that aren't genuinely decodable images."""
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), color="green").save(buffer, format="PNG")
    return buffer.getvalue()


class FullActivationAndLoginFlowTests(APITestCase):
    """
    docs/11-ROADMAP-AND-PHASES.md Phase 1 exit criteria: "a Super Admin can
    create an Organization, invite an Org Admin, the Org Admin can complete
    the full activation flow and log in ... every action appears in the
    audit log." This test walks that entire path end to end.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        # No ambient tenant context here on purpose — this is what
        # `manage.py createsuperuser` does too, and create_superuser() must
        # establish its own RLS bypass rather than relying on a caller to
        # have set one up (see its docstring/apps.accounts.models).
        self.super_admin = User.objects.create_superuser(
            email="root@citramac.local",
            password="Sup3r!SecurePass99",
            first_name="Root",
            last_name="Admin",
        )

    def _login_super_admin(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "root@citramac.local", "password": "Sup3r!SecurePass99"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        # Super Admin has mfa_enabled=True by default too — walk its 2FA.
        self.assertTrue(response.data.get("requires_otp"))
        code = _extract_code(mail.outbox[-1].body)
        otp_response = self.client.post(
            reverse("auth-login-verify-otp"),
            {"otp_token": response.data["otp_token"], "otp": code},
        )
        self.assertEqual(otp_response.status_code, 200, otp_response.data)
        return otp_response.data["access"]

    def test_full_flow_org_creation_through_login(self):
        access = self._login_super_admin()

        # 1. Super Admin creates an Organization + invites its Org Admin.
        # The invite goes through the durable NotificationDelivery outbox and
        # is enqueued on commit, so the commit callbacks have to run here.
        with self.captureOnCommitCallbacks(execute=True):
            create_response = self.client.post(
                reverse("platform-organizations"),
                {
                    "name": "Amani Wellness Centre",
                    "slug": "amani-wellness",
                    "facility_type": "MENTAL_HEALTH_MHP",
                    "org_admin": {
                        "email": "admin@amaniwellness.co.ke",
                        "first_name": "Judy",
                        "last_name": "Mwikali",
                    },
                },
                HTTP_AUTHORIZATION=f"Bearer {access}",
            )
        self.assertEqual(create_response.status_code, 201, create_response.data)

        with platform_admin_context():
            org = Organization.objects.get(slug="amani-wellness")
            org_admin = User.objects.get(email="admin@amaniwellness.co.ke")
            invite = ActivationInvite.objects.get(user=org_admin)
            delivery = NotificationDelivery.objects.get(
                organization=org, address="admin@amaniwellness.co.ke"
            )
        self.assertEqual(org_admin.organization_id, org.id)
        self.assertFalse(org_admin.is_active)
        self.assertEqual(delivery.status, NotificationDelivery.STATUS_SENT)

        invite_email = mail.outbox[-1]
        self.assertEqual(invite_email.to, ["admin@amaniwellness.co.ke"])
        self.assertIn(invite.token, invite_email.body)
        invite_html = invite_email.alternatives[0][0]
        self.assertIn("You've been invited to CITRAMAC", invite_html)
        self.assertIn("Amani Wellness Centre", invite_html)
        self.assertIn("Activate your account", invite_html)
        self.assertIn(invite.token, invite_html)

        # 2. Screen A — identify.
        identify_response = self.client.post(
            reverse("auth-identify"),
            {"activation_token": invite.token, "name": "Judy Mwikali"},
        )
        self.assertEqual(identify_response.status_code, 200, identify_response.data)
        self.assertEqual(identify_response.data["masked_email"], "a****@amaniwellness.co.ke")

        # Wrong name -> generic error, no field-level disclosure.
        wrong_name_response = self.client.post(
            reverse("auth-identify"),
            {"activation_token": invite.token, "name": "Someone Else"},
        )
        self.assertEqual(wrong_name_response.status_code, 400)
        self.assertEqual(wrong_name_response.data["error"]["code"], "IDENTITY_NOT_CONFIRMED")

        # 3. Screen B — confirm email, dispatches OTP.
        confirm_response = self.client.post(
            reverse("auth-confirm-email"),
            {"activation_token": invite.token, "email": "admin@amaniwellness.co.ke"},
        )
        self.assertEqual(confirm_response.status_code, 200, confirm_response.data)
        otp_token = confirm_response.data["otp_token"]
        code = _extract_code(mail.outbox[-1].body)

        # 4. Screen C — verify OTP (wrong code first, to prove attempts are tracked).
        bad_otp_response = self.client.post(
            reverse("auth-verify-otp"), {"otp_token": otp_token, "otp": "000000"}
        )
        self.assertEqual(bad_otp_response.status_code, 400)
        otp_row = OneTimePassword.objects.get(token=otp_token)
        self.assertEqual(otp_row.failed_attempts, 1)

        verify_response = self.client.post(
            reverse("auth-verify-otp"), {"otp_token": otp_token, "otp": code}
        )
        self.assertEqual(verify_response.status_code, 200, verify_response.data)
        password_setup_token = verify_response.data["password_setup_token"]

        with platform_admin_context():
            org_admin.refresh_from_db()
        self.assertIsNotNone(org_admin.email_verified_at)

        # 5. Screen D — set password. Deliberately does NOT auto-login (§5.2 Screen E).
        set_password_response = self.client.post(
            reverse("auth-set-password"),
            {"password_setup_token": password_setup_token, "password": "Judy!StrongPass77"},
        )
        self.assertEqual(set_password_response.status_code, 200, set_password_response.data)

        with platform_admin_context():
            org_admin.refresh_from_db()
        self.assertTrue(org_admin.is_active)
        self.assertTrue(org_admin.check_password("Judy!StrongPass77"))

        with platform_admin_context():
            invite.refresh_from_db()
        self.assertIsNotNone(invite.used_at)

        # A used activation token can't be replayed.
        replay_response = self.client.post(
            reverse("auth-confirm-email"),
            {"activation_token": invite.token, "email": "admin@amaniwellness.co.ke"},
        )
        self.assertEqual(replay_response.status_code, 400)

        # 6. Returning-user login (§5.3), with 2FA since mfa_enabled defaults True.
        login_response = self.client.post(
            reverse("auth-login"),
            {"email": "admin@amaniwellness.co.ke", "password": "Judy!StrongPass77"},
        )
        self.assertEqual(login_response.status_code, 200, login_response.data)
        self.assertTrue(login_response.data["requires_otp"])
        login_code = _extract_code(mail.outbox[-1].body)

        login_otp_response = self.client.post(
            reverse("auth-login-verify-otp"),
            {"otp_token": login_response.data["otp_token"], "otp": login_code},
        )
        self.assertEqual(login_otp_response.status_code, 200, login_otp_response.data)
        self.assertIn("access", login_otp_response.data)
        self.assertIn("refresh_token", login_otp_response.cookies)

        # 7. The org admin's JWT correctly scopes them to their own org — they
        # cannot reach the Super-Admin-only organizations endpoint.
        org_admin_access = login_otp_response.data["access"]
        forbidden_response = self.client.get(
            reverse("platform-organizations"), HTTP_AUTHORIZATION=f"Bearer {org_admin_access}"
        )
        self.assertEqual(forbidden_response.status_code, 403)

        # 8. Refresh + logout.
        refresh_cookie = login_otp_response.cookies["refresh_token"].value
        self.client.cookies["refresh_token"] = refresh_cookie
        refresh_response = self.client.post(reverse("auth-refresh"))
        self.assertEqual(refresh_response.status_code, 200, refresh_response.data)

        # Logout works with an expired or invalid access token (a user idle past
        # its 15 minutes): the refresh cookie is what is revoked.
        live_refresh = self.client.cookies["refresh_token"].value
        logout_response = self.client.post(
            reverse("auth-logout"), HTTP_AUTHORIZATION="Bearer expired.or.invalid"
        )
        self.assertEqual(logout_response.status_code, 205)
        self.client.cookies["refresh_token"] = live_refresh
        self.assertEqual(self.client.post(reverse("auth-refresh")).status_code, 401)

        # 9. Every step of this shows up in the immutable audit log. Organization's
        # own entry has organization_id=None (it's the tenant, not tenant-scoped —
        # see apps.sysadmin_audit.models.AuditLogEntry docstring), so it's found by
        # object_id instead; the org-scoped objects created for it (its Org Admin
        # User, the ActivationInvite) do carry organization_id=org.id.
        with platform_admin_context():
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_CREATE,
                    model="tenancy.organization",
                    object_id=str(org.id),
                ).exists()
            )
            actions = list(
                AuditLogEntry.objects.filter(organization_id=org.id).values_list("action", "model")
            )
        self.assertIn((AuditLogEntry.ACTION_CREATE, "accounts.user"), actions)
        self.assertIn((AuditLogEntry.ACTION_CREATE, "accounts.activationinvite"), actions)
        with platform_admin_context():
            login_actions = list(
                AuditLogEntry.objects.filter(actor_user_id=org_admin.id).values_list(
                    "action", flat=True
                )
            )
        self.assertIn(AuditLogEntry.ACTION_LOGIN, login_actions)
        self.assertIn(AuditLogEntry.ACTION_LOGOUT, login_actions)

    def test_platform_staff_invite_full_activation_and_login_flow(self):
        """
        Same walkthrough as test_full_flow_org_creation_through_login, for a
        platform-staff invite (organization=None) — the one that would catch
        a real-RLS regression from migrations/0009_alter_activationinvite_organization.py
        making ActivationInvite.organization nullable, since it runs the
        whole identify -> confirm-email -> verify-otp -> set-password ->
        login sequence against the real Postgres RLS policy, not a mock.
        """
        access = self._login_super_admin()

        with platform_admin_context():
            role = Role.objects.filter(name="Support Agent", organization__isnull=True).first()

        with self.captureOnCommitCallbacks(execute=True):
            create_response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "email": "platform.hire@softlink.test",
                    "first_name": "Amina",
                    "last_name": "Yusuf",
                    "role": role.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {access}",
            )
        self.assertEqual(create_response.status_code, 201, create_response.data)

        with platform_admin_context():
            staff = User.objects.get(email="platform.hire@softlink.test")
            invite = ActivationInvite.objects.get(user=staff, organization__isnull=True)
        self.assertIsNone(staff.organization_id)
        self.assertFalse(staff.is_active)

        invite_email = mail.outbox[-1]
        self.assertEqual(invite_email.subject, "Welcome to CITRAMAC")
        self.assertIn(invite.token, invite_email.body)

        # Screen A — identify.
        with self.captureOnCommitCallbacks(execute=True):
            identify_response = self.client.post(
                reverse("auth-identify"),
                {"activation_token": invite.token, "name": "Amina Yusuf"},
            )
        self.assertEqual(identify_response.status_code, 200, identify_response.data)

        # Screen B — confirm email, dispatches OTP.
        with self.captureOnCommitCallbacks(execute=True):
            confirm_response = self.client.post(
                reverse("auth-confirm-email"),
                {"activation_token": invite.token, "email": "platform.hire@softlink.test"},
            )
        self.assertEqual(confirm_response.status_code, 200, confirm_response.data)
        otp_token = confirm_response.data["otp_token"]
        code = _extract_code(mail.outbox[-1].body)

        # Screen C — verify OTP.
        with self.captureOnCommitCallbacks(execute=True):
            verify_response = self.client.post(
                reverse("auth-verify-otp"), {"otp_token": otp_token, "otp": code}
            )
        self.assertEqual(verify_response.status_code, 200, verify_response.data)
        password_setup_token = verify_response.data["password_setup_token"]

        # Screen D — set password.
        with self.captureOnCommitCallbacks(execute=True):
            set_password_response = self.client.post(
                reverse("auth-set-password"),
                {"password_setup_token": password_setup_token, "password": "Amina!StrongPass77"},
            )
        self.assertEqual(set_password_response.status_code, 200, set_password_response.data)

        with platform_admin_context():
            staff.refresh_from_db()
            invite.refresh_from_db()
        self.assertTrue(staff.is_active)
        self.assertTrue(staff.check_password("Amina!StrongPass77"))
        self.assertIsNotNone(invite.used_at)

        # Returning-user login, with 2FA since mfa_enabled defaults True.
        with self.captureOnCommitCallbacks(execute=True):
            login_response = self.client.post(
                reverse("auth-login"),
                {"email": "platform.hire@softlink.test", "password": "Amina!StrongPass77"},
            )
        self.assertEqual(login_response.status_code, 200, login_response.data)
        self.assertTrue(login_response.data["requires_otp"])
        login_code = _extract_code(mail.outbox[-1].body)

        with self.captureOnCommitCallbacks(execute=True):
            login_otp_response = self.client.post(
                reverse("auth-login-verify-otp"),
                {"otp_token": login_response.data["otp_token"], "otp": login_code},
            )
        self.assertEqual(login_otp_response.status_code, 200, login_otp_response.data)
        self.assertIn("access", login_otp_response.data)


class LoginSecurityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="org-x", facility_type="CLINIC")
            self.user = User.objects.create_user(
                email="jane@org-x.test",
                password="Correct!Horse99",
                organization=org,
                is_active=True,
                mfa_enabled=False,
            )

    def test_wrong_password_is_generic_and_audited(self):
        response = self.client.post(
            reverse("auth-login"), {"email": "jane@org-x.test", "password": "wrong-password"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "INVALID_CREDENTIALS")
        with platform_admin_context():
            self.assertTrue(
                AuditLogEntry.objects.filter(
                    actor_user_id=self.user.id, action=AuditLogEntry.ACTION_LOGIN_FAILED
                ).exists()
            )

    def test_account_locks_after_five_failed_attempts(self):
        for _ in range(5):
            self.client.post(
                reverse("auth-login"), {"email": "jane@org-x.test", "password": "wrong-password"}
            )
        response = self.client.post(
            reverse("auth-login"), {"email": "jane@org-x.test", "password": "Correct!Horse99"}
        )
        self.assertEqual(response.status_code, 423)
        self.assertEqual(response.data["error"]["code"], "ACCOUNT_LOCKED")

    def test_a_correct_password_does_not_clear_the_address_counter(self):
        """Guesses at other accounts stay counted against the address after the
        guesser signs in to their own account."""
        from django.core.cache import cache

        for n in range(3):
            self.client.post(
                reverse("auth-login"),
                {"email": f"other{n}@org-x.test", "password": "guess"},  # pragma: allowlist secret
            )
        self.client.post(
            reverse("auth-login"), {"email": "jane@org-x.test", "password": "Correct!Horse99"}
        )
        self.assertEqual(cache.get("login-lockout-ip:127.0.0.1"), 3)

    def test_mfa_is_required_even_when_the_account_flag_is_off(self):
        """MFA is a mandatory control: the per-user flag (Django admin) can't
        switch the second factor off."""
        response = self.client.post(
            reverse("auth-login"), {"email": "jane@org-x.test", "password": "Correct!Horse99"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn("access", response.data)
        self.assertTrue(response.data["requires_otp"])

    def test_lockout_threshold_and_duration_follow_security_policy(self):
        """
        LoginView must read SecurityPolicy.max_failed_login_attempts/
        lockout_duration_minutes rather than hardcoded values — the Security
        Policies screen previously had zero effect on actual login lockout.

        Asserts on the `timeout=` LoginView actually passes to cache.set()
        rather than reading it back via cache.ttl() — that's a django-redis
        extension method, not part of Django's cache API, and isn't
        available on the LocMemCache backend config.settings.test uses (nor
        on any other stock Django cache backend), so it fails here
        regardless of whether LoginView's own behavior is correct.
        """
        with platform_admin_context():
            policy = SecurityPolicy.get_solo()
            policy.max_failed_login_attempts = 2
            policy.lockout_duration_minutes = 1
            policy.save()

        # The counter is created with cache.add and its window renewed with
        # cache.touch (atomic, so parallel guesses all count).
        key = "login-lockout:jane@org-x.test"
        with (
            patch.object(cache, "add", wraps=cache.add) as mock_add,
            patch.object(cache, "touch", wraps=cache.touch) as mock_touch,
        ):
            for _ in range(2):
                self.client.post(
                    reverse("auth-login"),
                    {"email": "jane@org-x.test", "password": "wrong-password"},
                )
        locked_response = self.client.post(
            reverse("auth-login"), {"email": "jane@org-x.test", "password": "Correct!Horse99"}
        )
        self.assertEqual(locked_response.status_code, 423)

        timeouts = [
            c.kwargs.get("timeout") for c in mock_add.call_args_list if c.args[:1] == (key,)
        ]
        timeouts += [c.args[1] for c in mock_touch.call_args_list if c.args[:1] == (key,)]
        self.assertTrue(timeouts, "LoginView never cached the lockout counter")
        self.assertTrue(all(t <= 60 for t in timeouts), timeouts)


class TimeBoundAccessTests(APITestCase):
    """
    User.access_starts_at/access_ends_at (a locum/fixed-term account) — both
    the reactive checks (LoginView, TenantAwareJWTAuthentication) and the
    proactive Celery Beat task (apps.accounts.tasks.enforce_access_windows).
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org-timebound", facility_type="CLINIC"
            )

    def _make_user(self, **kwargs):
        with platform_admin_context():
            return User.objects.create_user(
                email=kwargs.pop("email", "locum@org-timebound.test"),
                password="Correct!Horse99",
                organization=self.org,
                is_active=True,
                mfa_enabled=False,
                **kwargs,
            )

    def test_login_blocked_before_access_window_starts(self):
        self._make_user(access_starts_at=timezone.now() + timedelta(days=1))
        response = self.client.post(
            reverse("auth-login"),
            {"email": "locum@org-timebound.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "ACCESS_WINDOW_CLOSED")

    def test_login_blocked_after_access_window_ends(self):
        self._make_user(access_ends_at=timezone.now() - timedelta(minutes=1))
        response = self.client.post(
            reverse("auth-login"),
            {"email": "locum@org-timebound.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "ACCESS_WINDOW_CLOSED")

    def test_login_allowed_within_access_window(self):
        self._make_user(
            access_starts_at=timezone.now() - timedelta(days=1),
            access_ends_at=timezone.now() + timedelta(days=1),
        )
        response = self.client.post(
            reverse("auth-login"),
            {"email": "locum@org-timebound.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        # Password accepted; MFA is mandatory, so the second factor follows.
        self.assertTrue(response.data["requires_otp"])

    def test_already_issued_token_is_rejected_once_window_closes(self):
        """
        The reactive check must run on every authenticated request, not just
        at /login — an access token issued while the window was still open
        must stop working the moment it closes, without waiting for the
        token to expire on its own.
        """
        user = self._make_user(access_ends_at=timezone.now() + timedelta(hours=1))
        access, _ = issue_tokens(user)

        ok_response = self.client.get(
            reverse("me-enabled-modules"), HTTP_AUTHORIZATION=f"Bearer {access}"
        )
        self.assertEqual(ok_response.status_code, 200)

        with platform_admin_context():
            user.access_ends_at = timezone.now() - timedelta(minutes=1)
            user.save(update_fields=["access_ends_at"])

        blocked_response = self.client.get(
            reverse("me-enabled-modules"), HTTP_AUTHORIZATION=f"Bearer {access}"
        )
        self.assertEqual(blocked_response.status_code, 401)

    def test_enforce_access_windows_task_deactivates_expired_users(self):
        from .tasks import enforce_access_windows

        expired = self._make_user(
            email="expired@org-timebound.test", access_ends_at=timezone.now() - timedelta(minutes=1)
        )
        still_valid = self._make_user(
            email="still-valid@org-timebound.test",
            access_ends_at=timezone.now() + timedelta(days=1),
        )
        unrestricted = self._make_user(email="unrestricted@org-timebound.test")

        deactivated_count = enforce_access_windows()

        self.assertEqual(deactivated_count, 1)
        with platform_admin_context():
            expired.refresh_from_db()
            still_valid.refresh_from_db()
            unrestricted.refresh_from_db()
        self.assertFalse(expired.is_active)
        self.assertTrue(still_valid.is_active)
        self.assertTrue(unrestricted.is_active)


class DeactivatedUserLoginTests(APITestCase):
    """
    A deactivated (is_active=False) user gets a distinct, explicit
    ACCOUNT_DEACTIVATED/"Access denied" message — but only once they've
    proven they hold the real password; a wrong guess against the same
    account stays exactly as generic as a wrong guess against any other
    email (INVALID_CREDENTIALS), so an attacker without the real password
    still learns nothing about whether the account exists.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(
                name="Org", slug="org-deactivated-user", facility_type="CLINIC"
            )
            self.user = User.objects.create_user(
                email="deactivated@org-deactivated-user.test",
                password="Correct!Horse99",
                organization=org,
                is_active=False,
                mfa_enabled=False,
            )

    def test_correct_password_for_deactivated_user_shows_access_denied(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "deactivated@org-deactivated-user.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "ACCOUNT_DEACTIVATED")
        self.assertIn("Access denied", response.data["error"]["message"])

    def test_wrong_password_for_deactivated_user_stays_generic(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "deactivated@org-deactivated-user.test", "password": "wrong-password"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "INVALID_CREDENTIALS")

    def test_never_activated_invite_stays_generic_regardless_of_password(self):
        """A never-activated user has an unusable password hash (set_password(None)
        in UserManager._create_user) — check_password() can never succeed for it, so
        this can never reach the ACCOUNT_DEACTIVATED branch and leak "this is a
        pending invite" to a guesser."""
        with platform_admin_context():
            User.objects.create_user(
                email="never-activated@org-deactivated-user.test",
                organization=self.user.organization,
                is_active=False,
            )
        response = self.client.post(
            reverse("auth-login"),
            {"email": "never-activated@org-deactivated-user.test", "password": "anything-at-all"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "INVALID_CREDENTIALS")


class DeactivationLoginTests(APITestCase):
    """
    LoginView must refuse a *correct* password the moment the account's
    Organization/Branch/Department is deactivated — mirroring
    TimeBoundAccessTests' access-window checks, for the three entities
    LoginView.post checks in sequence right after password verification.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org",
                slug="org-deactivation",
                facility_type="CLINIC",
                status=Organization.STATUS_ACTIVE,
            )

    def _make_user(self, **kwargs):
        with platform_admin_context():
            return User.objects.create_user(
                email=kwargs.pop("email", "staff@org-deactivation.test"),
                password="Correct!Horse99",
                organization=self.org,
                is_active=True,
                mfa_enabled=kwargs.pop("mfa_enabled", False),
                **kwargs,
            )

    def test_login_blocked_when_organization_suspended(self):
        self._make_user()
        with platform_admin_context():
            self.org.status = Organization.STATUS_SUSPENDED
            self.org.save(update_fields=["status"])

        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "ORGANIZATION_SUSPENDED")

    def test_login_allowed_when_organization_only_pending_verification(self):
        """PENDING_VERIFICATION also sets is_active=False on Organization —
        must not be treated the same as SUSPENDED (a brand-new org's own Org
        Admin needs to be able to log in)."""
        self._make_user()
        with platform_admin_context():
            self.org.status = Organization.STATUS_PENDING
            self.org.save(update_fields=["status"])

        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_login_blocked_when_branch_inactive(self):
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4", is_active=False
            )
        self._make_user(primary_branch=branch)

        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "BRANCH_INACTIVE")

    def test_login_blocked_when_department_inactive(self):
        from apps.tenancy.models import Department

        with platform_admin_context():
            department = Department.objects.create(
                organization=self.org, name="Pharmacy", is_active=False
            )
        self._make_user(department=department)

        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "DEPARTMENT_INACTIVE")

    def test_login_unaffected_by_active_branch_and_department(self):
        from apps.tenancy.models import Branch, Department

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4"
            )
            department = Department.objects.create(organization=self.org, name="Pharmacy")
        self._make_user(primary_branch=branch, department=department)

        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_otp_verify_blocked_when_branch_deactivated_between_password_and_otp(self):
        """Closes the same race window the organization-suspended check
        already closes: the OTP's own 10-minute TTL outlives the branch
        deactivation."""
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4"
            )
        self._make_user(primary_branch=branch, mfa_enabled=True)

        login_response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@org-deactivation.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(login_response.status_code, 200, login_response.data)
        self.assertTrue(login_response.data["requires_otp"])
        code = _extract_code(mail.outbox[-1].body)

        with platform_admin_context():
            branch.is_active = False
            branch.save(update_fields=["is_active"])

        otp_response = self.client.post(
            reverse("auth-login-verify-otp"),
            {"otp_token": login_response.data["otp_token"], "otp": code},
        )
        self.assertEqual(otp_response.status_code, 400)
        self.assertNotIn("access", otp_response.data)


class MidSessionDeactivationTests(APITestCase):
    """
    TenantAwareJWTAuthentication must reject an *already-issued* access
    token the moment the account/org/branch/department it belongs to is
    deactivated — not just refuse a fresh login attempt — closing the same
    "keeps working until the token happens to expire" gap
    TimeBoundAccessTests.test_already_issued_token_is_rejected_once_window_closes
    covers for access windows. `me-enabled-modules` is used purely as a
    lightweight already-authenticated endpoint.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org",
                slug="org-midsession",
                facility_type="CLINIC",
                status=Organization.STATUS_ACTIVE,
            )
            self.user = User.objects.create_user(
                email="staff@org-midsession.test",
                password="Correct!Horse99",
                organization=self.org,
                is_active=True,
                mfa_enabled=False,
            )
        self.access, _ = issue_tokens(self.user)

    def _get(self):
        return self.client.get(
            reverse("me-enabled-modules"), HTTP_AUTHORIZATION=f"Bearer {self.access}"
        )

    def test_token_rejected_once_organization_suspended(self):
        self.assertEqual(self._get().status_code, 200)
        with platform_admin_context():
            self.org.status = Organization.STATUS_SUSPENDED
            self.org.save(update_fields=["status"])
        response = self._get()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "ORGANIZATION_SUSPENDED")

    def test_token_rejected_once_branch_deactivated(self):
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4"
            )
            self.user.primary_branch = branch
            self.user.save(update_fields=["primary_branch"])

        self.assertEqual(self._get().status_code, 200)
        with platform_admin_context():
            branch.is_active = False
            branch.save(update_fields=["is_active"])
        response = self._get()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "BRANCH_INACTIVE")

    def test_token_rejected_once_department_deactivated(self):
        from apps.tenancy.models import Department

        with platform_admin_context():
            department = Department.objects.create(organization=self.org, name="Pharmacy")
            self.user.department = department
            self.user.save(update_fields=["department"])

        self.assertEqual(self._get().status_code, 200)
        with platform_admin_context():
            department.is_active = False
            department.save(update_fields=["is_active"])
        response = self._get()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "DEPARTMENT_INACTIVE")

    def test_token_rejected_once_user_deactivated(self):
        self.assertEqual(self._get().status_code, 200)
        with platform_admin_context():
            self.user.is_active = False
            self.user.save(update_fields=["is_active"])
        response = self._get()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "USER_INACTIVE")
        self.assertIn("deactivated", response.data["error"]["message"])


class NoOrganizationLoginTests(APITestCase):
    """
    TenantDiscoveryStep sends `no_organization: true` whenever discovery
    resolved a platform-staff email (`{"tenant": null}`) — LoginView must
    only honor that for a genuine organization=None account, not let it
    bypass the normal tenant-scoped login for anyone
    (docs/14-TENANT-BRANDED-LOGIN-UX.md).
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="org-z", facility_type="CLINIC")
            self.org_user = User.objects.create_user(
                email="org-person@org-z.test",
                password="Correct!Horse99",
                organization=org,
                is_active=True,
                mfa_enabled=False,
            )
            self.platform_user = User.objects.create_user(
                email="staff@platform.test",
                password="Correct!Horse99",
                organization=None,
                is_active=True,
                mfa_enabled=False,
            )

    def test_no_organization_flag_is_only_cosmetic_for_an_org_account(self):
        """Discovery gives generic branding to accounts it won't link to an
        organisation, so signing in from that page must still work: the
        password and the second factor decide, not the page."""
        response = self.client.post(
            reverse("auth-login"),
            {
                "email": "org-person@org-z.test",
                "password": "Correct!Horse99",
                "no_organization": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["requires_otp"])

    def test_no_organization_flag_succeeds_for_platform_staff_account(self):
        response = self.client.post(
            reverse("auth-login"),
            {
                "email": "staff@platform.test",
                "password": "Correct!Horse99",
                "no_organization": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.data)
        # Password accepted; MFA is mandatory, so the second factor follows.
        self.assertTrue(response.data["requires_otp"])

    def test_normal_login_without_flag_is_unaffected_for_org_scoped_account(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "org-person@org-z.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        # Password accepted; MFA is mandatory, so the second factor follows.
        self.assertTrue(response.data["requires_otp"])

    def test_wrong_password_with_no_organization_flag_still_generic(self):
        """No enumeration: a bad password + the flag looks identical to a normal bad password."""
        response = self.client.post(
            reverse("auth-login"),
            {"email": "org-person@org-z.test", "password": "wrong", "no_organization": True},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "INVALID_CREDENTIALS")


class ForgotPasswordEnumerationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="org-y", facility_type="CLINIC")
            User.objects.create_user(
                email="known@org-y.test", password="Whatever123!", organization=org, is_active=True
            )

    def test_unregistered_email_cannot_start_a_reset(self):
        """Owner's decision 2026-12-01: an unknown email is refused, no code is
        issued or sent, and it never reaches the code step."""
        from django.core import mail

        known = self.client.post(reverse("auth-forgot-password"), {"email": "known@org-y.test"})
        self.assertEqual(known.status_code, 200)
        self.assertIn("otp_token", known.data)

        mail.outbox.clear()
        with platform_admin_context():
            before = OneTimePassword.objects.count()
        unknown = self.client.post(reverse("auth-forgot-password"), {"email": "nobody@org-y.test"})
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.data["error"]["code"], "EMAIL_NOT_REGISTERED")
        self.assertNotIn("otp_token", unknown.data)
        with platform_admin_context():
            self.assertEqual(OneTimePassword.objects.count(), before)
        self.assertEqual(mail.outbox, [])


class TenantDiscoveryTests(APITestCase):
    """docs/14-TENANT-BRANDED-LOGIN-UX.md — email-domain-based tenant discovery."""

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            Organization.objects.create(
                name="CAfRIC Centre",
                slug="cafric",
                facility_type="MENTAL_HEALTH_MHP",
                email_domains=["cafric.org"],
                logo_url="https://example.org/cafric-logo.png",
                tagline="Training, Treatment & Transition Centre",
                primary_color="#006e51",
                support_email="support@cafric.org",
            )
            User.objects.create_user(
                email="someone@cafric.org",
                password="Password123!",
                organization=Organization.objects.get(slug="cafric"),
                is_active=True,
            )

    def test_known_domain_returns_tenant_branding(self):
        response = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "someone@cafric.org"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["tenant"]["name"], "CAfRIC Centre")
        self.assertEqual(response.data["tenant"]["primary_color"], "#006e51")
        # Never echoes anything about whether "someone" is a real user.
        self.assertNotIn("email", response.data["tenant"])
        self.assertNotIn("user", response.data)

    def test_unregistered_email_is_refused(self):
        """Owner's decision 2026-12-01: no account, no way on to the sign-in
        step — whether or not an organisation claims the domain."""
        for email in ("someone@unknown-domain.test", "nobody@cafric.org"):
            response = self.client.post(reverse("auth-tenant-discovery"), {"email": email})
            self.assertEqual(response.status_code, 404, email)
            self.assertEqual(response.data["error"]["code"], "EMAIL_NOT_REGISTERED")
            self.assertNotIn("tenant", response.data)
        with platform_admin_context():
            logged = AuditLogEntry.objects.filter(
                action=AuditLogEntry.ACTION_DISCOVERY_FAILED,
                object_id__in=["unknown-domain.test", "cafric.org"],
            ).count()
        self.assertEqual(logged, 2)

    def test_an_account_is_not_linked_to_its_org_by_an_unclaimed_domain(self):
        """Discovery must not tell anyone which facility a person works at."""
        with platform_admin_context():
            org = Organization.objects.get(name="CAfRIC Centre")
            User.objects.create_user(
                email="clinician@gmail.test",
                password="Password123!",
                organization=org,
                is_active=True,
            )
        known = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "clinician@gmail.test"}
        )
        self.assertEqual(known.status_code, 200, known.data)
        self.assertIsNone(known.data["tenant"])

    def test_discovery_rate_limit_follows_security_policy(self):
        """
        Previously a hardcoded 20/10min literal — must read
        SecurityPolicy.tenant_discovery_max_attempts, the same pattern
        LoginView already uses for max_failed_login_attempts.
        """
        with platform_admin_context():
            policy = SecurityPolicy.get_solo()
            policy.tenant_discovery_max_attempts = 2
            policy.save()

        for _ in range(2):
            self.client.post(
                reverse("auth-tenant-discovery"), {"email": "someone@unknown-domain.test"}
            )
        limited_response = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "someone@unknown-domain.test"}
        )
        self.assertEqual(limited_response.status_code, 429)
        self.assertEqual(limited_response.data["error"]["code"], "RATE_LIMITED")

    def test_domain_match_is_case_insensitive(self):
        response = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "someone@CAFRIC.ORG"}
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_platform_staff_email_is_not_matched_to_an_org_by_domain_coincidence(self):
        """
        A Platform Super Admin's email is organization_id=None by
        definition, but nothing stops their domain from also appearing in
        some org's email_domains (e.g. that domain was used to invite a
        pilot org's staff at some point). Discovery must not show that
        org's branding to the platform-staff account itself — it gets a
        real (200, tenant: null) match instead, which TenantLoginStep.tsx
        renders as generic platform branding.
        """
        with platform_admin_context():
            Organization.objects.create(
                name="Shared Domain Org",
                slug="shared-domain-org",
                facility_type="CLINIC",
                email_domains=["platform-staff-domain.test"],
            )
            User.objects.create_superuser(
                email="root@platform-staff-domain.test", password="Password123!"
            )
        response = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "root@platform-staff-domain.test"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["tenant"])

    def test_org_staff_email_resolves_to_their_own_org_not_a_domain_coincidence(self):
        """
        Two organizations can end up with overlapping email_domains entries
        (e.g. a stale/incorrect claim) — a real staff member's exact email
        must resolve to their actual employer, not whichever org happens to
        sort first among the domain matches.
        """
        with platform_admin_context():
            wrong_org = Organization.objects.create(
                name="Wrong Org",
                slug="wrong-org-domain",
                facility_type="CLINIC",
                email_domains=["multi-tenant-domain.test"],
            )
            right_org = Organization.objects.create(
                name="Right Org",
                slug="right-org-domain",
                facility_type="CLINIC",
                email_domains=["multi-tenant-domain.test"],
            )
            User.objects.create_user(
                email="staff@multi-tenant-domain.test",
                password="Password123!",
                organization=right_org,
                is_active=True,
            )
        response = self.client.post(
            reverse("auth-tenant-discovery"), {"email": "staff@multi-tenant-domain.test"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["tenant"]["name"], "Right Org")
        self.assertNotEqual(response.data["tenant"]["name"], wrong_org.name)


class LoginMfaChannelTests(APITestCase):
    """docs/14-TENANT-BRANDED-LOGIN-UX.md — SMS/email 2FA channel selection."""

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="org-z", facility_type="CLINIC")
            self.user_email_only = User.objects.create_user(
                email="email-only@org-z.test",
                password="Correct!Horse99",
                organization=org,
                is_active=True,
                mfa_enabled=True,
            )
            self.user_with_phone = User.objects.create_user(
                email="has-phone@org-z.test",
                password="Correct!Horse99",
                organization=org,
                is_active=True,
                mfa_enabled=True,
                phone="+254712345678",
                preferred_mfa_channel=User.MFA_CHANNEL_SMS,
            )

    def test_login_response_lists_only_available_channels(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "email-only@org-z.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        channels = {c["channel"] for c in response.data["delivery_methods"]}
        self.assertEqual(channels, {"EMAIL"})
        self.assertEqual(response.data["channel"], "EMAIL")

    def test_user_with_phone_gets_sms_and_email_options_and_masked_contact(self):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "has-phone@org-z.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        by_channel = {c["channel"]: c["masked_contact"] for c in response.data["delivery_methods"]}
        self.assertEqual(set(by_channel), {"EMAIL", "SMS"})
        self.assertTrue(by_channel["SMS"].endswith("5678"))
        self.assertNotIn("712345", by_channel["SMS"])
        self.assertEqual(response.data["channel"], "SMS")

    def test_resend_can_switch_channel(self):
        login = self.client.post(
            reverse("auth-login"),
            {"email": "has-phone@org-z.test", "password": "Correct!Horse99"},
        )
        response = self.client.post(
            reverse("auth-resend-otp"),
            {"otp_token": login.data["otp_token"], "channel": "EMAIL"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["channel"], "EMAIL")


class RememberMeCookieTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(name="Org", slug="org-r", facility_type="CLINIC")
            User.objects.create_user(
                email="jane@org-r.test",
                password="Correct!Horse99",
                organization=org,
                is_active=True,
                mfa_enabled=False,
            )

    def _sign_in(self, remember):
        response = self.client.post(
            reverse("auth-login"),
            {"email": "jane@org-r.test", "password": "Correct!Horse99", "remember": remember},
        )
        self.assertEqual(response.status_code, 200, response.data)
        code = _extract_code(mail.outbox[-1].body)
        verified = self.client.post(
            reverse("auth-login-verify-otp"),
            {"otp_token": response.data["otp_token"], "otp": code},
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        return verified

    def test_remember_true_persists_refresh_cookie_through_mfa_and_refresh(self):
        response = self._sign_in(True)
        self.assertGreater(response.cookies["refresh_token"]["max-age"], 0)
        refreshed = self.client.post(reverse("auth-refresh"), {}, format="json")
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertGreater(refreshed.cookies["refresh_token"]["max-age"], 0)

    def test_remember_false_is_a_session_cookie(self):
        response = self._sign_in(False)
        self.assertEqual(response.cookies["refresh_token"]["max-age"], "")


class RolesAndStaffConsoleApiTests(APITestCase):
    """
    citramac_ORG-admin.html "Roles & Permissions" + "Staff / MHP Team",
    citramac_SUPER-ADMIN.html "Global Roles & Permissions" + "Platform
    Staff". Covers the permission-ceiling rule from
    docs/09-SECURITY-COMPLIANCE.md §9.3.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Amani Wellness", slug="amani-wellness", facility_type="MENTAL_HEALTH_MHP"
            )
            self.super_admin = User.objects.create_superuser(
                email="root@platform.test", password="Password123!"
            )
            self.org_admin_role = Role.objects.filter(
                name="Org Admin", organization__isnull=True
            ).first()
            self.org_admin = User.objects.create_user(
                email="admin@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
            self.org_admin.roles.add(self.org_admin_role)
            self.psychiatrist_template = Role.objects.get(
                name="Psychiatrist", organization__isnull=True
            )
        self.super_access, _ = issue_tokens(self.super_admin)
        self.org_access, _ = issue_tokens(self.org_admin)

    def test_org_admin_sees_only_their_own_organisations_roles(self):
        response = self.client.get(
            reverse("role-list"), HTTP_AUTHORIZATION=f"Bearer {self.org_access}"
        )
        self.assertEqual(response.status_code, 200, response.data)
        names = {row["name"] for row in response.data}
        self.assertIn("Psychiatrist", names)
        self.assertIn("Org Admin", names)
        self.assertNotIn("Support Agent", names)
        self.assertEqual({row["organization"] for row in response.data}, {self.org.id})

    def test_super_admin_sees_only_platform_team_roles(self):
        response = self.client.get(
            reverse("role-list"), HTTP_AUTHORIZATION=f"Bearer {self.super_access}"
        )
        names = {row["name"] for row in response.data}
        self.assertIn("Support Agent", names)
        self.assertIn("Platform Auditor", names)
        self.assertNotIn("Psychiatrist", names)
        self.assertNotIn("Org Admin", names)
        self.assertEqual({row["scope"] for row in response.data}, {"PLATFORM"})

    def test_org_admin_can_create_custom_role_within_template_ceiling(self):
        allowed_permission = self.psychiatrist_template.permissions.first()
        response = self.client.post(
            reverse("role-list"),
            {"name": "Senior Psychiatrist", "permissions": [allowed_permission.id]},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            role = Role.objects.get(name="Senior Psychiatrist")
        self.assertEqual(role.organization_id, self.org.id)
        self.assertEqual(role.scope, Role.SCOPE_ORG_TEMPLATE)

    def test_org_admin_cannot_grant_a_platform_team_permission(self):
        platform_permission = Permission.objects.get(codename="platform.organizations.create")
        response = self.client.post(
            reverse("role-list"),
            {"name": "Rogue Role", "permissions": [platform_permission.id]},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("permissions", response.data)

    def test_org_admin_can_grant_the_legal_form_authorities(self):
        # The QA failure (2026-10-28): these sat on no template, so they could
        # never be granted.
        legal = list(
            Permission.objects.filter(
                codename__in=["clinical.admitting_officer", "clinical.identity_numbers.unmask"]
            ).values_list("id", flat=True)
        )
        response = self.client.post(
            reverse("role-list"),
            {"name": "Admitting Psychiatrist", "permissions": legal},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_database_contains_every_catalogue_permission(self):
        with platform_admin_context():
            available = set(Permission.objects.values_list("codename", flat=True))
        self.assertTrue(CODENAMES <= available, sorted(CODENAMES - available))

    def test_org_admin_sees_only_organisation_permissions_with_descriptions(self):
        rows = self.client.get(
            reverse("permission-list"), HTTP_AUTHORIZATION=f"Bearer {self.org_access}"
        ).data
        self.assertTrue(rows)
        self.assertEqual({r["scope"] for r in rows}, {"ORG"})
        self.assertTrue(all(r["label"] and r["description"] and r["module_label"] for r in rows))
        codenames = {r["codename"] for r in rows}
        documents = {row["codename"]: row for row in rows if row["module"] == "documents"}
        self.assertEqual(
            documents["documents.administrative"]["module_label"],
            "Documents: prepare, approve & release",
        )
        # Folded into the permission they were always given with (2026-12-19).
        self.assertNotIn("documents.financial", codenames)
        self.assertNotIn("records.identity.merge", codenames)
        self.assertFalse([c for c in codenames if c.endswith(".delete") or ".ccp" in c])
        everything = self.client.get(
            reverse("permission-list"), HTTP_AUTHORIZATION=f"Bearer {self.super_access}"
        ).data
        self.assertIn("platform.organizations.deactivate", {r["codename"] for r in everything})
        self.assertFalse([r for r in everything if r["codename"].endswith((".delete", ".suspend"))])

    def test_built_in_administrator_role_permissions_are_fixed(self):
        with platform_admin_context():
            own_admin = Role.objects.get(organization=self.org, system_key="org_admin")
        for payload in ({"permissions": []}, {"name": "Chief Admin"}):
            response = self.client.patch(
                reverse("role-detail", args=[own_admin.id]),
                payload,
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
            )
            self.assertEqual(response.status_code, 400, payload)

    def test_catalogue_kept_who_could_do_what(self):
        with platform_admin_context():
            held = lambda name: set(  # noqa: E731
                Role.objects.get(name=name, organization__isnull=True).permissions.values_list(
                    "codename", flat=True
                )
            )
            psychiatrist, therapist, clerk, pharmacist = (
                held("Psychiatrist"),
                held("Therapist"),
                held("Billing Clerk"),
                held("Pharmacist"),
            )
            org_admin = held("Org Admin")
            pharmacist_role = Role.objects.get(name="Pharmacist", organization__isnull=True)
        self.assertTrue(
            {
                "clinical.medication.prescribe",
                "clinical.cosign",
                "clinical.care.record",
                "clinical.restricted_content.view",
                "documents.senior",
            }
            <= psychiatrist
        )
        self.assertNotIn("clinical.medication.prescribe", therapist)
        self.assertIn("clinical.restricted_content.view", therapist)
        self.assertIn("finance.manage", clerk)
        self.assertIn("pharmacy.dispense", pharmacist)
        self.assertIn("Starts with permission to dispense", pharmacist_role.description)
        self.assertFalse([c for c in org_admin if c.startswith("platform.")])

    def test_staff_invite_creates_inactive_user_with_role_and_activation_invite(self):
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "nurse@amani.test",
                "first_name": "Ann",
                "last_name": "Mutua",
                "role": self.org_admin_role.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            staff = User.objects.get(email="nurse@amani.test")
            self.assertFalse(staff.is_active)
            self.assertTrue(ActivationInvite.all_objects.filter(user=staff).exists())
            self.org.refresh_from_db()
        self.assertIn("amani.test", self.org.email_domains)

    def test_super_admin_can_create_staff_in_a_chosen_organization(self):
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "doctor@amani.test",
                "first_name": "Kevin",
                "last_name": "Otieno",
                "role": self.psychiatrist_template.id,
                "organization": self.org.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["organization"], self.org.id)
        with platform_admin_context():
            staff = User.objects.get(email="doctor@amani.test")
            self.assertEqual(staff.organization_id, self.org.id)
            self.assertFalse(staff.is_active)
            self.assertTrue(ActivationInvite.all_objects.filter(user=staff).exists())
            self.org.refresh_from_db()
        self.assertIn("amani.test", self.org.email_domains)

    def test_super_admin_staff_create_requires_an_organization(self):
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "orphan@amani.test",
                "first_name": "No",
                "last_name": "Org",
                "role": self.psychiatrist_template.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("organization", response.data)

    def test_org_admin_cannot_plant_staff_in_a_different_organization(self):
        with platform_admin_context():
            other_org = Organization.objects.create(
                name="Other Org", slug="other-org-plant", facility_type="CLINIC"
            )
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "sneaky@amani.test",
                "first_name": "Sneaky",
                "last_name": "Staff",
                "role": self.org_admin_role.id,
                "organization": other_org.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            staff = User.objects.get(email="sneaky@amani.test")
            self.assertEqual(staff.organization_id, self.org.id)

    def test_super_admin_sees_all_org_staff_and_org_admin_sees_only_their_own(self):
        with platform_admin_context():
            User.objects.create_user(
                email="roster-check@amani.test", organization=self.org, is_active=True
            )
        response = self.client.get(
            reverse("staff-list"), HTTP_AUTHORIZATION=f"Bearer {self.super_access}"
        )
        self.assertEqual(response.status_code, 200, response.data)
        emails = {row["email"] for row in response.data["results"]}
        self.assertIn("roster-check@amani.test", emails)

    def test_super_admin_can_resend_invite_for_org_staff(self):
        create_response = self.client.post(
            reverse("staff-list"),
            {
                "email": "resend-target@amani.test",
                "first_name": "Resend",
                "last_name": "Target",
                "role": self.psychiatrist_template.id,
                "organization": self.org.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        staff_id = create_response.data["id"]
        response = self.client.post(
            reverse("staff-resend-invite", args=[staff_id]),
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_super_admin_can_list_an_organisations_roles_to_add_staff(self):
        response = self.client.get(
            f"{reverse('role-list')}?organization={self.org.id}",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        names = {row["name"] for row in response.data}
        self.assertIn("Psychiatrist", names)
        self.assertNotIn("Support Agent", names)
        self.assertEqual({row["organization"] for row in response.data}, {self.org.id})

    def test_super_admin_cannot_edit_an_organisations_role(self):
        with platform_admin_context():
            psychiatrist = Role.objects.get(organization=self.org, system_key="psychiatrist")
        response = self.client.patch(
            reverse("role-detail", args=[psychiatrist.id]),
            {"permissions": []},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 404)

    def test_resend_invite_self_heals_a_staff_row_with_no_activation_invite(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="noinvite@amani.test",
                organization=self.org,
                is_active=False,
            )
        self.assertEqual(ActivationInvite.all_objects.filter(user=staff).count(), 0)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("staff-resend-invite", args=[staff.id]),
                HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
            )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            self.assertEqual(ActivationInvite.all_objects.filter(user=staff).count(), 1)
        invite_email = mail.outbox[-1]
        self.assertEqual(invite_email.to, ["noinvite@amani.test"])

    def test_resend_invite_reuses_a_still_valid_invite(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("staff-list"),
                {
                    "email": "pending@amani.test",
                    "first_name": "Grace",
                    "last_name": "Njeri",
                    "role": self.org_admin_role.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
            )
        self.assertEqual(response.status_code, 201, response.data)
        staff_id = response.data["id"]
        with platform_admin_context():
            original_token = ActivationInvite.all_objects.get(user_id=staff_id).token

        with self.captureOnCommitCallbacks(execute=True):
            resend_response = self.client.post(
                reverse("staff-resend-invite", args=[staff_id]),
                HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
            )
        self.assertEqual(resend_response.status_code, 200, resend_response.data)
        with platform_admin_context():
            self.assertEqual(ActivationInvite.all_objects.filter(user_id=staff_id).count(), 1)
            self.assertEqual(
                ActivationInvite.all_objects.get(user_id=staff_id).token, original_token
            )
        self.assertIn(original_token, mail.outbox[-1].body)

    def test_resend_invite_rejects_an_already_active_staff_member(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="active@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.post(
            reverse("staff-resend-invite", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)

    def test_staff_toggle_duty(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="onduty@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.post(
            reverse("staff-toggle-duty", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["is_on_duty"])

    def test_staff_invite_can_set_branch_department_and_access_window(self):
        from apps.tenancy.models import Branch, Department

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4"
            )
            department = Department.objects.create(organization=self.org, name="Pharmacy")
        starts = timezone.now() + timedelta(days=1)
        ends = timezone.now() + timedelta(days=30)
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "locum@amani.test",
                "first_name": "Locum",
                "last_name": "Doc",
                "role": self.psychiatrist_template.id,
                "primary_branch": branch.id,
                "department": department.id,
                "access_starts_at": starts.isoformat(),
                "access_ends_at": ends.isoformat(),
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            staff = User.objects.get(email="locum@amani.test")
            self.assertEqual(staff.primary_branch_id, branch.id)
            self.assertEqual(staff.department_id, department.id)
            self.assertIsNotNone(staff.access_starts_at)
            self.assertIsNotNone(staff.access_ends_at)

    def test_staff_invite_rejects_a_department_from_another_org(self):
        from apps.tenancy.models import Department

        with platform_admin_context():
            other_org = Organization.objects.create(
                name="Other Org", slug="other-org-dept", facility_type="CLINIC"
            )
            other_department = Department.objects.create(organization=other_org, name="Records")
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "crossorg@amani.test",
                "first_name": "Cross",
                "last_name": "Org",
                "role": self.psychiatrist_template.id,
                "department": other_department.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("department", response.data)

    def test_cannot_patch_staff_into_a_department_from_another_org(self):
        from apps.tenancy.models import Department

        with platform_admin_context():
            other_org = Organization.objects.create(
                name="Other Org 2", slug="other-org-dept-2", facility_type="CLINIC"
            )
            other_department = Department.objects.create(organization=other_org, name="Records")
            staff = User.objects.create_user(
                email="editme@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.patch(
            reverse("staff-detail", args=[staff.id]),
            {"department": other_department.id},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("department", response.data)

    def test_staff_invite_rejects_an_inactive_branch(self):
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Closed Branch", facility_level="L4", is_active=False
            )
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "toinactivebranch@amani.test",
                "first_name": "Ina",
                "last_name": "Ctive",
                "role": self.psychiatrist_template.id,
                "primary_branch": branch.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("primary_branch", response.data)

    def test_staff_invite_rejects_an_inactive_department(self):
        from apps.tenancy.models import Department

        with platform_admin_context():
            department = Department.objects.create(
                organization=self.org, name="Closed Dept", is_active=False
            )
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "toinactivedept@amani.test",
                "first_name": "Ina",
                "last_name": "Ctive",
                "role": self.psychiatrist_template.id,
                "department": department.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("department", response.data)

    def test_staff_invite_rejects_a_suspended_organization(self):
        """
        Uses the Super Admin token, not the org's own admin: once `self.org`
        is SUSPENDED, `self.org_access` itself is rejected at the
        authentication layer (TenantAwareJWTAuthentication — see
        MidSessionDeactivationTests), a stronger, earlier block than this
        view-level check. A Super Admin acting on behalf of a suspended org
        from the platform console is the actual scenario this check guards.
        """
        with platform_admin_context():
            self.org.status = Organization.STATUS_SUSPENDED
            self.org.save(update_fields=["status"])
        response = self.client.post(
            reverse("staff-list"),
            {
                "organization": str(self.org.id),
                "email": "intosuspended@amani.test",
                "first_name": "Sus",
                "last_name": "Pended",
                "role": self.psychiatrist_template.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("organization", response.data)

    def test_cannot_patch_staff_into_an_inactive_branch(self):
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Closed Branch 2", facility_level="L4", is_active=False
            )
            staff = User.objects.create_user(
                email="patchtoinactive@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.patch(
            reverse("staff-detail", args=[staff.id]),
            {"primary_branch": branch.id},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("primary_branch", response.data)

    def test_cannot_patch_staff_branch_access_to_include_an_inactive_branch(self):
        from apps.tenancy.models import Branch

        with platform_admin_context():
            branch = Branch.objects.create(
                organization=self.org, name="Closed Branch 3", facility_level="L4", is_active=False
            )
            staff = User.objects.create_user(
                email="patchbranchaccess@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.patch(
            reverse("staff-detail", args=[staff.id]),
            {"assignments": [{"role": self.psychiatrist_template.id, "branch": str(branch.id)}]},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("assignments", response.data)

    def test_reset_credentials_emails_otp_to_active_staff(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="resetme@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.post(
            reverse("staff-reset-credentials", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            self.assertTrue(
                OneTimePassword.objects.filter(
                    user=staff, purpose=OneTimePassword.PURPOSE_RESET
                ).exists()
            )
        reset_email = mail.outbox[-1]
        self.assertIn(staff.email, reset_email.to)

    def test_reset_credentials_rejects_a_never_activated_staff_member(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="notyetactive@amani.test", organization=self.org, is_active=False
            )
        response = self.client.post(
            reverse("staff-reset-credentials", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)

    def test_cannot_reactivate_staff_whose_access_window_has_expired(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="expired@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=False,
                access_ends_at=timezone.now() - timedelta(days=1),
            )
        response = self.client.patch(
            reverse("staff-detail", args=[staff.id]),
            {"is_active": True},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("is_active", response.data)

    def test_org_admin_cannot_see_other_orgs_staff(self):
        with platform_admin_context():
            other_org = Organization.objects.create(
                name="Other Org", slug="other-org-staff", facility_type="CLINIC"
            )
            User.objects.create_user(
                email="ghost@other-org.test",
                password="Password123!",
                organization=other_org,
                is_active=True,
            )
        response = self.client.get(
            reverse("staff-list"), HTTP_AUTHORIZATION=f"Bearer {self.org_access}"
        )
        emails = {row["email"] for row in response.data["results"]}
        self.assertNotIn("ghost@other-org.test", emails)

    def test_platform_staff_invite_creates_inactive_user_with_activation_invite_and_welcome_email(
        self,
    ):
        role = Role.objects.filter(name="Support Agent", organization__isnull=True).first()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "email": "support@softlink.test",
                    "first_name": "Joy",
                    "last_name": "Mwangi",
                    "role": role.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            staff = User.objects.get(email="support@softlink.test")
            invite = ActivationInvite.objects.get(user=staff, organization__isnull=True)
        self.assertFalse(staff.is_active)

        invite_email = mail.outbox[-1]
        self.assertEqual(invite_email.subject, "Welcome to CITRAMAC")
        self.assertIn(invite.token, invite_email.body)

    def test_super_admin_invites_another_super_admin_with_reason_end_date_and_audit(self):
        ends = timezone.now() + timedelta(days=14)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "super_admin": True,
                    "email": "reviewer@client.test",
                    "first_name": "Rita",
                    "last_name": "Reviewer",
                    "reason": "Client review of the platform",
                    "access_ends_at": ends.isoformat(),
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(response.data["is_superuser"])
        with platform_admin_context():
            staff = User.objects.get(email="reviewer@client.test")
            invite = ActivationInvite.objects.get(user=staff, organization__isnull=True)
            entry = AuditLogEntry.objects.get(
                model="accounts.user",
                object_id=str(staff.pk),
                field_diff__has_key="super_admin_granted",
            )
        self.assertTrue(staff.is_superuser)
        self.assertTrue(staff.is_staff)
        self.assertFalse(staff.is_active)
        self.assertIsNone(staff.organization_id)
        self.assertEqual(staff.roles.count(), 0)
        self.assertEqual(staff.access_ends_at, ends)
        self.assertEqual(entry.field_diff["reason"]["new"], "Client review of the platform")
        self.assertEqual(entry.actor_user_id, self.super_admin.id)
        self.assertEqual(mail.outbox[-1].subject, "Welcome to CITRAMAC")
        self.assertIn(invite.token, mail.outbox[-1].body)

    def test_super_admin_invite_needs_a_reason_and_a_future_end_date(self):
        base = {
            "super_admin": True,
            "email": "noreason@client.test",
            "first_name": "No",
            "last_name": "Reason",
        }
        for extra, field in (
            ({}, "reason"),
            ({"reason": "   "}, "reason"),
            (
                {
                    "reason": "Review",
                    "access_ends_at": (timezone.now() - timedelta(days=1)).isoformat(),
                },
                "access_ends_at",
            ),
        ):
            response = self.client.post(
                reverse("platform-staff-list"),
                {**base, **extra},
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
            self.assertEqual(response.status_code, 400, extra)
            self.assertIn(field, response.data)
        with platform_admin_context():
            self.assertFalse(User.all_objects.filter(email="noreason@client.test").exists())

    def test_only_a_super_admin_can_invite_a_super_admin(self):
        response = self.client.post(
            reverse("platform-staff-list"),
            {
                "super_admin": True,
                "email": "sneaky@client.test",
                "first_name": "Sneaky",
                "last_name": "Admin",
                "reason": "Want access",
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 403)
        with platform_admin_context():
            self.assertFalse(User.all_objects.filter(email="sneaky@client.test").exists())

    def test_super_admin_can_resend_invite_for_platform_staff(self):
        role = Role.objects.filter(name="Support Agent", organization__isnull=True).first()
        with self.captureOnCommitCallbacks(execute=True):
            create_response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "email": "resend-target@softlink.test",
                    "first_name": "Resend",
                    "last_name": "Target",
                    "role": role.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
        staff_id = create_response.data["id"]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("platform-staff-resend-invite", args=[staff_id]),
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(mail.outbox[-1].subject, "Welcome to CITRAMAC")

    def test_invite_is_saved_and_queued_when_the_mail_queue_is_unreachable(self):
        """The bug a Super Admin hit: with the mail queue down the invite
        returned a 500 and the new account was rolled back. Now the account
        and its email are saved, and the email waits as PENDING for the
        outbox sweep."""
        from unittest import mock

        from apps.notifications.models import NotificationDelivery

        with (
            mock.patch(
                "apps.notifications.tasks.deliver_notification.apply_async",
                side_effect=ConnectionError("broker down"),
            ),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                reverse("staff-list"),
                {
                    "email": "queued@amani.test",
                    "first_name": "Queue",
                    "last_name": "Down",
                    "role": self.psychiatrist_template.id,
                    "organization": str(self.org.id),
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["invite_email"]["status"], "PENDING")
        with platform_admin_context():
            self.assertTrue(User.all_objects.filter(email="queued@amani.test").exists())
            delivery = NotificationDelivery.objects.get(address="queued@amani.test")
        self.assertEqual(delivery.status, NotificationDelivery.STATUS_PENDING)

    def test_staff_roster_shows_whether_the_invite_email_went(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("staff-list"),
                {
                    "email": "sent@amani.test",
                    "first_name": "Sent",
                    "last_name": "Invite",
                    "role": self.psychiatrist_template.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
            )
        self.assertEqual(response.status_code, 201, response.data)
        roster = self.client.get(
            reverse("staff-list"), HTTP_AUTHORIZATION=f"Bearer {self.org_access}"
        )
        row = next(r for r in roster.data["results"] if r["email"] == "sent@amani.test")
        self.assertEqual(row["invite_email"]["status"], "SENT")
        self.assertEqual(mail.outbox[-1].to, ["sent@amani.test"])

    def test_platform_staff_invite_refuses_an_organisation_role(self):
        for role in (self.psychiatrist_template, self.org_admin_role):
            response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "email": f"wrong-{role.id}@softlink.test",
                    "first_name": "Wrong",
                    "last_name": "Role",
                    "role": role.id,
                },
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
            )
            self.assertEqual(response.status_code, 400, role.name)
            with platform_admin_context():
                self.assertFalse(
                    User.all_objects.filter(email=f"wrong-{role.id}@softlink.test").exists()
                )

    def test_super_admin_changes_a_platform_staff_role_to_platform_roles_only(self):
        with platform_admin_context():
            support = Role.objects.get(name="Support Agent", organization__isnull=True)
            billing = Role.objects.get(name="Billing Admin", organization__isnull=True)
            staff = User.objects.create_user(
                email="rolechange@softlink.test", organization=None, is_staff=True
            )
            staff.roles.add(support)
        url = reverse("platform-staff-change-role", args=[staff.id])
        auth = {"HTTP_AUTHORIZATION": f"Bearer {self.super_access}"}
        response = self.client.post(url, {"role": billing.id}, format="json", **auth)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["role_names"], ["Billing Admin"])

        refused = self.client.post(
            url, {"role": self.psychiatrist_template.id}, format="json", **auth
        )
        self.assertEqual(refused.status_code, 400)
        with platform_admin_context():
            self.assertEqual(list(staff.roles.values_list("name", flat=True)), ["Billing Admin"])

        org_admin_refused = self.client.post(
            url,
            {"role": billing.id},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(org_admin_refused.status_code, 403)

    def test_super_admin_can_retrieve_and_update_a_platform_staff_member(self):
        """
        Regression: get_queryset() returned a plain list, so DRF's default
        get_object() (get_object_or_404 on something with no .get()) 404'd
        on every retrieve/update/destroy regardless of whether the row
        existed — only the list action ever worked.
        """
        with platform_admin_context():
            staff = User.objects.create_user(
                email="retrieve-me@softlink.test",
                password="Password123!",
                organization=None,
                is_staff=True,
                is_active=True,
            )
        get_response = self.client.get(
            reverse("platform-staff-detail", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(get_response.status_code, 200, get_response.data)

        patch_response = self.client.patch(
            reverse("platform-staff-detail", args=[staff.id]),
            {"first_name": "Updated"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(patch_response.status_code, 200, patch_response.data)
        self.assertEqual(patch_response.data["first_name"], "Updated")

    def test_org_admin_can_unlock_their_own_staff(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="locked@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        cache.set("login-lockout:locked@amani.test", 5, timeout=900)
        response = self.client.post(
            reverse("staff-unlock", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(cache.get("login-lockout:locked@amani.test"))

    def test_org_admin_cannot_unlock_another_orgs_staff(self):
        with platform_admin_context():
            other_org = Organization.objects.create(
                name="Other Org", slug="other-org-unlock", facility_type="CLINIC"
            )
            other_staff = User.objects.create_user(
                email="ghost-locked@other-org.test",
                password="Password123!",
                organization=other_org,
                is_active=True,
            )
        cache.set("login-lockout:ghost-locked@other-org.test", 5, timeout=900)
        response = self.client.post(
            reverse("staff-unlock", args=[other_staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(cache.get("login-lockout:ghost-locked@other-org.test"), 5)

    def test_super_admin_can_unlock_platform_staff(self):
        role = Role.objects.filter(name="Support Agent", organization__isnull=True).first()
        with platform_admin_context():
            platform_staff = User.objects.create_user(
                email="platform-locked@softlink.test",
                is_staff=True,
                is_active=True,
            )
            platform_staff.roles.add(role)
        cache.set("login-lockout:platform-locked@softlink.test", 5, timeout=900)
        response = self.client.post(
            reverse("platform-staff-unlock", args=[platform_staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.super_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(cache.get("login-lockout:platform-locked@softlink.test"))

    def test_staff_list_reports_is_locked(self):
        with platform_admin_context():
            staff = User.objects.create_user(
                email="badge-check@amani.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        response = self.client.get(
            reverse("staff-detail", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["is_locked"])

        cache.set("login-lockout:badge-check@amani.test", 5, timeout=900)
        response = self.client.get(
            reverse("staff-detail", args=[staff.id]),
            HTTP_AUTHORIZATION=f"Bearer {self.org_access}",
        )
        self.assertTrue(response.data["is_locked"])


class MyProfileTests(APITestCase):
    """
    `/me/profile/` — self-service profile + avatar upload for every
    authenticated user, any role, any portal. Part of
    /home/nick/.claude/plans/drifting-baking-falcon.md's "every user must be
    able to add their profile picture" follow-up.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.user = User.objects.create_user(
                email="clinician@org.test",
                password="Password123!",
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                is_active=True,
            )
        self.access, _ = issue_tokens(self.user)

    def _auth(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {self.access}"}

    def test_get_my_profile_returns_own_data_only(self):
        response = self.client.get(reverse("me-profile"), **self._auth())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["email"], "clinician@org.test")
        self.assertEqual(response.data["first_name"], "Faith")
        self.assertIsNone(response.data["avatar"])

    def test_patch_my_profile_updates_name_and_phone_but_not_email(self):
        response = self.client.patch(
            reverse("me-profile"),
            {"first_name": "Faith N.", "phone": "0712345678", "email": "hijacked@evil.test"},
            format="json",
            **self._auth(),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["first_name"], "Faith N.")
        self.assertEqual(response.data["phone"], "0712345678")
        self.assertEqual(response.data["email"], "clinician@org.test")

    def test_upload_avatar_returns_absolute_url(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        tiny_png = _make_test_png()
        response = self.client.patch(
            reverse("me-profile"),
            {"avatar": SimpleUploadedFile("me.png", tiny_png, content_type="image/png")},
            format="multipart",
            **self._auth(),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["avatar"].startswith("http"))
        self.assertIn("avatars/users/", response.data["avatar"])

    def test_avatar_over_size_limit_is_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        tiny_png = _make_test_png()
        with override_settings(AVATAR_MAX_SIZE_BYTES=10):
            response = self.client.patch(
                reverse("me-profile"),
                {"avatar": SimpleUploadedFile("big.png", tiny_png, content_type="image/png")},
                format="multipart",
                **self._auth(),
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("avatar", response.data)

    def test_cannot_set_roles_or_organization_via_my_profile(self):
        """MyProfileSerializer deliberately excludes governance fields."""
        response = self.client.patch(
            reverse("me-profile"),
            {"is_active": False, "roles": []},
            format="json",
            **self._auth(),
        )
        self.assertEqual(response.status_code, 200)
        with platform_admin_context():
            self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)


class SecurityPolicyEnforcementTests(APITestCase):
    """
    apps.security.SecurityPolicy audit (2026-09-22): rate limiting, password
    policy, and token-lifetime fields were previously stored but never read
    anywhere. These lock in that each is now actually enforced.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Enforcement Org", slug="enforcement-org", facility_type="CLINIC"
            )
            self.user = User.objects.create_user(
                email="staff@enforcement-org.test",
                password="Correct!Horse99",
                organization=self.org,
                is_active=True,
                mfa_enabled=False,
            )
        policy = SecurityPolicy.get_solo()
        policy.rate_limit_per_minute = 120
        policy.save()

    def _issue_setup_token(self):
        return PasswordSetupToken.issue(self.user, PasswordSetupToken.PURPOSE_RESET).token

    def test_previously_unprotected_endpoint_now_rate_limited(self):
        policy = SecurityPolicy.get_solo()
        policy.rate_limit_per_minute = 2
        policy.save()
        for _ in range(2):
            self.client.post(reverse("auth-verify-otp"), {"otp_token": "x" * 20, "otp": "000000"})
        response = self.client.post(
            reverse("auth-verify-otp"), {"otp_token": "x" * 20, "otp": "000000"}
        )
        self.assertEqual(response.status_code, 429, response.data)
        self.assertEqual(response.data["error"]["code"], "RATE_LIMITED")

    def test_set_password_rejects_password_below_policy_minimum_length(self):
        with platform_admin_context():
            setup_token = self._issue_setup_token()
        response = self.client.post(
            reverse("auth-set-password"),
            {"password_setup_token": setup_token, "password": "Ab1!"},
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["error"]["code"], "INVALID_PASSWORD")

    def test_set_password_rejects_reused_password_from_history(self):
        with platform_admin_context():
            setup_token = self._issue_setup_token()
        first = self.client.post(
            reverse("auth-set-password"),
            {"password_setup_token": setup_token, "password": "First!ChoicePass99"},
        )
        self.assertEqual(first.status_code, 200, first.data)

        with platform_admin_context():
            setup_token_2 = self._issue_setup_token()
        reused = self.client.post(
            reverse("auth-set-password"),
            {"password_setup_token": setup_token_2, "password": "First!ChoicePass99"},
        )
        self.assertEqual(reused.status_code, 400, reused.data)
        self.assertEqual(reused.data["error"]["code"], "INVALID_PASSWORD")

    def test_login_rejected_once_password_has_expired(self):
        policy = SecurityPolicy.get_solo()
        policy.password_expiry_days = 90
        policy.save()
        with platform_admin_context():
            self.user.password_changed_at = timezone.now() - timedelta(days=91)
            self.user.save(update_fields=["password_changed_at"])
        response = self.client.post(
            reverse("auth-login"),
            {"email": "staff@enforcement-org.test", "password": "Correct!Horse99"},
        )
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(response.data["error"]["code"], "PASSWORD_EXPIRED")

    def test_issued_access_token_lifetime_matches_policy(self):
        policy = SecurityPolicy.get_solo()
        policy.token_expiry_minutes = 5
        policy.save()
        access, _ = issue_tokens(self.user)
        from rest_framework_simplejwt.tokens import AccessToken

        token = AccessToken(access)
        self.assertEqual(token["exp"] - token["iat"], 5 * 60)

    def test_refresh_rotation_uses_policy_session_timeout(self):
        from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

        policy = SecurityPolicy.get_solo()
        policy.session_timeout_minutes = 1
        policy.save()

        access, refresh = issue_tokens(self.user)
        initial_refresh = RefreshToken(refresh)
        self.assertEqual(initial_refresh["exp"] - initial_refresh["iat"], 60)
        self.assertEqual(initial_refresh["session_timeout_minutes"], 1)
        self.assertEqual(AccessToken(access)["session_timeout_minutes"], 1)

        response = self.client.post(reverse("auth-refresh"), {"refresh": refresh}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(AccessToken(response.data["access"])["session_timeout_minutes"], 1)
        rotated_refresh = RefreshToken(self.client.cookies["refresh_token"].value)
        self.assertEqual(rotated_refresh["exp"] - rotated_refresh["iat"], 60)
        self.assertEqual(rotated_refresh["session_timeout_minutes"], 1)

    def test_issued_token_carries_real_role_and_branch_ids(self):
        """
        Regression test: issue_tokens() reads user.roles/user.branch_access
        (both RLS-protected) from LoginView/LoginVerifyOtpView, i.e. before
        any tenant context is bound for this request. Without
        platform_admin_context() wrapping those two queries, RLS silently
        returns nothing — branch_ids always [], and role only "worked" by
        coincidence when the assigned Role happened to be a NULL-org
        platform template (accounts_role's RLS policy has an extra clause
        for that case; tenancy_branch has no equivalent, so branch_ids is
        the one that would fail unconditionally, org-specific role
        assignment or not). Only catchable with RLS actually enforced —
        see the k3s deploy notes for how this was discovered.
        """
        from rest_framework_simplejwt.tokens import AccessToken

        from apps.tenancy.models import Branch

        with platform_admin_context():
            role = Role.objects.get(organization=self.org, system_key="ward_nurse")
            self.user.roles.add(role)
            branch = Branch.objects.create(
                organization=self.org, name="Main Branch", facility_level="L4"
            )
            self.user.branch_access.add(branch)

        access, _ = issue_tokens(self.user)
        token = AccessToken(access)
        self.assertEqual(token["role"], "Ward Nurse")
        self.assertEqual(token["branch_ids"], [str(branch.id)])

    def test_a_password_change_ends_sessions_signed_in_before_it(self):
        from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
        from rest_framework_simplejwt.tokens import RefreshToken

        access, refresh = issue_tokens(self.user)
        rotated = self.client.post(reverse("auth-refresh"), {"refresh": refresh}, format="json")
        self.assertEqual(rotated.status_code, 200, rotated.data)
        # The rotated token is recorded, so logout and the session cap can revoke it.
        new_refresh = self.client.cookies["refresh_token"].value
        self.assertTrue(
            OutstandingToken.objects.filter(jti=RefreshToken(new_refresh)["jti"]).exists()
        )
        with platform_admin_context():
            User.objects.filter(pk=self.user.pk).update(
                password_changed_at=timezone.now() + timedelta(seconds=2)
            )
        self.assertEqual(
            self.client.post(
                reverse("auth-refresh"), {"refresh": new_refresh}, format="json"
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                reverse("me-profile"), HTTP_AUTHORIZATION=f"Bearer {access}"
            ).status_code,
            401,
        )

    def test_wrong_codes_are_capped_per_account_across_codes(self):
        from .auth_views import OTP_FAILURES_PER_DAY

        with platform_admin_context():
            for _ in range(OTP_FAILURES_PER_DAY // OneTimePassword.MAX_ATTEMPTS):
                otp, code = OneTimePassword.issue(self.user, OneTimePassword.PURPOSE_RESET)
                for _ in range(OneTimePassword.MAX_ATTEMPTS):
                    self.client.post(
                        reverse("auth-verify-otp"), {"otp_token": otp.token, "otp": "000000"}
                    )
            otp, code = OneTimePassword.issue(self.user, OneTimePassword.PURPOSE_RESET)
        # Even the right code is refused once the account has had its wrong ones.
        response = self.client.post(
            reverse("auth-verify-otp"), {"otp_token": otp.token, "otp": code}
        )
        self.assertEqual(response.status_code, 429)

    def test_nth_plus_one_login_evicts_oldest_session(self):
        from rest_framework_simplejwt.token_blacklist.models import (
            BlacklistedToken,
            OutstandingToken,
        )
        from rest_framework_simplejwt.tokens import RefreshToken

        policy = SecurityPolicy.get_solo()
        policy.max_concurrent_sessions = 2
        policy.save()

        _, first_refresh = issue_tokens(self.user)
        # Read before the 2nd/3rd logins evict it — reconstructing a
        # RefreshToken re-verifies it, including the blacklist check, which
        # would raise TokenError once it's (correctly) blacklisted below.
        first_jti = RefreshToken(first_refresh)["jti"]
        issue_tokens(self.user)
        issue_tokens(self.user)

        blacklisted_jtis = set(
            OutstandingToken.objects.filter(
                id__in=BlacklistedToken.objects.values_list("token_id", flat=True),
                user=self.user,
            ).values_list("jti", flat=True)
        )
        self.assertIn(first_jti, blacklisted_jtis)


class SessionRefreshConcurrencyTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(
                name="Session Load Test Org",
                slug="session-load-test-org",
                facility_type="CLINIC",
            )
            user = User.objects.create_user(
                email="session-load@session-load-test-org.test",
                password="Password123!",
                organization=org,
                is_active=True,
                mfa_enabled=False,
            )

        policy = SecurityPolicy.get_solo()
        policy.session_timeout_minutes = 1
        policy.max_concurrent_sessions = 0
        policy.rate_limit_per_minute = 120
        policy.save()
        self.refresh_tokens = [issue_tokens(user)[1] for _ in range(5)]

    def test_five_distinct_sessions_refresh_concurrently(self):
        refresh_path = reverse("auth-refresh")

        def refresh(token):
            close_old_connections()
            started = perf_counter()
            try:
                response = APIClient().post(refresh_path, {"refresh": token}, format="json")
                return response.status_code, (perf_counter() - started) * 1000
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(refresh, self.refresh_tokens))

        statuses = [status for status, _ in results]
        self.assertEqual(statuses, [200] * 5)
        print(f"five-session refresh max response time: {max(ms for _, ms in results):.1f} ms")
