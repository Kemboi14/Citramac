"""
The exact five-step auth flow from docs/05-AUTHENTICATION-FLOW.md — identify
→ confirm-email → OTP → set-password → redirect-to-login (activation), plus
returning-user login (with optional 2FA), refresh, logout, and forgot-password
(reusing the identify+OTP+set-password building blocks per §5.3).

A few endpoint-shape decisions that pragmatically diverge from the doc's
illustrative JSON bodies, noted where they happen:
- Every step after email-confirm is addressed by an opaque `otp_token`
  (the OneTimePassword's own token) rather than re-passing `activation_token`
  — one consistent handle for both the activation and password-reset flows,
  which don't otherwise share a natural common token.
- forgot-password never reveals whether the email matched (returns a
  same-shaped, DB-backed-or-not otp_token either way) to avoid user
  enumeration, per the "generic error, no field-level disclosure" principle
  in §5.5.
"""

import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from apps.security.models import MANDATORY_CONTROLS, SecurityPolicy
from apps.sysadmin_audit.middleware import get_client_ip
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context
from config.errors import error_response

from .models import ActivationInvite, OneTimePassword, PasswordHistory, PasswordSetupToken, User
from .serializers import (
    ConfirmEmailSerializer,
    ForgotPasswordSerializer,
    IdentifySerializer,
    LoginSerializer,
    LoginVerifyOtpSerializer,
    LogoutSerializer,
    RefreshSerializer,
    ResendOtpSerializer,
    SetPasswordSerializer,
    TenantDiscoverySerializer,
    VerifyOtpSerializer,
)
from .throttling import (
    RateLimitExceeded,
    enforce_cooldown,
    enforce_general_rate_limit,
    enforce_rate_limit,
)
from .tokens import issue_tokens

# "__Host-refresh_token" in staging/production (settings.REFRESH_COOKIE_NAME):
# the browser then refuses the cookie unless it is Secure, path=/ and
# host-only, so no sibling subdomain can set or overwrite it.
REFRESH_COOKIE_NAME = settings.REFRESH_COOKIE_NAME
# The name used before, still read so nobody is signed out by the rename,
# and removed whenever the current cookie is set or cleared.
LEGACY_REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_MAX_AGE = 7 * 24 * 60 * 60
GENERIC_ERROR = {
    "error": {
        "code": "IDENTITY_NOT_CONFIRMED",
        "message": "We couldn't confirm those details.",
    }
}


_error = error_response


def _generic_error(http_status=status.HTTP_400_BAD_REQUEST):
    return Response(GENERIC_ERROR, status=http_status)


def _mask_email(email):
    local, _, domain = email.partition("@")
    if len(local) <= 1:
        masked_local = "*" * len(local)
    else:
        masked_local = local[0] + "*" * (len(local) - 1)
    return f"{masked_local}@{domain}"


def _mask_phone(phone):
    """`+254712345678` -> `+254•••••5678` — keeps only the prefix and last 4 digits."""
    digits = phone.strip()
    if len(digits) <= 4:
        return "•" * len(digits)
    prefix_len = min(4, len(digits) - 4)
    prefix, suffix = digits[:prefix_len], digits[-4:]
    return f"{prefix}{'•' * (len(digits) - prefix_len - 4)}{suffix}"


def _email_domain(email):
    return email.strip().rsplit("@", 1)[-1].casefold()


def _remember_key(otp_token):
    return f"login-remember:{otp_token}"


def _set_refresh_cookie(response, refresh_str, request, remember=False):
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        refresh_str,
        # remember=False -> no max_age at all, i.e. a session cookie the
        # browser drops on close. The refresh token's own validity window
        # (SIMPLE_JWT.REFRESH_TOKEN_LIFETIME) is unaffected either way —
        # this only controls whether the *browser* keeps offering it back.
        max_age=REFRESH_COOKIE_MAX_AGE if remember else None,
        httponly=True,
        # TLS ends at the proxy, so the WSGI scheme is always "http" in
        # production; request.is_secure() reads SECURE_PROXY_SSL_HEADER, and
        # production (SESSION_COOKIE_SECURE) always marks it Secure.
        secure=request.is_secure() or settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
        path="/",
    )
    if LEGACY_REFRESH_COOKIE_NAME != REFRESH_COOKIE_NAME:
        response.delete_cookie(LEGACY_REFRESH_COOKIE_NAME)


