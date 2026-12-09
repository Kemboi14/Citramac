import secrets
import uuid
from datetime import date

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.db import models, transaction
from django.utils import timezone

from apps.tenancy.managers import TenantScopedManager
from apps.tenancy.models import (
    Branch,
    Department,
    Organization,
    TenantScopedModel,
    TimestampedModel,
)


def _opaque_token():
    return secrets.token_urlsafe(32)


class Permission(models.Model):
    """
    Codename-based permission, e.g. "clinical_encounter.view",
    "billing.approve_writeoff", "audit.view". Deliberately separate from
    django.contrib.auth's built-in Permission/ContentType machinery — RBAC
    here is per-organization assignable (docs/09-SECURITY-COMPLIANCE.md §9.3),
    which the built-in model doesn't support.
    """

    SCOPE_CHOICES = [("ORG", "Organisation"), ("PLATFORM", "Platform team")]

    codename = models.CharField(max_length=150, unique=True)
    # Plain-language name and what it allows (apps.accounts.catalogue).
    label = models.CharField(max_length=150, blank=True)
    description = models.CharField(max_length=500, blank=True)
    module = models.CharField(max_length=40, blank=True)
    # ORG: an Org Admin may grant it to their roles. PLATFORM: the platform
    # team's console only — never on an organisation's role.
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, default="ORG")

    class Meta:
        ordering = ["module", "codename"]

    def __str__(self):
        return self.codename


class Role(TimestampedModel):
    """
    A set of permissions given to people. Two kinds, never mixed
    (apps.accounts.catalogue, "Roles"):

    - PLATFORM (organization=None): Softlink Options' own team. Held only by
      platform accounts; carries only platform permissions.
    - ORG_TEMPLATE, i.e. an organisation role. With an organization it is that
      organisation's own role — a copy of a standard role (system_key set) or
      one it created (system_key blank) — and only its staff can hold it. With
      organization=None it is the standard definition new organisations are
      copied from (apps.accounts.roles.provision_organization_roles); nobody
      is given those rows.

    Deliberately uses the plain default manager, not TenantScopedManager:
    its visibility rule is "your org's roles OR the organization=None rows",
    which TenantScopedManager's single organization_id match can't express.
    The Postgres RLS policy (accounts_role, see migration 0002) enforces
    that exact rule at the database layer regardless.
    """

    SCOPE_PLATFORM = "PLATFORM"
    # Stored value kept from when organisation roles were shared templates.
    SCOPE_ORG_TEMPLATE = "ORG_TEMPLATE"
    SCOPE_ORGANISATION = SCOPE_ORG_TEMPLATE
    SCOPE_CHOICES = [
        (SCOPE_PLATFORM, "Platform team role"),
        (SCOPE_ORG_TEMPLATE, "Organisation role"),
    ]

    name = models.CharField(max_length=100)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="roles",
    )
    scope = models.CharField(max_length=16, choices=SCOPE_CHOICES, default=SCOPE_ORG_TEMPLATE)
    description = models.CharField(max_length=255, blank=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="roles")
    # Which built-in role this is (apps.accounts.catalogue PLATFORM_ROLES /
    # ORGANISATION_ROLES), blank for a role an organisation made itself. Code
    # recognises built-in roles by this, never by name.
    system_key = models.CharField(max_length=40, blank=True, default="")
    # Retired roles stay on record (and on the assignments history) but can't be
    # given to anyone. Only a role nobody holds can be retired.
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["name", "organization"], name="unique_role_name_per_org"
            ),
            models.UniqueConstraint(
                fields=["organization", "system_key"],
                condition=~models.Q(system_key=""),
                name="unique_role_system_key_per_org",
            ),
            models.UniqueConstraint(
                fields=["system_key"],
                condition=~models.Q(system_key="") & models.Q(organization__isnull=True),
                name="unique_role_system_key_definition",
            ),
        ]

    @property
    def is_locked(self):
        from .catalogue import LOCKED_ROLE_KEYS

        return self.system_key in LOCKED_ROLE_KEYS

    def __str__(self):
        scope = self.organization.name if self.organization_id else "platform template"
        return f"{self.name} ({scope})"


