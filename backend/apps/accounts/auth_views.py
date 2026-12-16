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

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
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


_AUTH_OUTCOMES = {
    AuditLogEntry.ACTION_LOGIN_FAILED: AuditLogEntry.OUTCOME_FAILURE,
    AuditLogEntry.ACTION_DISCOVERY_FAILED: AuditLogEntry.OUTCOME_FAILURE,
    AuditLogEntry.ACTION_MFA_FAILED: AuditLogEntry.OUTCOME_FAILURE,
    AuditLogEntry.ACTION_ACCOUNT_LOCKED: AuditLogEntry.OUTCOME_DENIED,
}


def _log_otp_failure(otp, request, reason):
    """MFA_FAILED for a wrong or expired code (never the code), and
    ACCOUNT_LOCKED the moment the account reaches the daily cap."""
    _log_auth_event(
        otp.user,
        AuditLogEntry.ACTION_MFA_FAILED,
        request,
        field_diff={
            "reason": {"old": None, "new": reason},
            "purpose": {"old": None, "new": otp.purpose},
        },
    )
    if reason != "INCORRECT":
        return
    if _count_failure(_otp_failure_key(otp.user), 24 * 3600) == OTP_FAILURES_PER_DAY:
        _log_auth_event(
            otp.user,
            AuditLogEntry.ACTION_ACCOUNT_LOCKED,
            request,
            field_diff={
                "reason": {"old": None, "new": "MFA_FAILURES"},
                "threshold": {"old": None, "new": OTP_FAILURES_PER_DAY},
            },
        )


def _log_lockout(email, request, attempts, max_attempts):
    """ACCOUNT_LOCKED when an email first goes over the limit, then once per
    further refusal while locked (the general rate limit bounds how many)."""
    with platform_admin_context():
        user = User.all_objects.filter(email__iexact=email).first()
    _log_auth_event(
        user,
        AuditLogEntry.ACTION_ACCOUNT_LOCKED,
        request,
        extra_object_id=email,
        field_diff={
            "reason": {"old": None, "new": "PASSWORD_FAILURES"},
            "threshold": {"old": None, "new": max_attempts},
            "state": {
                "old": None,
                "new": "LOCKED" if attempts == max_attempts + 1 else "REFUSED_WHILE_LOCKED",
            },
        },
    )