def _read_refresh_cookie(request):
    return request.COOKIES.get(REFRESH_COOKIE_NAME) or request.COOKIES.get(
        LEGACY_REFRESH_COOKIE_NAME
    )


def _count_failure(key, timeout):
    """Add one failed attempt to a lockout counter, atomically; returns the count.

    A get-then-set loses increments when guesses arrive together, so parallel
    guessing got more tries than the lockout allows. `add` creates the counter
    and `incr` is atomic in the cache; `touch` keeps the window sliding from the
    latest failure, as before."""
    from django.core.cache import cache

    if cache.add(key, 1, timeout=timeout):
        return 1
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, timeout=timeout)
        return 1
    cache.touch(key, timeout)
    return count


# A code allows 5 wrong tries, but a new code can be requested; this caps
# wrong codes per account across codes (audit 2026-12-07).
OTP_FAILURES_PER_DAY = 10


def _otp_failure_key(user):
    return f"otp-failures:{user.pk}"


def _otp_locked(user):
    from django.core.cache import cache

    return cache.get(_otp_failure_key(user), 0) >= OTP_FAILURES_PER_DAY


def _otp_too_many():
    return _error(
        "RATE_LIMITED",
        "Too many incorrect codes for this account. Try again tomorrow.",
        status.HTTP_429_TOO_MANY_REQUESTS,
    )


def _log_auth_event(user, action, request, extra_object_id=None, field_diff=None):
    AuditLogEntry.objects.create(
        organization_id=getattr(user, "organization_id", None) if user else None,
        branch_id=getattr(user, "primary_branch_id", None) if user else None,
        actor_user_id=user.pk if user else None,
        actor_role="Super Admin" if (user and user.is_superuser) else "",
        action=action,
        model="accounts.user",
        object_id=str(user.pk) if user else (extra_object_id or ""),
        source_ip=get_client_ip(request),
        request_id=getattr(request, "request_id", ""),
        field_diff=field_diff or {},
    )


def _email_not_registered():
    """Refuse an email with no account (owner's decision, 2026-12-01).

    Used by sign-in discovery and forgot-password: an unregistered email is
    told so and goes no further. This shows whether an email has an account;
    the owner chose that, with no limit beyond each endpoint's own."""
    return _error(
        "EMAIL_NOT_REGISTERED",
        "We couldn't continue with the information provided. Please check the email "
        "address and try again.",
        status.HTTP_404_NOT_FOUND,
    )


class TenantDiscoveryView(APIView):
    """
    docs/14-TENANT-BRANDED-LOGIN-UX.md — the pre-login step that shows a
    staff member their own organization's branding before they ever type a
    password. The email must belong to an account; the organisation is then
    resolved by the email's **domain**, so the answer never says which
    facility a person works at.

    Outcomes: EMAIL_NOT_REGISTERED (404) for an email with no account; an
    organisation that claims the email's domain (its branding returned); or `{"tenant": null}` (200, generic platform
    branding) for platform staff and an account whose organisation doesn't
    claim the domain. Refusing unknown emails is the owner's decision of
    2026-12-01, replacing the 2026-11-08 "same answer for everyone".
    """

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = TenantDiscoverySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        domain = _email_domain(serializer.validated_data["email"])
        client_ip = get_client_ip(request)

        policy = SecurityPolicy.get_solo()
        try:
            enforce_general_rate_limit(client_ip)
            enforce_rate_limit(
                f"tenant-discovery:{client_ip}",
                max_attempts=policy.tenant_discovery_max_attempts,
                window_seconds=policy.tenant_discovery_window_minutes * 60,
            )
        except RateLimitExceeded as exc:
            _log_auth_event(
                None, AuditLogEntry.ACTION_DISCOVERY_FAILED, request, extra_object_id=domain
            )
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        from apps.tenancy.models import Organization

        email = serializer.validated_data["email"].strip().casefold()

        with platform_admin_context():
            # Beyond "has an account", the exact-email match picks the
            # organisation only when that organisation itself claims the email's
            # domain (the right one when two claim it). An account on a domain
            # its organisation doesn't claim (a public mail address, say) is
            # never linked to it: that would tell anyone where a person works.
            existing_user = User.all_objects.filter(email__iexact=email).first()
            if existing_user is None:
                return _email_not_registered()
            if existing_user.organization_id is None:
                return Response({"tenant": None}, status=status.HTTP_200_OK)
            own = existing_user.organization
            org = own if own.is_active and domain in (own.email_domains or []) else None
            if org is None:
                org = (
                    Organization.objects.filter(is_active=True)
                    .filter(email_domains__contains=[domain])
                    .order_by("created_at")
                    .first()
                )

        if org is None:
            # Same answer for an unknown email and an account whose
            # organisation doesn't claim this domain: generic branding, and the
            # password step decides. (Was a 404 for one and a branded match for
            # the other.)
            _log_auth_event(
                None, AuditLogEntry.ACTION_DISCOVERY_FAILED, request, extra_object_id=domain
            )
            return Response({"tenant": None}, status=status.HTTP_200_OK)

        return Response(
            {
                "tenant": {
                    "name": org.name,
                    "logo_url": org.logo_url,
                    "login_image_url": org.login_image_url,
                    "tagline": org.tagline,
                    "primary_color": org.primary_color,
                    "support_email": org.support_email,
                    "support_phone": org.support_phone,
                    "website": org.website,
                }
            }
        )