class UserManager(TenantScopedManager, BaseUserManager):
    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("User must have an email address")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        # Deliberately NOT running validate_password() here: this is the
        # shared internals of both create_user (invited staff, normally
        # password=None until the real activation flow's SetPasswordView —
        # the one place a user actually chooses their own password, and
        # where SecurityPolicyPasswordValidator is genuinely enforced) and
        # create_superuser (createsuperuser/bootstrap scripts, used by test
        # fixtures across most apps in this codebase). Validating here would
        # apply Django's full validator chain retroactively to every existing
        # test's hardcoded fixture password with no way to verify none of
        # them trip CommonPasswordValidator/UserAttributeSimilarityValidator
        # short of actually running the suite.
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("email_verified_at", None)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True")

        # A superuser row always has organization=None, which can only ever
        # satisfy accounts_user's RLS WITH CHECK via the platform-admin
        # clause (see apps/accounts/migrations/0002_rls.py) — and unlike
        # create_user(), this is called from contexts with no tenant context
        # of their own at all (`manage.py createsuperuser`, a bootstrap
        # script), so it has to establish that context itself rather than
        # relying on a caller to have set one up.
        from apps.tenancy.context import platform_admin_context

        with platform_admin_context():
            return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser):
    """
    docs/06-DATA-MODEL.md §6.1. `organization` is nullable — platform-level
    Super Admin staff (docs/04-MULTI-TENANCY.md §4.1) aren't scoped to a
    tenant, everyone else must have one. is_staff/is_superuser are plain
    fields (not PermissionsMixin) since Django-admin-site access is the only
    thing they gate here — real RBAC is the Role/Permission model above,
    enforced at the API layer (docs/09-SECURITY-COMPLIANCE.md §9.3).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="users",
    )
    primary_branch = models.ForeignKey(
        Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True, related_name="staff_members"
    )

    staff_id = models.CharField(max_length=64, blank=True)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=32, blank=True)
    # Self-service profile picture — every user, any role, any portal
    # (Super Admin/Org Admin/Clinical Workspace) can set their own. Kept
    # off the JWT (avatars can change without forcing a re-login) — fetched
    # via MyProfileView instead.
    avatar = models.ImageField(upload_to="avatars/users/%Y/%m/", null=True, blank=True)

    is_active = models.BooleanField(default=False)
    is_staff = models.BooleanField(default=False)
    is_superuser = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)

    roles = models.ManyToManyField(Role, blank=True, related_name="users")
    branch_access = models.ManyToManyField(Branch, blank=True, related_name="staff_members")

    # Manually toggled by an Org Admin from the Staff & MHP Team roster
    # (citramac_ORG-admin.html "On duty / Off duty" status pill) — there is
    # no shift-scheduling module in this build, so this is a plain presence
    # flag, not derived from a roster/attendance system.
    is_on_duty = models.BooleanField(default=False)
    mfa_enabled = models.BooleanField(default=True)
    MFA_CHANNEL_EMAIL = "EMAIL"
    MFA_CHANNEL_SMS = "SMS"
    MFA_CHANNEL_CHOICES = [(MFA_CHANNEL_EMAIL, "Email"), (MFA_CHANNEL_SMS, "SMS")]
    preferred_mfa_channel = models.CharField(
        max_length=8, choices=MFA_CHANNEL_CHOICES, default=MFA_CHANNEL_EMAIL
    )
    last_login_ip = models.GenericIPAddressField(null=True, blank=True)

    # NULL means "predates this feature" — treated as not-yet-expired by
    # LoginView's password_expiry_days check until this user's next password
    # set establishes a real baseline. Set (and a PasswordHistory row written)
    # only in SetPasswordView, the one place a user actually chooses their own
    # password — see docs note there.
    password_changed_at = models.DateTimeField(null=True, blank=True)

    # Time-bound account access (e.g. a locum or fixed-term contractor) —
    # both null means unrestricted, the default for every ordinary staff
    # member. Checked at every authentication (TenantAwareJWTAuthentication,
    # LoginView, LoginVerifyOtpView in auth_views.py) so an already-issued
    # access token is rejected the moment the window closes, not just at the
    # next login — the same "reject on every call, not just new logins"
    # principle STATUS_SUSPENDED already uses. Also enforced proactively by
    # apps.accounts.tasks.enforce_access_windows (CELERY_BEAT_SCHEDULE,
    # hourly) so `is_active` reflects an expired window even for a user who
    # never attempts to log in again.
    access_starts_at = models.DateTimeField(null=True, blank=True)
    access_ends_at = models.DateTimeField(null=True, blank=True)

    # Encrypted TOTP secret and hashed recovery-code storage
    totp_secret_encrypted = models.TextField(blank=True)
    totp_enrolled_at = models.DateTimeField(null=True, blank=True)
    mfa_recovery_codes = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()
    all_objects = models.Manager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    class Meta:
        base_manager_name = "all_objects"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "staff_id"],
                name="unique_staff_id_per_org",
                condition=~models.Q(staff_id=""),
            )
        ]

    def __str__(self):
        return self.email

    def has_perm(self, perm, obj=None):
        return self.is_superuser

    def has_module_perms(self, app_label):
        return self.is_superuser

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip() or self.email

    def get_short_name(self):
        return self.first_name or self.email

    def is_within_access_window(self, at=None):
        at = at or timezone.now()
        if self.access_starts_at and at < self.access_starts_at:
            return False
        if self.access_ends_at and at >= self.access_ends_at:
            return False
        return True


class ActivationInvite(TenantScopedModel):
    """
    The one-time link an Org Admin sends a pre-provisioned staff member
    (docs/04-MULTI-TENANCY.md §4.5). `token` is what the activation link
    encodes alongside organization_id — it's what makes Screen A of the
    auth flow safe (docs/05-AUTHENTICATION-FLOW.md §5.5): without a valid,
    unexpired token the identify endpoint can't be used as a name-guessing
    oracle across the whole platform.

    `organization` overrides `TenantScopedModel`'s non-nullable FK:
    `organization=None` means a platform-staff invite (Softlink's own team,
    same convention as `User.organization`/`Role.organization`). Every code
    path that creates or reads a `NULL`-organization row here already runs
    inside `apps.tenancy.context.platform_admin_context()`, so the existing
    RLS policy's `is_platform_admin` clause covers it — no policy change was
    needed to add this (see `migrations/0002_rls.py`).
    """

    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, db_index=True, null=True, blank=True
    )
    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="activation_invites"
    )
    token = models.CharField(max_length=64, unique=True, default=_opaque_token)
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    def is_valid(self):
        return self.used_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"invite:{self.token[:8]}… for {self.user.email}"


class RoleAssignment(TenantScopedModel):
    """
    One role a staff member holds at one branch — or at every branch of the
    organization when `branch` is null. The source of truth for what a
    tenant user may do and where (apps.accounts.access); `User.roles` and
    `User.branch_access` are kept in step with it as the union, for the
    many role checks and the JWT claims that read them.

    Org Admin is always organization-wide (branch null).
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="role_assignments")
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="assignments")
    branch = models.ForeignKey(
        Branch, on_delete=models.CASCADE, null=True, blank=True, related_name="role_assignments"
    )
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["user", "role", "branch"], name="unique_role_assignment_per_branch"
            ),
            models.UniqueConstraint(
                fields=["user", "role"],
                condition=models.Q(branch__isnull=True),
                name="unique_org_wide_role_assignment",
            ),
        ]

    def __str__(self):
        return f"{self.user_id}: {self.role_id} @ {self.branch_id or 'all branches'}"


