import uuid
from datetime import timedelta

from rest_framework_simplejwt.tokens import RefreshToken

from apps.sysadmin_audit.context import set_audit_session
from apps.tenancy.context import platform_admin_context

from .access import branches_for

# Which shell a multi-role user lands in first: Org Admin's console, then the
# Auditor's audit log, then the Clinical Workspace. They switch shells from
# the sidebar (`roles` carries everything they hold). Recognised by key; the
# `role` claim carries the role's name, which for these locked roles is fixed
# (and no other role may take it), so the frontend's routing on it holds.
_LANDING_PRIORITY = ("org_admin", "auditor")


def _primary_role_name(user):
    if user.is_superuser:
        return "SUPER_ADMIN"
    roles = sorted(user.roles.values_list("name", "system_key"))
    for wanted in _LANDING_PRIORITY:
        for name, key in roles:
            if key == wanted:
                return name
    return roles[0][0] if roles else ""


def apply_identity_claims(token, user, session_timeout_minutes=None):
    """
    The user-identity claims every token carries (organization, branches,
    role, name). Shared by a new login (issue_tokens) and by RefreshView's
    rotation, so a refreshed session reflects the user's *current* branch
    access and role rather than whatever they were at first login — an
    admin's change to someone's branches otherwise only took effect at
    their next full sign-in.
    """
    token["organization_id"] = str(user.organization_id) if user.organization_id else None
    # branch_access (tenancy_branch) and roles (accounts_role) are both
    # RLS-protected. Both callers run with no tenant context of their own —
    # LoginView/LoginVerifyOtpView after their own platform_admin_context()
    # block has closed, and RefreshView, which is unauthenticated (AllowAny)
    # by design — so without this wrapper these queries
    # silently return nothing (empty branch_ids every time; role only
    # "works" by coincidence when the assigned Role happens to be a
    # NULL-organization platform template, per accounts_role's RLS policy —
    # see apps/accounts/migrations/0002_rls.py's own comment on why that
    # table's policy has an extra clause Branch's doesn't).
    with platform_admin_context():
        token["branch_ids"] = [str(bid) for bid in branches_for(user).values_list("id", flat=True)]
        token["role"] = _primary_role_name(user)
        token["roles"] = sorted(user.roles.values_list("name", flat=True))
    token["email"] = user.email
    token["first_name"] = user.first_name
    token["last_name"] = user.last_name
    if session_timeout_minutes is not None:
        token["session_timeout_minutes"] = session_timeout_minutes


def issued_before_password_change(user, token):
    """A token minted before the user's last password change: a reset must sign
    out every session it was meant to end (audit 2026-12-07)."""
    changed, iat = user.password_changed_at, token.get("iat")
    return bool(changed and iat and int(iat) < int(changed.timestamp()))


def issue_tokens(user, remember=False):
    """
    Embeds organization_id, branch_ids[], and role in the JWT claims so
    TenantMiddleware-equivalent scoping can happen without an extra DB hop —
    docs/05-AUTHENTICATION-FLOW.md §5.5. Setting claims on the refresh token
    before accessing .access_token means SimpleJWT copies them onto the
    access token too (its default no_copy_claims only excludes a handful of
    reserved claims like jti/exp).

    Also carries the user's own name/email — non-sensitive (it's their own
    data), and lets the shell chrome (Phase 2, docs/03-DESIGN-SYSTEM.md §3.3
    sidebar-foot) render a name/avatar without a separate /me round-trip.

    Token lifetimes are overridden per SecurityPolicy (session_timeout_minutes/
    token_expiry_minutes) rather than the static SIMPLE_JWT settings — read
    live at issuance, same pattern as throttling.enforce_general_rate_limit
    and LoginView's lockout checks. This is a new login (called from
    LoginView's direct path and LoginVerifyOtpView only, never from
    RefreshView's rotation, which continues an existing session rather than
    starting one), so it's also the point where SecurityPolicy.max_concurrent_
    sessions gets enforced — see _enforce_concurrent_session_cap below.
    """
    from apps.security.models import SecurityPolicy

    policy = SecurityPolicy.get_solo()

    refresh = RefreshToken.for_user(user)
    refresh.set_exp(lifetime=timedelta(minutes=policy.session_timeout_minutes))
    apply_identity_claims(refresh, user, policy.session_timeout_minutes)
    # One id per sign-in: rotation keeps it and access tokens copy it, so the
    # audit trail can group a session's actions without storing a token.
    refresh["sid"] = uuid.uuid4().hex
    set_audit_session(refresh["sid"])
    if remember:
        # Carried through every rotation, so RefreshView keeps the cookie
        # persistent for a "remember me" sign-in (it was dropped on the first
        # refresh).
        refresh["remember"] = True

    access = refresh.access_token
    access.set_exp(lifetime=timedelta(minutes=policy.token_expiry_minutes))

    _enforce_concurrent_session_cap(user, policy.max_concurrent_sessions)

    return str(access), str(refresh)


def _enforce_concurrent_session_cap(user, max_concurrent_sessions):
    """
    Blacklists the oldest outstanding refresh tokens beyond the cap, reusing
    simplejwt's own token_blacklist app (rest_framework_simplejwt.
    token_blacklist, already installed) instead of a new table.
    RefreshToken.for_user() above already recorded an OutstandingToken row
    for the session just issued (and for every prior login) — the same
    mechanism that already makes LogoutView's RefreshToken(...).blacklist()
    call work. A blacklisted refresh token can't be used to get a new access
    token once the current one expires; this doesn't revoke an already-issued
    access token instantly, the same tolerance LogoutView already has today.
    """
    if max_concurrent_sessions <= 0:
        return

    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

    outstanding = (
        OutstandingToken.objects.filter(user=user)
        .exclude(id__in=BlacklistedToken.objects.values_list("token_id", flat=True))
        .order_by("-created_at")
    )
    for token in outstanding[max_concurrent_sessions:]:
        BlacklistedToken.objects.get_or_create(token=token)