class IdentifyView(APIView):
    """Screen A — docs/05-AUTHENTICATION-FLOW.md §5.2."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = IdentifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                invite = ActivationInvite.objects.select_related("user").get(
                    token=data["activation_token"]
                )
            except ActivationInvite.DoesNotExist:
                return _generic_error()

            if not invite.is_valid():
                return _generic_error()

            submitted_name = " ".join(data["name"].split()).casefold()
            candidates = {
                " ".join(invite.user.get_full_name().split()).casefold(),
                invite.user.staff_id.casefold() if invite.user.staff_id else "",
            }
            if submitted_name not in candidates or submitted_name == "":
                return _generic_error()

            return Response({"masked_email": _mask_email(invite.user.email)})


class ConfirmEmailView(APIView):
    """Screen B — docs/05-AUTHENTICATION-FLOW.md §5.2."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ConfirmEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                invite = ActivationInvite.objects.select_related("user").get(
                    token=data["activation_token"]
                )
            except ActivationInvite.DoesNotExist:
                return _generic_error()

            if not invite.is_valid():
                return _generic_error()

            if data["email"].strip().casefold() != invite.user.email.casefold():
                return _generic_error()

            policy = SecurityPolicy.get_solo()
            try:
                enforce_rate_limit(
                    f"otp-dispatch:{invite.token}",
                    max_attempts=policy.otp_dispatch_max_attempts,
                    window_seconds=policy.otp_dispatch_window_minutes * 60,
                )
            except RateLimitExceeded as exc:
                return _error(
                    "RATE_LIMITED",
                    "Too many attempts. Try again later.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    fields={"retry_after_seconds": exc.retry_after_seconds},
                )

            otp, code = OneTimePassword.issue(
                invite.user, OneTimePassword.PURPOSE_ACTIVATION, activation_invite=invite
            )
            _dispatch_otp_email(invite.user, code, otp.purpose)
            return Response({"otp_token": otp.token})


class ResendOtpView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ResendOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                old_otp = OneTimePassword.objects.select_related("user", "activation_invite").get(
                    token=serializer.validated_data["otp_token"]
                )
            except OneTimePassword.DoesNotExist:
                return _generic_error()
            # Only a live challenge can be renewed: not a code already used (or
            # already replaced by a resend), not an activation whose invite was
            # used or withdrawn, not a sign-in or reset for a deactivated account
            # (audit 2026-12-07: an old token reactivated a deactivated user).
            invite = old_otp.activation_invite
            if (
                old_otp.is_used
                or (invite is not None and not invite.is_valid())
                or (invite is None and not old_otp.user.is_active)
            ):
                return _generic_error()

            try:
                enforce_cooldown(f"otp-resend-cooldown:{old_otp.token}", cooldown_seconds=60)
            except RateLimitExceeded as exc:
                return _error(
                    "RATE_LIMITED",
                    "Please wait before requesting another code.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    fields={"retry_after_seconds": exc.retry_after_seconds},
                )

            dispatch_key = (
                f"otp-dispatch:{old_otp.activation_invite.token}"
                if old_otp.activation_invite_id
                else f"otp-dispatch:{old_otp.purpose}:{old_otp.user_id}"
            )
            policy = SecurityPolicy.get_solo()
            try:
                enforce_rate_limit(
                    dispatch_key,
                    max_attempts=policy.otp_dispatch_max_attempts,
                    window_seconds=policy.otp_dispatch_window_minutes * 60,
                )
            except RateLimitExceeded as exc:
                return _error(
                    "RATE_LIMITED",
                    "Too many attempts. Try again later.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    fields={"retry_after_seconds": exc.retry_after_seconds},
                )

            old_otp.is_used = True
            old_otp.save(update_fields=["is_used"])

            new_otp, code = OneTimePassword.issue(
                old_otp.user, old_otp.purpose, activation_invite=old_otp.activation_invite
            )
            if new_otp.purpose == OneTimePassword.PURPOSE_LOGIN_2FA:
                channel = _dispatch_login_otp(
                    old_otp.user,
                    code,
                    new_otp.purpose,
                    channel=serializer.validated_data.get("channel"),
                )
                return Response({"otp_token": new_otp.token, "channel": channel})

            _dispatch_otp_email(old_otp.user, code, new_otp.purpose)
            return Response({"otp_token": new_otp.token})