class OneTimePassword(TimestampedModel):
    """
    docs/05-AUTHENTICATION-FLOW.md §5.2 Screen C / §5.3 login 2FA / §5.4
    forgot-password. The 6-digit code is CSPRNG-generated and stored hashed
    (Argon2, via Django's password hasher) — never in plaintext, never
    logged. `token` opaquely addresses this specific OTP challenge so the
    client can reference it without the server having to guess which of a
    user's (possibly several, after a resend) OTP rows is current.
    """

    PURPOSE_ACTIVATION = "ACTIVATION"
    PURPOSE_LOGIN_2FA = "LOGIN_2FA"
    PURPOSE_RESET = "RESET"
    PURPOSE_CHOICES = [
        (PURPOSE_ACTIVATION, "Activation"),
        (PURPOSE_LOGIN_2FA, "Login 2FA"),
        (PURPOSE_RESET, "Password Reset"),
    ]

    MAX_ATTEMPTS = 5
    CODE_TTL_MINUTES = 10

    token = models.CharField(max_length=64, unique=True, default=_opaque_token)
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="otps")
    purpose = models.CharField(max_length=16, choices=PURPOSE_CHOICES)
    code_hash = models.CharField(max_length=128)
    activation_invite = models.ForeignKey(
        ActivationInvite, on_delete=models.CASCADE, null=True, blank=True, related_name="otps"
    )
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)

    @classmethod
    def issue(cls, user, purpose, activation_invite=None):
        code = f"{secrets.randbelow(1_000_000):06d}"
        otp = cls.objects.create(
            user=user,
            purpose=purpose,
            activation_invite=activation_invite,
            code_hash=make_password(code),
            expires_at=timezone.now() + timezone.timedelta(minutes=cls.CODE_TTL_MINUTES),
        )
        return otp, code

    def is_valid(self):
        return (
            not self.is_used
            and self.failed_attempts < self.MAX_ATTEMPTS
            and self.expires_at > timezone.now()
        )

    def check_code(self, code):
        return check_password(code, self.code_hash)

    RESULT_OK = "ok"
    RESULT_EXPIRED = "expired"
    RESULT_INCORRECT = "incorrect"

    def consume(self, code):
        """Check `code` and use this OTP up, one request at a time.

        The row is locked for the check, so two requests sent together with the
        right code can't both succeed, and parallel wrong guesses each count
        against MAX_ATTEMPTS instead of all reading the same count. Returns
        RESULT_OK, RESULT_EXPIRED or RESULT_INCORRECT; on OK this instance is
        refreshed and marked used.
        """
        with transaction.atomic():
            locked = type(self).objects.select_for_update().get(pk=self.pk)
            if not locked.is_valid():
                return self.RESULT_EXPIRED
            if not locked.check_code(code):
                locked.failed_attempts += 1
                locked.save(update_fields=["failed_attempts"])
                return self.RESULT_INCORRECT
            locked.is_used = True
            locked.save(update_fields=["is_used"])
        self.is_used, self.failed_attempts = True, locked.failed_attempts
        return self.RESULT_OK

    def __str__(self):
        return f"otp:{self.token[:8]}… ({self.purpose}) for {self.user.email}"