def _log_auth_event(
    user,
    action,
    request,
    extra_object_id=None,
    field_diff=None,
    outcome=None,
):
    """A sign-in event. Never a password, code or token in `field_diff`."""
    from apps.sysadmin_audit.audit import runtime_fields

    if outcome is None:
        outcome = _AUTH_OUTCOMES.get(action, AuditLogEntry.OUTCOME_SUCCESS)
    AuditLogEntry.objects.create(
        field_diff=field_diff or {},
        outcome=outcome,
        **runtime_fields(),
        organization_id=getattr(user, "organization_id", None) if user else None,
        branch_id=getattr(user, "primary_branch_id", None) if user else None,
        actor_user_id=user.pk if user else None,
        actor_role="Super Admin" if (user and user.is_superuser) else "",
        action=action,
        model="accounts.user",
        object_id=str(user.pk) if user else (extra_object_id or ""),
        source_ip=get_client_ip(request),
        request_id=getattr(request, "request_id", ""),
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
            _log_auth_event(
                None, AuditLogEntry.ACTION_DISCOVERY_FAILED, request, extra_object_id=domain
            )
            return _email_not_registered()
        with platform_admin_context():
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
                # A token that matches no live reset or activation code (made up,
                # or already replaced) answers as a wrong code, so a guessed
                # token reveals nothing about which tokens exist.
                return _error("OTP_INCORRECT", "Incorrect code.")

            if _otp_locked(otp.user):
                return _otp_too_many()
            result = otp.consume(data["otp"])
            if result == OneTimePassword.RESULT_EXPIRED:
                _log_otp_failure(otp, request, "EXPIRED")
                return _error(
                    "OTP_EXPIRED",
                    "This code has expired or is no longer valid. Request a new one.",
                )
            if result == OneTimePassword.RESULT_INCORRECT:
                _log_otp_failure(otp, request, "INCORRECT")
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
            # Only an open invite activates an account; a reset never does.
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
    """Returning-user login — docs/05-AUTHENTICATION-FLOW.md §5.3."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"].strip().casefold()
        client_ip = get_client_ip(request)

        lockout_key = f"login-lockout:{email}"
        # Separate, higher-threshold IP counter — the email-keyed lockout
        # above stops repeated guesses against one account, but does
        # nothing against spraying a handful of guesses each across many
        # different accounts from a single source.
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

        # Each attempt is counted before the password is checked (and the
        # counters cleared on success), so guesses sent together can't all
        # pass a read of the counter before any of them is recorded.
        attempts = _count_failure(lockout_key, lockout_seconds)
        if attempts > max_attempts:
            _log_lockout(email, request, attempts, max_attempts)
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
            # select_related, not a lazy load later: organization/
            # primary_branch/department are all RLS-protected (Branch/
            # Department genuinely so; Organization isn't, but there's no
            # harm eager-loading it too), and every access below this point
            # runs *outside* platform_admin_context — an unauthenticated
            # login request has no tenant context of its own yet, so a
            # lazy-load of an RLS-protected FK out there would find nothing
            # and raise DoesNotExist instead of returning the real row.
            user = (
                User.all_objects.filter(email__iexact=email)
                .select_related("organization", "primary_branch", "department")
                .first()
            )

        # Argon2-verify a real password even when there's no user at all to
        # check it against, so this path takes comparable time to the "wrong
        # password for a real user" path below — otherwise the two are
        # distinguishable by response time alone, regardless of the
        # identical error message/status. Mirrors Django's own
        # ModelBackend.authenticate() decoy-hash pattern for the same
        # reason. Deliberately checked for an inactive user too (not
        # decoy'd) — a deactivated account gets its own ACCOUNT_DEACTIVATED
        # message below once the password is confirmed correct, which by
        # its own design only ever reveals account state to whoever already
        # proved they hold the real password (see that check's comment).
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
        # Take back only this attempt's count: clearing the per-IP counter on any
        # correct password would let one valid account reset it between guesses
        # at others, and keeping it would lock out a clinic behind one address.
        try:
            cache.decr(ip_lockout_key)
        except ValueError:
            pass

        # Only reached after a *correct* password, so telling a deactivated
        # account apart from a wrong password here doesn't let a stranger
        # enumerate accounts — it only tells someone who already holds the
        # real password (a former colleague, a leaked credential) that this
        # specific account exists and is deactivated, a deliberately
        # accepted trade-off in exchange for the account holder getting a
        # clear "access denied" instead of a misleading "wrong password".
        if not user.is_active:
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            return _error(
                "ACCOUNT_DEACTIVATED",
                "Access denied. Your account has been deactivated. Please contact your "
                "administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        # Only reached after a *correct* password, so disclosing the
        # account/org state here isn't a new enumeration vector (the caller
        # already proved account ownership). Specifically SUSPENDED, not
        # just `not is_active` — a brand-new org is also `is_active=False`
        # while PENDING_VERIFICATION, and that must not block its own Org
        # Admin from logging in and using the platform.
        from apps.tenancy.models import Organization

        if (
            user.organization_id is not None
            and user.organization.status in Organization.BLOCKED_STATUSES
        ):
            _log_auth_event(user, AuditLogEntry.ACTION_LOGIN_FAILED, request, extra_object_id=email)
            # One code for both blocked states (the frontend's forced sign-out
            # keys off it); the message says which one applies.
            state = (
                "archived"
                if user.organization.status == Organization.STATUS_ARCHIVED
                else "suspended"
            )
            return _error(
                "ORGANIZATION_SUSPENDED",
                f"Your organisation's access is currently {state}. Please contact your "
                "administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        # Same "only after a correct password" reasoning as the org check
        # above. Branch/Department are plain is_active toggles (no
        # SUSPENDED-vs-PENDING distinction to worry about, unlike
        # Organization), so a straight `not is_active` is the right test.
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
                "Your account access is not currently active for this time period. Please "
                "contact your administrator.",
                status.HTTP_403_FORBIDDEN,
            )

        # NULL password_changed_at means "predates this feature" — grandfathered
        # in as not-yet-expired until this user's next real password set (via
        # the reset flow below) establishes a baseline, rather than locking out
        # every existing account the moment this ships.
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

        # `no_organization` (sent when discovery returned generic branding) is
        # no longer refused for an organisation account: discovery now gives
        # generic branding to any email it won't link to an organisation (so it
        # can't be used to look up who works where), and the password and
        # second factor decide the sign-in, not which page it started from.

        # MFA is a mandatory control (apps.security.models.MANDATORY_CONTROLS):
        # it applies to every account, whatever the per-user flag says.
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
            # The cookie is set when the second factor is verified; keep the
            # "remember me" choice until then (it used to be lost there).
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


def _sign_in_reminders(user):
    """
    After a successful sign-in: ask the person to complete their professional
    profile while something is outstanding, and an Org Admin to finish the
    organisation's setup. One notice per outstanding state, so signing in again
    doesn't repeat it. Never blocks or fails the sign-in.
    """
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
                _log_otp_failure(otp, request, "EXPIRED")
                return _error(
                    "OTP_EXPIRED", "This code has expired. Log in again to get a new one."
                )
            if result == OneTimePassword.RESULT_INCORRECT:
                _log_otp_failure(otp, request, "INCORRECT")
                return _error("OTP_INCORRECT", "Incorrect code.")

            # Re-validate account/org state and the lockout counter, closing
            # the window between a correct password and OTP entry (the
            # OTP's own 10-minute TTL) during which the account could have
            # been deactivated, locked out, or its organization suspended.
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

        from django.core.cache import cache

        remember = bool(cache.get(_remember_key(otp.token), False))
        cache.delete(_remember_key(otp.token))
        access, refresh = issue_tokens(otp.user, remember=remember)
        _log_auth_event(otp.user, AuditLogEntry.ACTION_LOGIN, request)
        _sign_in_reminders(otp.user)
        response = Response({"access": access})
        _set_refresh_cookie(response, refresh, request, remember=remember)
        return response


class RefreshView(APIView):
    """
    Reads the refresh token from the httpOnly cookie, rotates it, and writes
    the rotated one back — per docs/05-AUTHENTICATION-FLOW.md §5.3.

    Previously a thin wrapper around SimpleJWT's own TokenRefreshSerializer.
    Reimplemented manually (still using RefreshToken directly, same class the
    stock serializer uses internally) because the stock serializer always
    mints the new access/refresh pair with the static SIMPLE_JWT lifetimes —
    it has no hook to apply SecurityPolicy.session_timeout_minutes/
    token_expiry_minutes, which would otherwise silently revert to the
    hardcoded defaults after every refresh. jti/exp/iat are set in the same
    order the library's own rotation does internally.

    Deliberately does NOT call issue_tokens()/_enforce_concurrent_session_cap
    — a refresh continues an existing session (old jti blacklisted, new one
    minted 1:1), it isn't a new login, so it shouldn't count against
    max_concurrent_sessions.
    """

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
            # Same pre-auth lookup problem as everywhere else here — the
            # blacklist check queries simplejwt's own OutstandingToken/
            # BlacklistedToken tables, not request-bound tenant context.
            with platform_admin_context():
                refresh = RefreshToken(refresh_str)
        except TokenError:
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        policy = SecurityPolicy.get_solo()

        from .models import User
        from .tokens import apply_identity_claims, issued_before_password_change

        with platform_admin_context():
            user = User.all_objects.filter(pk=refresh.get("user_id")).first()
        if user is None or not user.is_active or issued_before_password_change(user, refresh):
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        # Claim the old token: of two refreshes sent with it at once, only the
        # one that blacklists it first gets a new token (no replay fork).
        with platform_admin_context():
            _, claimed = refresh.blacklist()
        if not claimed:
            return _error(
                "INVALID_REFRESH_TOKEN",
                "Refresh token is invalid or expired.",
                status.HTTP_401_UNAUTHORIZED,
            )

        refresh.set_jti()
        refresh.set_exp(lifetime=timedelta(minutes=policy.session_timeout_minutes))
        refresh.set_iat()

        # Re-read identity claims (branches, role) rather than carrying the
        # old token's forward — see tokens.apply_identity_claims.
        apply_identity_claims(refresh, user, policy.session_timeout_minutes)
        # Record the rotated token, so logout, the session cap and a password
        # reset can revoke it (only the first login token was recorded).
        with platform_admin_context():
            refresh.outstand()

        access = refresh.access_token
        access.set_exp(lifetime=timedelta(minutes=policy.token_expiry_minutes))

        response = Response({"access": str(access)})
        _set_refresh_cookie(response, str(refresh), request, remember=bool(refresh.get("remember")))
        return response


class LogoutView(APIView):
    """Revoke the refresh token and clear its cookie.

    The refresh token is what is being revoked, and holding it is the proof, so
    logout does not need a live access token: a user idle past the access
    token's 15 minutes must still be able to log out, or their refresh token
    would stay valid server-side until it expires. Authentication is skipped
    so an expired Bearer header can't turn logout into a 401."""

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
        # A shared clinic computer keeps nothing from this session in the
        # browser's HTTP cache once someone signs out.
        response["Clear-Site-Data"] = '"cache"'
        return response


class ForgotPasswordView(APIView):
    """
    docs/05-AUTHENTICATION-FLOW.md §5.3 — reuses the OTP + set-password
    building blocks. An email with no active account is refused with
    EMAIL_NOT_REGISTERED (owner's decision, 2026-12-01, accepting that this
    shows whether an email has an account).
    """

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().casefold()
        client_ip = get_client_ip(request)

        try:
            enforce_general_rate_limit(client_ip)
            enforce_rate_limit(
                f"forgot-password-ip:{client_ip}", max_attempts=20, window_seconds=600
            )
            enforce_rate_limit(f"forgot-password:{email}", max_attempts=5, window_seconds=1800)
        except RateLimitExceeded as exc:
            return _error(
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                status.HTTP_429_TOO_MANY_REQUESTS,
                fields={"retry_after_seconds": exc.retry_after_seconds},
            )

        with platform_admin_context():
            user = User.all_objects.filter(email__iexact=email, is_active=True).first()

        if user is None:
            return _email_not_registered()

        otp, code = OneTimePassword.issue(user, OneTimePassword.PURPOSE_RESET)
        _dispatch_otp_email(user, code, otp.purpose)
        return Response({"otp_token": otp.token})


def _dispatch_otp_email(user, code, purpose):
    from apps.notifications.tasks import send_otp_email

    send_otp_email.delay(user.email, code, purpose, organization_id=user.organization_id)


def _dispatch_otp_sms(user, code, purpose):
    from apps.notifications.tasks import send_otp_sms

    send_otp_sms.delay(user.phone, code, purpose, organization_id=user.organization_id)


def _available_channels(user):
    """
    Delivery options the tenant-branded MFA screen (docs/14-TENANT-BRANDED-
    LOGIN-UX.md) can offer this user — SMS only appears if a phone number is
    actually on file.
    """
    channels = [{"channel": "EMAIL", "masked_contact": _mask_email(user.email)}]
    if user.phone:
        channels.append({"channel": "SMS", "masked_contact": _mask_phone(user.phone)})
    return channels


def _dispatch_login_otp(user, code, purpose, channel=None):
    """
    Sends a login-2FA OTP via `channel` (falls back to the user's
    preferred_mfa_channel, then EMAIL if SMS was requested/preferred but no
    phone is on file) and returns which channel actually got used.
    """
    resolved = channel or user.preferred_mfa_channel
    if resolved == User.MFA_CHANNEL_SMS and user.phone:
        _dispatch_otp_sms(user, code, purpose)
        return User.MFA_CHANNEL_SMS
    _dispatch_otp_email(user, code, purpose)
    return User.MFA_CHANNEL_EMAIL