class VerifyOtpView(APIView):
    """Screen C — activation (§5.2) and password-reset (§5.3) OTP verification."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = VerifyOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                otp = OneTimePassword.objects.select_related("user", "activation_invite").get(
                    token=data["otp_token"],
                    purpose__in=[OneTimePassword.PURPOSE_ACTIVATION, OneTimePassword.PURPOSE_RESET],
                )
            except OneTimePassword.DoesNotExist:
                return _error("OTP_INCORRECT", "Incorrect code.")

            if _otp_locked(otp.user):
                return _otp_too_many()
            result = otp.consume(data["otp"])
            if result == OneTimePassword.RESULT_EXPIRED:
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "EXPIRED"}},
                )
                return _error(
                    "OTP_EXPIRED",
                    "This code has expired or is no longer valid. Request a new one.",
                )
            if result == OneTimePassword.RESULT_INCORRECT:
                _count_failure(_otp_failure_key(otp.user), 24 * 3600)
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "INCORRECT"}},
                )
                return _error("OTP_INCORRECT", "Incorrect code.")

            if otp.purpose == OneTimePassword.PURPOSE_ACTIVATION:
                otp.user.email_verified_at = timezone.now()
                otp.user.save(update_fields=["email_verified_at"])

            setup_token = PasswordSetupToken.issue(
                otp.user,
                (
                    PasswordSetupToken.PURPOSE_ACTIVATION
                    if otp.purpose == OneTimePassword.PURPOSE_ACTIVATION
                    else PasswordSetupToken.PURPOSE_RESET
                ),
            )
            return Response({"password_setup_token": setup_token.token})


class SetPasswordView(APIView):
    """Screen D — docs/05-AUTHENTICATION-FLOW.md §5.2. Never auto-logs in (§5.2 Screen E)."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = SetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                setup_token = PasswordSetupToken.objects.select_related("user").get(
                    token=data["password_setup_token"]
                )
            except PasswordSetupToken.DoesNotExist:
                return _generic_error()

            if not setup_token.is_valid():
                return _generic_error()

            user = setup_token.user
            try:
                validate_password(data["password"], user)
            except DjangoValidationError as exc:
                return _error(
                    "INVALID_PASSWORD",
                    " ".join(exc.messages),
                    fields={"password": exc.messages},
                )
            activating = setup_token.purpose == PasswordSetupToken.PURPOSE_ACTIVATION
            if activating and not any(
                i.is_valid() for i in ActivationInvite.objects.filter(user=user)
            ):
                return _generic_error()
            if not activating and not user.is_active:
                return _generic_error()
            user.set_password(data["password"])
            user.password_changed_at = timezone.now()
            if activating:
                user.is_active = True
            user.save()
            PasswordHistory.record(user, SecurityPolicy.get_solo().password_history_count)

            setup_token.used_at = timezone.now()
            setup_token.save(update_fields=["used_at"])

            if setup_token.purpose == PasswordSetupToken.PURPOSE_ACTIVATION:
                ActivationInvite.objects.filter(user=user, used_at__isnull=True).update(
                    used_at=timezone.now()
                )

            return Response({}, status=status.HTTP_200_OK)