class PasswordSetupToken(TimestampedModel):
    """Issued after OTP verification succeeds — docs/05-AUTHENTICATION-FLOW.md Screen C→D."""

    PURPOSE_ACTIVATION = "ACTIVATION"
    PURPOSE_RESET = "RESET"
    PURPOSE_CHOICES = [
        (PURPOSE_ACTIVATION, "Activation"),
        (PURPOSE_RESET, "Password Reset"),
    ]

    TOKEN_TTL_MINUTES = 15

    token = models.CharField(max_length=64, unique=True, default=_opaque_token)
    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="password_setup_tokens"
    )
    purpose = models.CharField(max_length=16, choices=PURPOSE_CHOICES)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user, purpose):
        return cls.objects.create(
            user=user,
            purpose=purpose,
            expires_at=timezone.now() + timezone.timedelta(minutes=cls.TOKEN_TTL_MINUTES),
        )

    def is_valid(self):
        return self.used_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"password-setup:{self.token[:8]}… for {self.user.email}"


class PasswordHistory(TimestampedModel):
    """
    Recent password hashes, for the reuse check in
    apps.security.password_validators.SecurityPolicyPasswordValidator
    (SecurityPolicy.password_history_count). Deliberately a plain
    TimestampedModel like OneTimePassword/PasswordSetupToken above, not a
    TenantScopedModel — this is per-user, and User itself is already the
    tenant boundary (apps/accounts/migrations/0002_rls.py).
    """

    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="password_history"
    )
    password_hash = models.CharField(max_length=255)

    class Meta:
        ordering = ["-created_at"]

    @classmethod
    def matches_recent(cls, user, raw_password, count):
        recent_hashes = cls.objects.filter(user=user).values_list("password_hash", flat=True)[
            :count
        ]
        return any(check_password(raw_password, h) for h in recent_hashes)

    @classmethod
    def record(cls, user, count):
        """
        Call right after `user.password` has been set to its new hash
        (`user.set_password(...)` + save). Stores that hash and trims older
        rows beyond `count` for this user.
        """
        cls.objects.create(user=user, password_hash=user.password)
        stale_ids = list(
            cls.objects.filter(user=user)
            .order_by("-created_at")
            .values_list("id", flat=True)[count:]
        )
        if stale_ids:
            cls.objects.filter(id__in=stale_ids).delete()

    def __str__(self):
        return f"password-history for {self.user_id}"


class PractitionerCredential(TenantScopedModel):
    """
    A staff member's professional registration, as verified by the
    organisation — the practitioner profile the statutory recommendation form
    reads (master prompt LGL-R-01/02/08). FHIR: Practitioner.qualification
    (identifier = registration number; issuer and identifier `system` URI are
    VERIFY — guide.md §6, never invented here).

    `mha_recommendation_approved` is the MHA_RECOMMENDATION_APPROVED flag: the
    organisation has confirmed this practitioner is approved to make
    recommendations under the Mental Health Act. Only a credential with a
    verified registration *and* this flag can open or sign an LGL-R form.
    """

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="practitioner_credential"
    )
    registration_number = models.CharField(max_length=64, blank=True)
    registration_body = models.CharField(max_length=150, blank=True)
    registration_verified_at = models.DateTimeField(null=True, blank=True)
    registration_verified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    qualifications = models.CharField(max_length=255, blank=True)
    mha_recommendation_approved = models.BooleanField(default=False)
    mha_approved_at = models.DateTimeField(null=True, blank=True)
    mha_approved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # DHA Health Worker Registry (GET /professionals). `hwr_regulator` is one
    # of the published regulator codes; the HIE accepts no other value, so a
    # cadre registered elsewhere (e.g. counsellors) cannot be looked up there.
    HWR_REGULATOR_CHOICES = [
        ("KMPDC", "KMPDC"),
        ("COC", "COC"),
        ("NCK", "NCK"),
        ("PPB", "PPB"),
    ]
    hwr_regulator = models.CharField(max_length=8, choices=HWR_REGULATOR_CHOICES, blank=True)
    hwr_record = models.JSONField(default=dict, blank=True)
    hwr_checked_at = models.DateTimeField(null=True, blank=True)
    # Practitioner Unique Identifier the Shared Health Record asks for.
    # VERIFY (hie_spec/SOURCE.md gap 4): which registry field carries it is not
    # published, so a person records it from the registry record — never derived.
    hwr_puid = models.CharField(max_length=64, blank=True)

    # NACADA accreditation / licence held by the staff member (addiction
    # treatment practice). FHIR: a further Practitioner.qualification
    # (identifier, period, issuer). NACADA's own accreditation categories and
    # its identifier `system` URI are VERIFY (guide.md §6) — the category is
    # recorded as NACADA wrote it on the certificate, never picked from a list
    # invented here.
    nacada_number = models.CharField(
        "NACADA accreditation / licence no.", max_length=64, blank=True
    )
    nacada_category = models.CharField(max_length=150, blank=True)
    nacada_issued_on = models.DateField(null=True, blank=True)
    nacada_expires_on = models.DateField(null=True, blank=True)
    nacada_verified_at = models.DateTimeField(null=True, blank=True)
    nacada_verified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    # ── Self-service professional profile (2026-11-05) ─────────────────────
    # The practitioner fills these in themself; an Org Admin or a holder of
    # staff.credentials.verify verifies them (apps.accounts.practitioner_profile).
    # VERIFY (guide.md §6): the regulator for each cadre, whether it issues a
    # separate practising licence, and its identifier `system` URIs. The labels
    # below are display names awaiting the owner's confirmation; no code, URI
    # or registry value is derived from them (the HIE registry keeps using
    # `hwr_regulator`, the four codes DHA publishes).
    REGULATOR_CHOICES = [
        ("KMPDC", "Kenya Medical Practitioners and Dentists Council (KMPDC)"),
        ("COC", "Clinical Officers Council (COC)"),
        ("NCK", "Nursing Council of Kenya (NCK)"),
        ("CPB", "Counsellors and Psychologists Board"),
        ("PPB", "Pharmacy and Poisons Board (PPB)"),
        ("KMLTTB", "Kenya Medical Laboratory Technicians and Technologists Board (KMLTTB)"),
        ("OTHER", "Other (name it)"),
    ]
    STATUS_DRAFT = "DRAFT"
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_VERIFIED = "VERIFIED"
    STATUS_RETURNED = "RETURNED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Not submitted"),
        (STATUS_SUBMITTED, "Awaiting verification"),
        (STATUS_VERIFIED, "Verified"),
        (STATUS_RETURNED, "Returned for changes"),
    ]
    # The main registration — the one the Mental Health Act forms print and
    # the Health Worker Registry is searched with. Registrations with further
    # regulators, practising licences, degrees, diplomas and certificates are
    # PractitionerCredentialItem rows (`items`), as many as the person holds.
    # Every document — as many files per slot as the person uploads — is a
    # PractitionerCredentialDocument (2026-11-09).
    regulator = models.CharField(max_length=8, choices=REGULATOR_CHOICES, blank=True)
    indemnity_number = models.CharField(max_length=64, blank=True)
    indemnity_expires_on = models.DateField(null=True, blank=True)
    profile_status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    returned_reason = models.TextField(blank=True)

    def active_items(self):
        return self.items.filter(removed_at__isnull=True)

    def active_documents(self):
        return self.documents.filter(removed_at__isnull=True)

    def current_licences(self):
        """
        The practising licences in force: the latest-expiring licence from each
        issuer. A renewal recorded as a new entry supersedes the old one from
        the same regulator; licences from different regulators stand side by
        side.
        """
        latest = {}
        for item in self.active_items().filter(kind=PractitionerCredentialItem.KIND_LICENCE):
            key = " ".join(item.issuer.lower().split())
            rank = (item.expires_on or date.min, item.created_at)
            held = latest.get(key)
            if held is None or rank > (held.expires_on or date.min, held.created_at):
                latest[key] = item
        return sorted(latest.values(), key=lambda i: (i.expires_on or date.max, i.issuer))

    @property
    def licence_status(self):
        """
        None (no licence recorded), EXPIRED, UNVERIFIED, EXPIRING (≤30 days) or
        VALID — the worst state among the licences in force.
        """
        states = [item.licence_status for item in self.current_licences()]
        for state in ("EXPIRED", "UNVERIFIED", "EXPIRING", "VALID"):
            if state in states:
                return state
        return None

    @property
    def nacada_status(self):
        """None (not recorded), UNVERIFIED, EXPIRED, EXPIRING (≤30 days) or VALID."""
        if not self.nacada_number.strip():
            return None
        if self.nacada_expires_on and self.nacada_expires_on < timezone.localdate():
            return "EXPIRED"
        if not self.nacada_verified_at:
            return "UNVERIFIED"
        if self.nacada_expires_on and (self.nacada_expires_on - timezone.localdate()).days <= 30:
            return "EXPIRING"
        return "VALID"

    @property
    def registration_verified(self):
        return bool(self.registration_number.strip() and self.registration_verified_at)

    def __str__(self):
        return f"credential for {self.user_id}"