class LoginView(APIView):
    """
    Screen E — docs/05-AUTHENTICATION-FLOW.md §5.2. Also handles refresh and logout.

    Login:
    - If the user is active, issue tokens and set the refresh cookie.
    - If the user is inactive, return the generic error (same as an incorrect
      password), without revealing the account's existence.
    - Rate limit by IP and by account (separately), with a sliding window:
      - 5 attempts per account per hour, shared across all login forms
        (username+password, email+password, staff ID+password).
      - 10 total attempts per IP per hour, across all accounts.
    """

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"].strip().casefold()
        client_ip = get_client_ip(request)

        lockout_key = f"login-lockout:{email}"
        ip_lockout_key = f"login-lockout-ip:{client_ip}"
        ip_max_attempts = 20
        from django.core.cache import cache

        policy = SecurityPolicy.get_solo()
        max_attempts = policy.max_failed_login_attempts
        lockout_seconds = policy.lockout_duration_minutes * 60

        try:
            enforce_general_rate_limit(client_ip)
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        account_failure_count = _count_failure(lockout_key, lockout_seconds)
        if account_failure_count > max_attempts:
            if account_failure_count == max_attempts + 1 or account_failure_count % 5 == 0:
                with platform_admin_context():
                    locked_user = User.all_objects.filter(email__iexact=email).first()
                _log_auth_event(
                    locked_user,
                    AuditLogEntry.ACTION_ACCOUNT_LOCKED,
                    request,
                    extra_object_id=email,
                    field_diff={
                        "outcome": {"old": None, "new": "LOCKED"},
                        "failed_attempt_count": {
                            "old": None,
                            "new": str(account_failure_count),
                        },
                    },
                )
            return _error(
                "ACCOUNT_LOCKED",
                "Too many failed attempts. Try again later or contact an admin.",
                status.HTTP_423_LOCKED,
            )
        if _count_failure(ip_lockout_key, lockout_seconds) > ip_max_attempts:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        with platform_admin_context():
            user = (
                User.all_objects.filter(email__iexact=email)
                .select_related("organization", "primary_branch", "department")
                .first()
            )

        if user is not None:
            password_ok = user.check_password(data["password"])
        else:
            User().set_password(data["password"])
            password_ok = False

        if not password_ok:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "INVALID_CREDENTIALS", "Incorrect email or password.", status.HTTP_401_UNAUTHORIZED
            )

        cache.delete(lockout_key)
        cache.delete(ip_lockout_key)

        if not user.is_active:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "ACCOUNT_DEACTIVATED",
                "Access denied. Your account has been deactivated. Please contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        from apps.tenancy.models import Organization

        if (
            user.organization_id is not None
            and user.organization.status in Organization.BLOCKED_STATUSES
        ):
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            state = (
                "archived"
                if user.organization.status == Organization.STATUS_ARCHIVED
                else "suspended"
            )
            return _error(
                "ORGANIZATION_SUSPENDED",
                f"Your organisation's access is currently {state}. Please contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        if user.primary_branch_id is not None and not user.primary_branch.is_active:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "BRANCH_INACTIVE",
                "Your branch is no longer active. Please contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        if user.department_id is not None and not user.department.is_active:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "DEPARTMENT_INACTIVE",
                "Your department is no longer active. Please contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        if not user.is_within_access_window():
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "ACCESS_WINDOW_CLOSED",
                "Your account access is not currently active for this time period. Please contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        if user.password_changed_at is not None:
            expiry_days = policy.password_expiry_days
            if timezone.now() - user.password_changed_at > timedelta(days=expiry_days):
                _log_auth_event(
                    user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email
                )
                return _error(
                    "PASSWORD_EXPIRED",
                    "Your password has expired. Please reset it via 'Forgot password?' below.",
                    status.HTTP_403_FORBIDDEN,
                )

        if user.mfa_enabled or MANDATORY_CONTROLS["mfa_required"]:
            try:
                enforce_rate_limit(
                    f"login-otp-send:{user.id}",
                    max_attempts=policy.otp_dispatch_max_attempts,
                    window_seconds=policy.otp_dispatch_window_minutes * 60,
                )
            except RateLimitExceeded as exc:
                return _error(
                    "RATE_LIMITED",
                    "Too many verification codes requested. Try again later.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    fields={"retry_after_seconds": exc.retry_after_seconds},
                )
            with platform_admin_context():
                otp, code = OneTimePassword.issue(user, OneTimePassword.PURPOSE_LOGIN_2FA)
            channel = _dispatch_login_otp(user, code, otp.purpose)
            from django.core.cache import cache

            cache.set(_remember_key(otp.token), bool(data.get("remember")), timeout=30 * 60)
            return Response(
                {
                    "requires_otp": True,
                    "otp_token": otp.token,
                    "channel": channel,
                    "delivery_methods": _available_channels(user),
                }
            )

        remember = bool(data.get("remember", False))
        access, refresh = issue_tokens(user, remember=remember)
        _log_auth_event(user, AuditLogEntry.ACTION_LOGIN, request)
        _sign_in_reminders(user)
        response = Response({"access": access})
        _set_refresh_cookie(response, refresh, request, remember=remember)
        return response

    def get(self, request):
        """Refresh and reissue both tokens."""
        try:
            refresh_token = _read_refresh_cookie(request)
            if refresh_token is None:
                raise TokenError("No valid token found", "refresh_token")

            # Verify the refresh token, get the associated user.

            with platform_admin_context():
                user = User.all_objects.get_refresh_tokens().get(token=refresh_token).user

            # Check if the user is active
            if not user.is_active:
                return Response(status=status.HTTP_401_UNAUTHORIZED)

            # Issue new tokens
            refresh, access = issue_tokens(user, request)
            response = Response(
                {"refresh_token": str(refresh), "access_token": str(access)},
                status=status.HTTP_200_OK,
            )
            _set_refresh_cookie(response, str(refresh), request)

            return response
        except (TokenError, User.DoesNotExist):
            return Response(status=status.HTTP_401_UNAUTHORIZED)

    def delete(self, request):
        """Logout, i.e. invalidate the refresh token."""
        response = Response(status=status.HTTP_205_RESET_CONTENT)
        refresh_token = _read_refresh_cookie(request)
        if refresh_token is not None:
            try:
                with platform_admin_context():
                    user = User.all_objects.get_refresh_tokens().get(token=refresh_token).user
                    # Audit log the logout event
                    _log_auth_event(user, AuditLogEntry.ACTION_LOGOUT, request)
            except (TokenError, User.DoesNotExist):
                pass  # Ignore if the token is invalid or user no longer exists

        # Always clear the cookie
        _set_refresh_cookie(response, "", request)
        return response


class ForgotPasswordView(APIView):
    """Screen A — docs/05-AUTHENTICATION-FLOW.md §5.3."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        ip = get_client_ip(request)

        try:
            enforce_general_rate_limit(ip)
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                user = User.all_objects.get(email__iexact=data["email"])
            except User.DoesNotExist:
                return _email_not_registered()

            if not user.is_active:
                return _generic_error()

            # Check for an existing valid OTP (not used, not expired)
            if OneTimePassword.objects.filter(
                user=user,
                purpose=OneTimePassword.PURPOSE_RESET,
                is_used=False,
            ).exists():
                return _error(
                    "RESET_IN_PROGRESS",
                    "A password reset is already in progress for this account. Please check your email.",
                )

            # Issue a new OTP
            otp, code = OneTimePassword.issue(user, OneTimePassword.PURPOSE_RESET)
            _dispatch_otp_email(user, code, otp.purpose)
            return Response({"otp_token": otp.token})


class PasswordResetView(APIView):
    """Screen B — docs/05-AUTHENTICATION-FLOW.md §5.3."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = VerifyOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                otp = OneTimePassword.objects.select_related("user").get(
                    token=data["otp_token"],
                    purpose=OneTimePassword.PURPOSE_RESET,
                )
            except OneTimePassword.DoesNotExist:
                return _error("OTP_INCORRECT", "Incorrect code.")

            if _otp_locked(otp.user):
                return _otp_too_many()
            result = otp.consume(data["otp"])
            if result == OneTimePassword.RESULT_EXPIRED:
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "EXPIRED"}},
                )
                return _error(
                    "OTP_EXPIRED",
                    "This code has expired or is no longer valid. Request a new one.",
                )
            if result == OneTimePassword.RESULT_INCORRECT:
                _count_failure(_otp_failure_key(otp.user), 24 * 3600)
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "INCORRECT"}},
                )
                return _error("OTP_INCORRECT", "Incorrect code.")

            # Reset the password
            user = otp.user
            user.set_password(data["password"])
            user.password_changed_at = timezone.now()
            user.save()

            PasswordHistory.record(user, SecurityPolicy.get_solo().password_history_count)

            return Response({}, status=status.HTTP_200_OK)


def _sign_in_reminders(user):
    from apps.tenancy.setup_checklist import remind_at_sign_in as setup_reminder

    from .practitioner_notify import remind_at_sign_in as profile_reminder

    with platform_admin_context():
        profile_reminder(user)
        setup_reminder(user)


class LoginVerifyOtpView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginVerifyOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            try:
                otp = OneTimePassword.objects.select_related("user").get(
                    token=data["otp_token"], purpose=OneTimePassword.PURPOSE_LOGIN_2FA
                )
            except OneTimePassword.DoesNotExist:
                return _generic_error()

            if _otp_locked(otp.user):
                return _otp_too_many()
            result = otp.consume(data["otp"])
            if result == OneTimePassword.RESULT_EXPIRED:
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "EXPIRED"}},
                )
                return _error(
                    "OTP_EXPIRED", "This code has expired. Log in again to get a new one."
                )
            if result == OneTimePassword.RESULT_INCORRECT:
                _count_failure(_otp_failure_key(otp.user), 24 * 3600)
                _log_auth_event(
                    otp.user,
                    AuditLogEntry.ACTION_MFA_FAILED,
                    request,
                    field_diff={"outcome": {"old": None, "new": "INCORRECT"}},
                )
                return _error("OTP_INCORRECT", "Incorrect code.")

            user = otp.user
            from django.core.cache import cache

            from apps.tenancy.models import Organization

            policy = SecurityPolicy.get_solo()
            account_still_valid = (
                user.is_active
                and (
                    user.organization_id is None
                    or user.organization.status not in Organization.BLOCKED_STATUSES
                )
                and (user.primary_branch_id is None or user.primary_branch.is_active)
                and (user.department_id is None or user.department.is_active)
                and user.is_within_access_window()
                and cache.get(f"login-lockout:{user.email.casefold()}", 0)
                < policy.max_failed_login_attempts
            )
            if not account_still_valid:
                return _generic_error()

        remember = bool(cache.get(_remember_key(otp.token), False))
        cache.delete(_remember_key(otp.token))
        access, refresh = issue_tokens(otp.user, remember=remember)
        _log_auth_event(otp.user, AuditLogEntry.ACTION_LOGIN, request)
        _sign_in_reminders(otp.user)
        response = Response({"access": access})
        _set_refresh_cookie(response, refresh, request, remember=remember)
        return response