class PractitionerCredentialItem(TenantScopedModel):
    """
    One registration with a further regulator, practising licence, degree,
    diploma or certificate a practitioner holds, with its documents (as many
    files as they upload). A person may hold many of each: registrations with
    more than one regulator, licences from more than one regulator, a renewal
    next to the licence it replaced, and every qualification they want on
    record.

    FHIR (not emitted yet): one `Practitioner.qualification` each (identifier
    = number, period = issued/expires, issuer = the regulator or institution,
    code = the qualification). Workforce data, not patient data. VERIFY
    (guide.md §6): the regulators' identifier `system` URIs and any
    qualification code system — none is invented; title and issuer are
    recorded as written on the document.

    Removing an entry hides it (`removed_at`); the row and its file are kept,
    and the review snapshots record what was there when.
    """

    KIND_REGISTRATION = "REGISTRATION"
    KIND_LICENCE = "LICENCE"
    KIND_DEGREE = "DEGREE"
    KIND_DIPLOMA = "DIPLOMA"
    KIND_CERTIFICATE = "CERTIFICATE"
    KIND_OTHER = "OTHER"
    KIND_CHOICES = [
        (KIND_REGISTRATION, "Registration with another regulator"),
        (KIND_LICENCE, "Practising licence"),
        (KIND_DEGREE, "Degree"),
        (KIND_DIPLOMA, "Diploma"),
        (KIND_CERTIFICATE, "Certificate"),
        (KIND_OTHER, "Other qualification"),
    ]
    QUALIFICATION_KINDS = (KIND_DEGREE, KIND_DIPLOMA, KIND_CERTIFICATE, KIND_OTHER)

    credential = models.ForeignKey(
        PractitionerCredential, on_delete=models.CASCADE, related_name="items"
    )
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    # A registration or licence: the regulator picked from the list (display
    # labels only — VERIFY, see PractitionerCredential.REGULATOR_CHOICES).
    # `issuer` then holds its name, or the name typed for "Other".
    regulator = models.CharField(
        max_length=8, choices=PractitionerCredential.REGULATOR_CHOICES, blank=True
    )
    # A qualification's name as on the certificate (e.g. "MBChB"); for a
    # licence, optional (e.g. "Annual practising licence 2027").
    title = models.CharField(max_length=150, blank=True)
    # The regulator that issued the licence, or the awarding institution.
    issuer = models.CharField(max_length=150, blank=True)
    number = models.CharField(max_length=64, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["created_at"]

    @property
    def is_licence(self):
        return self.kind == self.KIND_LICENCE

    @property
    def is_registration(self):
        return self.kind == self.KIND_REGISTRATION

    @property
    def is_qualification(self):
        return self.kind in self.QUALIFICATION_KINDS

    def active_documents(self):
        return self.documents.filter(removed_at__isnull=True)

    @property
    def licence_status(self):
        """For a licence: EXPIRED, UNVERIFIED, EXPIRING (≤30 days) or VALID."""
        today = timezone.localdate()
        if self.expires_on and self.expires_on < today:
            return "EXPIRED"
        if not self.verified_at:
            return "UNVERIFIED"
        if self.expires_on and (self.expires_on - today).days <= 30:
            return "EXPIRING"
        return "VALID"

    def __str__(self):
        return f"{self.kind} for {self.credential_id}"


class PractitionerCredentialDocument(TenantScopedModel):
    """
    One uploaded file on a practitioner's profile. Every slot takes as many
    files as the person needs (a certificate in several pages, front and back,
    a renewal letter): the main registration, NACADA accreditation, indemnity
    cover, or an entry (`item`) — a further registration, licence or
    qualification.

    Removing a file hides it (`removed_at`); the row and the stored file are
    kept, and every download is audited. Workforce data, not patient data —
    no FHIR resource (the entries themselves are Practitioner.qualification).
    """

    SLOT_REGISTRATION = "REGISTRATION"
    SLOT_NACADA = "NACADA"
    SLOT_INDEMNITY = "INDEMNITY"
    SLOT_ITEM = "ITEM"
    SLOT_CHOICES = [
        (SLOT_REGISTRATION, "Registration certificate"),
        (SLOT_NACADA, "NACADA accreditation certificate"),
        (SLOT_INDEMNITY, "Professional indemnity cover"),
        (SLOT_ITEM, "Entry document"),
    ]

    credential = models.ForeignKey(
        PractitionerCredential, on_delete=models.CASCADE, related_name="documents"
    )
    slot = models.CharField(max_length=12, choices=SLOT_CHOICES)
    item = models.ForeignKey(
        PractitionerCredentialItem,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documents",
    )
    file = models.FileField(upload_to="credentials/documents/%Y/%m/")
    original_name = models.CharField(max_length=255, blank=True)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(slot="ITEM", item__isnull=False)
                    | (~models.Q(slot="ITEM") & models.Q(item__isnull=True))
                ),
                name="practitioner_document_item_matches_slot",
            )
        ]

    def __str__(self):
        return f"{self.slot} document for {self.credential_id}"