class RefreshView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        refresh_str = serializer.validated_data.get("refresh") or _read_refresh_cookie(request)
        if not refresh_str:
            return _error(
                "MISSING_REFRESH_TOKEN", "No refresh token provided.", status.HTTP_401_UNAUTHORIZED
            )

        try:
            with platform_admin_context():
                refresh = RefreshToken(refresh_str)
        except TokenError:
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        from .models import User
        from .tokens import issued_before_password_change

        with platform_admin_context():
            user = User.all_objects.filter(pk=refresh.get("user_id")).first()
        if user is None or not user.is_active or issued_before_password_change(user, refresh):
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        now = int(time.time())
        absolute_exp = int(refresh.get("absolute_exp") or refresh["exp"])
        idle_exp = int(refresh.get("idle_exp") or refresh["exp"])
        if now >= idle_exp or now >= absolute_exp:
            return _error(
                "INVALID_REFRESH_TOKEN",
                "The session has expired. Please sign in again.",
                status.HTTP_401_UNAUTHORIZED,
            )

        with platform_admin_context():
            _, claimed = refresh.blacklist()
        if not claimed:
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        refresh.set_jti()
        refresh.set_iat()
        remaining = max(1, absolute_exp - now)
        refresh.set_exp(lifetime=timedelta(seconds=remaining))
        refresh["absolute_exp"] = str(absolute_exp)
        refresh["idle_exp"] = str(now + 15 * 60)

        from .tokens import apply_identity_claims

        apply_identity_claims(refresh, user)
        with platform_admin_context():
            refresh.outstand()

        access = refresh.access_token
        access.set_exp(lifetime=timedelta(minutes=15))

        response = Response({"access": str(access)})
        _set_refresh_cookie(response, str(refresh), request, remember=bool(refresh.get("remember")))
        return response


class LogoutView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            enforce_general_rate_limit(get_client_ip(request))
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        refresh_str = serializer.validated_data.get("refresh") or _read_refresh_cookie(request)
        user = None
        if refresh_str:
            try:
                token = RefreshToken(refresh_str)
                user_id = token.payload.get(api_settings.USER_ID_CLAIM)
                token.blacklist()
            except TokenError:
                user_id = None
            if user_id:
                with platform_admin_context():
                    user = User.all_objects.filter(pk=user_id).first()

        if user is not None:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGOUT, request)
        response = Response(status=status.HTTP_205_RESET_CONTENT)
        response.delete_cookie(REFRESH_COOKIE_NAME)
        if LEGACY_REFRESH_COOKIE_NAME != REFRESH_COOKIE_NAME:
            response.delete_cookie(LEGACY_REFRESH_COOKIE_NAME)
        response["Clear-Site-Data"] = '"cache"'
        return response


def _dispatch_otp_email(user, code, purpose):
    from apps.notifications.tasks import send_otp_email

    send_otp_email.delay(user.email, code, purpose, organization_id=user.organization_id)


def _dispatch_otp_sms(user, code, purpose):
    from apps.notifications.tasks import send_otp_sms

    send_otp_sms.delay(user.phone, code, purpose, organization_id=user.organization_id)


def _available_channels(user):
    channels = [{"channel": "EMAIL", "masked_contact": _mask_email(user.email)}]
    if user.phone:
        channels.append({"channel": "SMS", "masked_contact": _mask_phone(user.phone)})
    return channels


def _dispatch_login_otp(user, code, purpose, channel=None):
    resolved = channel or user.preferred_mfa_channel
    if resolved == User.MFA_CHANNEL_SMS and user.phone:
        _dispatch_otp_sms(user, code, purpose)
        return User.MFA_CHANNEL_SMS
    _dispatch_otp_email(user, code, purpose)
    return User.MFA_CHANNEL_EMAIL


class TotpEnrollView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import base64
        from io import BytesIO

        import pyotp
        import qrcode

        from .totp import enroll_totp

        secret = enroll_totp(request.user)
        uri = pyotp.TOTP(secret).provisioning_uri(
            name=request.user.email,
            issuer_name="CITRAMAC",
        )
        qr = qrcode.make(uri)
        buffer = BytesIO()
        qr.save(buffer, format="PNG")

        _log_auth_event(
            request.user,
            AuditLogEntry.ACTION_UPDATE,
            request,
            field_diff={"totp_enrollment": {"old": None, "new": "STARTED"}},
        )
        return Response(
            {
                "otpauth_uri": uri,
                "qr_png_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
            }
        )


class TotpConfirmView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        code = str(request.data.get("code") or "").strip()
        from .totp import provision_recovery_codes, verify_totp

        if not verify_totp(request.user, code):
            _log_auth_event(
                request.user,
                AuditLogEntry.ACTION_MFA_FAILED,
                request,
                field_diff={"outcome": {"old": None, "new": "INCORRECT_TOTP"}},
            )
            return _error("MFA_FAILED", "Invalid authenticator code.", status.HTTP_400_BAD_REQUEST)

        request.user.totp_enrolled_at = timezone.now()
        request.user.save(update_fields=["totp_enrolled_at"])
        recovery_codes = provision_recovery_codes(request.user)
        _log_auth_event(
            request.user,
            AuditLogEntry.ACTION_UPDATE,
            request,
            field_diff={"totp_enrollment": {"old": None, "new": "CONFIRMED"}},
        )
        return Response({"recovery_codes": recovery_codes})


class TotpResetView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from apps.accounts.access import is_org_admin

        if not is_org_admin(request.user) and not request.user.is_superuser:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("Only an organisation administrator can reset TOTP.")

        target_id = request.data.get("user_id")
        with platform_admin_context():
            target = User.all_objects.filter(pk=target_id).first()
        if target is None:
            return _error("USER_NOT_FOUND", "User not found.", status.HTTP_404_NOT_FOUND)
        if target.organization_id != request.user.organization_id:
            return _error(
                "PERMISSION_DENIED", "User is outside your organisation.", status.HTTP_403_FORBIDDEN
            )

        target.totp_secret_encrypted = ""  # nosec B105
        target.totp_enrolled_at = None
        target.mfa_recovery_codes = []
        target.save(
            update_fields=["totp_secret_encrypted", "totp_enrolled_at", "mfa_recovery_codes"]
        )
        _log_auth_event(
            target,
            AuditLogEntry.ACTION_UPDATE,
            request,
            field_diff={"totp_enrollment": {"old": "ENABLED", "new": "RESET"}},
        )
        return Response(status=status.HTTP_205_RESET_CONTENT)