class PractitionerCredentialReview(TenantScopedModel):
    """
    Append-only history of a practitioner profile: each submission, and each
    verification or return by a reviewer, with what the profile said at that
    moment. Never edited or deleted (a database trigger refuses both), so who
    verified which licence, and when, survives later changes to the profile.
    """

    ACTION_SUBMITTED = "SUBMITTED"
    ACTION_VERIFIED = "VERIFIED"
    ACTION_RETURNED = "RETURNED"
    ACTION_CHOICES = [
        (ACTION_SUBMITTED, "Submitted"),
        (ACTION_VERIFIED, "Verified"),
        (ACTION_RETURNED, "Returned for changes"),
    ]

    credential = models.ForeignKey(
        PractitionerCredential, on_delete=models.PROTECT, related_name="reviews"
    )
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=12, choices=ACTION_CHOICES)
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    reason = models.TextField(blank=True)
    snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.action} {self.user_id}"


class SignatureSpecimen(TenantScopedModel):
    """
    A clinician's drawn specimen signature (owner decisions 2026-11-26), recorded
    once on their professional profile and printed in the signature block of the
    documents they sign by authenticated click ("Signed electronically by … at
    …"). It is a picture of how they sign, not the signature itself: the
    signature is still the authenticated action, and signing is never blocked
    for want of a specimen.

    Append-only versions (a database trigger refuses UPDATE and DELETE): the
    latest is the one in use, a new drawing replaces it and the old one is kept.
    A document prints the specimen that was in use when it was signed
    (`created_at <= signed_at`), so replacing a specimen never changes how an
    earlier document prints. The image is kept in the audit trail only as a
    fingerprint (sysadmin_audit CLINICAL_CONTENT_FIELDS: `image_png`).

    Workforce data, not patient data: no FHIR resource and no EpisodeOfCare hook.
    """

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="signature_specimens")
    image_png = models.BinaryField()
    image_sha256 = models.CharField(max_length=64)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Signature specimens are append-only; record a new one.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Signature specimens are append-only; record a new one.")
