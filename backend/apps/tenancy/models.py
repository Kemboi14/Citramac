import uuid

from django.db import models

from .managers import TenantScopedManager

# Never auto-registered against a tenant's email_domains (register_email_domain
# below) — a free-mail domain shared by millions of unrelated people can't be
# meaningfully "owned" by one organization, and doing so anyway makes every
# other user of that provider resolve to this org's branding at tenant
# discovery (apps.accounts.auth_views.TenantDiscoveryView).
PUBLIC_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "aol.com",
        "protonmail.com",
        "gmx.com",
        "mail.com",
        "yandex.com",
        "zoho.com",
    }
)


# Tenant verticals whose branches are registered health facilities (KMPDC) —
# a hospital/healthcare provider, or an individual practitioner's practice.
# Schools, universities and corporates run wellness services under another
# registration and aren't held to the facility identifiers.
HEALTH_PROVIDER_ORG_TYPES = frozenset({"HOSPITAL", "INDIVIDUAL"})


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantScopedModel(TimestampedModel):
    """
    Base for every tenant-scoped table (docs/04-MULTI-TENANCY.md §4.2, §4.3).
    `objects` is the safe, auto-filtered manager; `all_objects` is the
    unfiltered manager Django uses internally (cascades, etc.) so those
    don't get silently short-circuited by tenant scoping.
    """

    # UUID primary keys platform-wide, per docs/06-DATA-MODEL.md §6.7 (avoids
    # sequential ID leakage across tenants, simplifies future sharding).
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenancy.Organization", on_delete=models.PROTECT, db_index=True
    )

    objects = TenantScopedManager()
    all_objects = models.Manager()

    # Set per model by apps.tenancy.branch_scope at startup.
    branch_scope_path = None
    # The client field a row is scoped through when it reaches no branch.
    branch_scope_patient = None
    stamps_working_branch = False

    class Meta:
        abstract = True
        base_manager_name = "all_objects"

    def save(self, *args, **kwargs):
        # stamps_working_branch: the name of the branch field to stamp, or False.
        field = self.stamps_working_branch
        if field and self._state.adding and getattr(self, f"{field}_id") is None:
            from .context import get_active_branch_id

            working = get_active_branch_id()
            setattr(self, f"{field}_id", uuid.UUID(working) if working else None)
        super().save(*args, **kwargs)


class SubscriptionPlan(models.Model):
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=32, unique=True)
    max_branches = models.IntegerField()
    max_staff_seats = models.IntegerField(null=True, blank=True, help_text="Blank = unlimited.")
    included_modules = models.JSONField(default=list, blank=True)
    price_monthly = models.DecimalField(max_digits=14, decimal_places=2)
    # Monthly rates per unit, set by Super Admin (owner decision 2026-11-26).
    # Blank = that unit is not charged on this plan; a statement shows it as
    # "No rate set". Never seeded with a number. See subscription_billing.py.
    rate_per_branch = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, help_text="Per active branch."
    )
    rate_per_private_room = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, help_text="Per private room."
    )
    rate_per_shared_room = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, help_text="Per shared room."
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["price_monthly"]

    def __str__(self):
        return self.name


class Organization(TimestampedModel):
    """The tenant itself — not tenant-scoped (it IS the tenant)."""

    FACILITY_TYPE_CHOICES = [
        ("GENERAL_HOSPITAL", "General Hospital"),
        ("MENTAL_HEALTH_MHP", "Mental Health / MHP Centre"),
        ("DISPENSARY", "Dispensary / Level 2-3"),
        ("CLINIC", "Outpatient Clinic"),
    ]
    ISOLATION_MODE_CHOICES = [
        ("SHARED", "Shared"),
        ("DEDICATED_DB", "Dedicated"),
    ]
    # CITRAMAC is sold beyond hospitals (school clinics, corporate wellness,
    # solo practitioners) — org_type is the tenant-vertical axis, orthogonal
    # to facility_type (which is a *clinical* facility classification that
    # only makes sense for org_type=HOSPITAL).
    ORG_TYPE_CHOICES = [
        ("HOSPITAL", "Hospital / Healthcare Provider"),
        ("SCHOOL", "School"),
        ("UNIVERSITY", "University"),
        ("CORPORATE", "Corporate"),
        ("INDIVIDUAL", "Individual Practitioner"),
    ]
    OWNERSHIP_CHOICES = [
        ("PRIVATE", "Private"),
        ("PUBLIC", "Public"),
        ("FAITH_BASED", "Faith-Based"),
        ("NGO", "NGO / Not-for-profit"),
        ("PARTNERSHIP", "Partnership"),
        ("OTHER", "Other"),
    ]
    STATUS_PENDING = "PENDING_VERIFICATION"
    STATUS_ACTIVE = "ACTIVE"
    STATUS_SUSPENDED = "SUSPENDED"
    # Offboarded tenant (subscription ended and not renewed). Its data is
    # kept in full — never deleted — and it is restored by setting it
    # ACTIVE again. Blocks sign-in exactly like SUSPENDED.
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending Verification"),
        (STATUS_ACTIVE, "Active"),
        (STATUS_SUSPENDED, "Suspended"),
        (STATUS_ARCHIVED, "Archived"),
    ]
    # Statuses whose staff can't sign in or use an already-issued token.
    BLOCKED_STATUSES = frozenset({STATUS_SUSPENDED, STATUS_ARCHIVED})

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    org_type = models.CharField(max_length=16, choices=ORG_TYPE_CHOICES, default="HOSPITAL")
    facility_type = models.CharField(max_length=32, choices=FACILITY_TYPE_CHOICES)
    ownership_type = models.CharField(max_length=16, choices=OWNERSHIP_CHOICES, default="PRIVATE")
    # The registration/identity code required of every org type — DHA MFL
    # code for hospitals, MoE registration for schools, CUE charter for
    # universities, BRS registration for corporates, professional council
    # license number for individual practitioners. Kept as one field/label
    # driven by org_type rather than five mutually-exclusive columns.
    dha_facility_code = models.CharField(max_length=64, blank=True)
    sha_provider_code = models.CharField(max_length=64, blank=True)
    country = models.CharField(max_length=100, blank=True, default="Kenya")
    county = models.CharField(max_length=100, blank=True)
    sub_county = models.CharField(max_length=100, blank=True)
    subscription_plan = models.ForeignKey(
        SubscriptionPlan, on_delete=models.PROTECT, null=True, blank=True
    )
    theme_overrides = models.JSONField(default=dict, blank=True)
    enabled_modules = models.JSONField(default=list, blank=True)
    isolation_mode = models.CharField(
        max_length=16, choices=ISOLATION_MODE_CHOICES, default="SHARED"
    )
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    # Kept in sync with `status` by save() below — several existing call
    # sites (admin, onboard_tenant, DHA sandbox seeding) already read/write
    # this boolean directly and predate `status`.
    is_active = models.BooleanField(default=True)
    mfl_verified_at = models.DateTimeField(null=True, blank=True)

    # Tenant-branded login (docs/14-TENANT-BRANDED-LOGIN-UX.md) — surfaced by
    # AuthTenantDiscoveryView before any credential is touched, so a staff
    # member sees their own org's mark, not a generic CITRAMAC page.
    email_domains = models.JSONField(
        default=list,
        blank=True,
        help_text="Email domains (e.g. 'cafric.org') that route to this tenant at login.",
    )
    logo_url = models.URLField(blank=True)
    # A square icon used only inside the app — this organisation's sidebar (Org
    # Admin and clinical workspace). The logo stays for its branded login screen.
    icon_url = models.URLField(blank=True)
    login_image_url = models.URLField(
        blank=True, help_text="Optional background image for the tenant login panel."
    )
    tagline = models.CharField(max_length=255, blank=True)
    primary_color = models.CharField(
        max_length=7,
        default="#2e705f",
        help_text=(
            "Hex color, e.g. #2e705f — overrides the default brand green "
            "on this tenant's login page only."
        ),
    )
    support_email = models.EmailField(blank=True)
    # Where "Send to NACADA" emails the NDO report. Set by an Org Admin in
    # Branch Settings → NACADA reporting (or on the NACADA report page); blank
    # means the report cannot be sent to NACADA.
    nacada_report_email = models.EmailField(blank=True)
    support_phone = models.CharField(max_length=32, blank=True)
    website = models.URLField(blank=True)

    # Self-service SMTP (Org Admin's own "Email Configuration" settings
    # screen) — lets a tenant send its own OTP/invite/notification email
    # through its own mail server instead of the platform default. Blank
    # email_host means "not configured"; apps.notifications.email falls
    # back to PlatformEmailSettings, then settings.py, in that order.
    email_host = models.CharField(max_length=255, blank=True)
    email_port = models.PositiveIntegerField(null=True, blank=True)
    email_host_user = models.CharField(max_length=255, blank=True)
    # Fernet-encrypted (apps/tenancy/crypto.py), same pattern as
    # Branch.sha_api_credentials_encrypted — never round-tripped in
    # plaintext via the API.
    email_host_password_encrypted = models.TextField(blank=True)
    email_use_tls = models.BooleanField(default=True)
    email_use_ssl = models.BooleanField(default=False)
    email_from_address = models.CharField(
        max_length=255,
        blank=True,
        help_text="e.g. 'Cafric Demo <notifications@cafric.org>'. Blank uses the platform default.",
    )

    # Psychotherapy note assistance — two keys. Super Admin *allows* each
    # capability for this organisation (platform-side: the AI provider's
    # data-processing agreement is in place); the organisation's Org Admin then
    # *turns it on* after its own data-protection review. Effective only when
    # both are set and the platform switch/API key exist (care_pathway/psy_ai.py).
    # AI additionally needs each client's recorded consent. Saves are audited.
    psy_ai_allowed = models.BooleanField(default=False)
    psy_ai_enabled = models.BooleanField(default=False)
    psy_dictation_allowed = models.BooleanField(default=False)
    psy_dictation_enabled = models.BooleanField(default=False)
    psy_assist_changed_by = models.CharField(max_length=255, blank=True)
    psy_assist_changed_at = models.DateTimeField(null=True, blank=True)
    # Clinical meeting 2026-12-18 (item 33): the facility's own waiting areas
    # offered at triage ("Where the person waits") — [{"code", "display",
    # "active"}]; empty means the standard list (care_pathway.facility_settings).
    waiting_areas = models.JSONField(default=list, blank=True)
    # The patient category a new registration starts with (Patient.CARE_TYPE_CHOICES
    # code); blank means the platform default, Outpatient.
    default_patient_category = models.CharField(max_length=32, blank=True)
    facility_settings_changed_by = models.CharField(max_length=255, blank=True)
    facility_settings_changed_at = models.DateTimeField(null=True, blank=True)

    # Self-service SMS gateway (Org Admin's own "SMS Configuration" settings
    # screen, right next to Email Configuration) — used for OTP-over-SMS
    # (apps.accounts.auth_views) and appointment reminders
    # (apps.client_registry.tasks.send_appointment_reminders). Onfon Media
    # (https://www.docs.onfonmedia.co.ke/rest/sms/) is the only gateway
    # wired up today (sms_provider exists so a second gateway can be added
    # later without another migration); blank sms_sender_id/sms_client_id
    # means "not configured", same fallback semantics as email_host: falls
    # back to PlatformSmsSettings, then settings.py's ONFON_* env vars, then
    # an honest stub log — see apps.notifications.sms.
    SMS_PROVIDER_CHOICES = [("onfon", "Onfon Media")]
    sms_provider = models.CharField(max_length=20, choices=SMS_PROVIDER_CHOICES, default="onfon")
    sms_sender_id = models.CharField(
        max_length=32,
        blank=True,
        help_text="Onfon 'Sender ID' — must be an Approved Sender ID on your Onfon account.",
    )
    sms_client_id = models.CharField(max_length=255, blank=True, help_text="Onfon 'Client ID'.")
    # Fernet-encrypted (apps/tenancy/crypto.py), same pattern as
    # email_host_password_encrypted — never round-tripped in plaintext via
    # the API.
    sms_access_key_encrypted = models.TextField(
        blank=True, help_text="Onfon 'Access Key' (sent as the AccessKey header)."
    )
    sms_api_key_encrypted = models.TextField(blank=True, help_text="Onfon 'API Key'.")

    def save(self, *args, **kwargs):
        self.is_active = self.status == self.STATUS_ACTIVE
        if self.email_domains:
            # Normalize on every save so a manually-typed "Cafric.org" in
            # Django admin still matches TenantDiscoveryView's casefolded
            # lookup (apps.accounts.auth_views._email_domain) — this field
            # used to be written with no normalization at all, so mixed-case
            # values already on a row would otherwise never match.
            normalized = []
            for domain in self.email_domains:
                cleaned = domain.strip().casefold()
                if cleaned and cleaned not in normalized:
                    normalized.append(cleaned)
            self.email_domains = normalized
        super().save(*args, **kwargs)

    def register_email_domain(self, email):
        """
        Ensures this org's `email_domains` includes the domain of `email` —
        call this whenever a real staff member (org_admin invite, staff
        invite, onboard_tenant/invite_staff CLI) is provisioned for this
        organization, so the tenant-branded login's discovery step
        (TenantDiscoveryView, apps.accounts.auth_views) can actually find
        this org for that person going forward instead of relying on an
        admin to remember to edit `email_domains` by hand (or an org
        created via the API, whose CreateOrganizationSerializer never had
        an email_domains field at all). A no-op if the domain is already
        registered (case-insensitively) — safe to call on every invite.

        Silently skipped (not an error — provisioning must still succeed)
        for two cases where registering would corrupt tenant discovery
        rather than help it: a public/free-mail domain (PUBLIC_EMAIL_DOMAINS
        above), and a domain another organization has already claimed —
        first claim wins, since TenantDiscoveryView's lookup can only ever
        return one organization for a given domain.
        """
        domain = (email or "").strip().rsplit("@", 1)[-1].casefold()
        if not domain or domain in PUBLIC_EMAIL_DOMAINS:
            return
        existing = {d.casefold() for d in self.email_domains}
        if domain in existing:
            return
        already_claimed = (
            type(self).objects.exclude(pk=self.pk).filter(email_domains__contains=[domain]).exists()
        )
        if already_claimed:
            return
        self.email_domains = [*self.email_domains, domain]
        self.save(update_fields=["email_domains"])

    @property
    def is_registered_health_provider(self):
        """Whether this tenant's branches are KMPDC-registered health facilities."""
        return self.org_type in HEALTH_PROVIDER_ORG_TYPES

    @property
    def has_email_configured(self):
        return bool(self.email_host)

    @property
    def has_email_credentials(self):
        return bool(self.email_host_password_encrypted)

    @property
    def has_sms_configured(self):
        return bool(self.sms_sender_id and self.sms_client_id)

    @property
    def has_sms_credentials(self):
        return bool(self.sms_access_key_encrypted and self.sms_api_key_encrypted)

    def __str__(self):
        return self.name


class PlatformBranding(models.Model):
    """
    Singleton (always pk=1): the CITRAMAC-the-product mark shown across every
    shell's sidebar and the generic (no-tenant-resolved) login screen — e.g.
    Super Admin login, or any platform staff account. Distinct from
    Organization.logo_url, which is a specific *tenant's* own branding shown
    only on that tenant's branded login screen. Same singleton pattern as
    apps.security.SecurityPolicy.
    """

    logo = models.FileField(upload_to="platform/branding/", blank=True)
    # A square icon used only in the platform console's sidebar (Super Admin),
    # where the full logo is too small to read. Organisations never see it.
    icon = models.FileField(upload_to="platform/branding/", blank=True)
    # Platform-wide default primary/secondary accent (docs/03-DESIGN-SYSTEM.md
    # §3.6) — the baseline every user sees (including Super Admin, who has
    # no Organization to theme). An org's own theme_overrides
    # (Organization.theme_overrides) is applied on top of this, not instead
    # of it, for anyone who belongs to one.
    theme_overrides = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "platform branding"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Platform branding"


class PlatformEmailSettings(models.Model):
    """
    Singleton (always pk=1): the platform-wide default SMTP used for
    Softlink Options' own platform staff email and as the fallback for any
    tenant that hasn't configured its own SMTP via Organization.email_* —
    see apps.notifications.email for the org -> platform -> settings.py
    resolution order. Same singleton pattern as PlatformBranding.
    """

    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(null=True, blank=True)
    host_user = models.CharField(max_length=255, blank=True)
    # Fernet-encrypted (apps/tenancy/crypto.py).
    host_password_encrypted = models.TextField(blank=True)
    use_tls = models.BooleanField(default=True)
    use_ssl = models.BooleanField(default=False)
    default_from_email = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "platform email settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def has_credentials(self):
        return bool(self.host_password_encrypted)

    def __str__(self):
        return "Platform email settings"


class PlatformSmsSettings(models.Model):
    """
    Singleton (always pk=1): the platform-wide default Onfon Media SMS
    gateway credentials, used as the fallback for any tenant that hasn't
    configured its own via Organization.sms_* — see apps.notifications.sms
    for the org -> platform -> settings.py resolution order. Same singleton
    pattern as PlatformEmailSettings.
    """

    provider = models.CharField(
        max_length=20, choices=Organization.SMS_PROVIDER_CHOICES, default="onfon"
    )
    sender_id = models.CharField(max_length=32, blank=True)
    client_id = models.CharField(max_length=255, blank=True)
    # Fernet-encrypted (apps/tenancy/crypto.py).
    access_key_encrypted = models.TextField(blank=True)
    api_key_encrypted = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "platform sms settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def has_credentials(self):
        return bool(self.access_key_encrypted and self.api_key_encrypted)

    def __str__(self):
        return "Platform SMS settings"


class PlatformAiSettings(models.Model):
    """
    Singleton (always pk=1): the platform's Anthropic API key and model for
    psychotherapy note assistance (apps.care_pathway.psy_ai). Platform-wide
    only — Super Admin allows AI per organisation and the Org Admin turns it
    on; organisations never hold their own key. Resolution: this key, else
    settings.ANTHROPIC_API_KEY. Same singleton pattern as PlatformSmsSettings.
    """

    # Fernet-encrypted (apps/tenancy/crypto.py); never returned by the API.
    api_key_encrypted = models.TextField(blank=True)
    # Blank uses settings.PSYCHOTHERAPY_AI_MODEL.
    model = models.CharField(max_length=100, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "platform AI settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def has_credentials(self):
        return bool(self.api_key_encrypted)

    def __str__(self):
        return "Platform AI settings"


class PlatformHieSettings(models.Model):
    """
    Singleton (always pk=1): CITRAMAC's service-account credentials for the
    DHA Health Information Exchange middleware (registries, SHA eligibility,
    claims, consent, Shared Health Record — apps/dha_interop/hie_api.py).

    One multitenant service account serves every branch: each call names the
    branch's facility with X-Facility-Id = Branch.sha_fr_code
    (hie_spec/guides/authentication__process__facility-identification.md). A
    branch that holds its own facility-scoped credentials overrides this.
    Resolution: these saved values, else settings.HIE_API_*.
    """

    ENVIRONMENT_CHOICES = [("sandbox", "UAT / sandbox"), ("production", "Production")]

    # The callback registration API accepts exactly these two environment
    # values ("prod is rejected" — claims__guides__status-callbacks.md).
    environment = models.CharField(max_length=12, choices=ENVIRONMENT_CHOICES, default="sandbox")
    base_url = models.URLField(max_length=255, blank=True)
    client_id = models.CharField(max_length=255, blank=True)
    # Fernet-encrypted (apps/tenancy/crypto.py); never returned by the API.
    client_secret_encrypted = models.TextField(blank=True)
    # Callback registration: tenant id or tenant code issued by DHA (the code
    # "is normally the same value as your client ID").
    tenant_id = models.CharField(max_length=255, blank=True)
    tenant_code = models.CharField(max_length=255, blank=True)
    # Public base URL of this deployment's API, e.g. https://demo.citramac.com/api/v1
    # — the HIE posts status callbacks under it.
    public_api_base_url = models.URLField(max_length=255, blank=True)
    # Unguessable path segment that authenticates inbound callbacks
    # (auth_type "none" behind an unguessable path is the documented setup).
    callback_token_encrypted = models.TextField(blank=True)
    # VERIFY: DHA publishes the remittance workflows but not their paths
    # (hie_spec/SOURCE.md gap 2). Relative to base_url; blank = not configured.
    remittance_path = models.CharField(max_length=255, blank=True)
    remittance_claims_path = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "platform HIE settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def has_credentials(self):
        return bool(self.client_id and self.client_secret_encrypted)

    def __str__(self):
        return "Platform HIE settings"


class Branch(TenantScopedModel):
    FACILITY_LEVEL_CHOICES = [
        ("L2", "Level 2"),
        ("L3", "Level 3"),
        ("L4", "Level 4"),
        ("L5", "Level 5"),
        ("L6", "Level 6"),
    ]
    MHP_STATUS_CHOICES = [
        ("OPEN", "Open"),
        ("WAITLIST", "Waitlist Only"),
        ("CLOSED", "Closed"),
    ]
    LICENSE_MISSING = "MISSING"
    LICENSE_VALID = "VALID"
    LICENSE_EXPIRING = "EXPIRING"
    LICENSE_EXPIRED = "EXPIRED"

    name = models.CharField(max_length=255)
    facility_level = models.CharField(max_length=2, choices=FACILITY_LEVEL_CHOICES)
    # Defaults to the parent org's ownership but is independently editable
    # from Branch Settings (citramac_ORG-admin.html) — Org Admin can write
    # their own Branch but never the parent Organization (that stays
    # Super-Admin-only, see OrganizationDetailView), so this lives here
    # rather than requiring cross-tier write access for one form field.
    ownership_type = models.CharField(
        max_length=16, choices=Organization.OWNERSHIP_CHOICES, default="PRIVATE"
    )
    address = models.TextField(blank=True)
    country = models.CharField(max_length=100, blank=True, default="Kenya")
    county = models.CharField(max_length=100, blank=True)
    sub_county = models.CharField(max_length=100, blank=True)
    gps_coordinates = models.CharField(max_length=64, blank=True)
    # Branch-level registration code (docs/04-MULTI-TENANCY.md §4.5) —
    # distinct from Organization.dha_facility_code, which is the org's own
    # top-level registration; a branch's MFL code identifies that specific
    # physical facility on the Master Facility List.
    mfl_code = models.CharField(max_length=64, blank=True)
    # MOH reporting (guide.md 2026-12-04): the administrative ward the facility
    # sits in (not a hospital ward), and its KHIS (DHIS2) organisation unit UID,
    # as the county health records officer gives it. Neither is looked up or
    # guessed; blank until the Org Admin enters them.
    admin_ward = models.CharField("Ward (administrative)", max_length=100, blank=True)
    khis_org_unit_uid = models.CharField("KHIS organisation unit UID", max_length=11, blank=True)
    # Registered-health-provider identifiers, one set per branch (each branch
    # is its own registered facility). Blank at the DB level so branches that
    # predate them still load; BranchSerializer requires the KMPDC number for
    # a health provider's branch and the FR code for an SHA-contracted one,
    # and missing_identifiers flags any gap. Every change is appended to
    # BranchIdentifierChange — never overwritten silently.
    kmpdc_registration_number = models.CharField(
        max_length=64, blank=True, help_text="KMPDC facility registration number."
    )
    # Renewed every year; licence_status / the daily reminder job
    # (apps.tenancy.facility_licence) key off facility_license_valid_until.
    facility_license_number = models.CharField(max_length=64, blank=True)
    facility_license_valid_until = models.DateField(null=True, blank=True)
    sha_fr_code = models.CharField(
        max_length=64, blank=True, help_text="SHA facility (FR) code — required for SHA claims."
    )
    phone = models.CharField(max_length=32, blank=True)
    email = models.EmailField(blank=True)
    outpatient_capacity_per_day = models.PositiveIntegerField(null=True, blank=True)
    mhp_registration_status = models.CharField(
        max_length=10, choices=MHP_STATUS_CHOICES, default="OPEN"
    )
    sha_claims_enabled = models.BooleanField(default=False)
    mpesa_paybill_enabled = models.BooleanField(default=False)
    sms_reminders_enabled = models.BooleanField(default=True)
    # Fernet-encrypted JSON blob (apps/tenancy/crypto.py) — SHA claims API
    # key/certificate, never round-tripped in plaintext via the API.
    sha_api_credentials_encrypted = models.TextField(blank=True)
    # DHA Facility Registry check (GET /facilities/search?identifier-type=fr-code,
    # apps.dha_interop.registries.verify_branch_facility): the registry's own
    # record, kept verbatim, and the outcome. Re-checked nightly. The registry's
    # SHA contract and operational status are shown as the registry words them —
    # DHA publishes no vocabulary for either, so neither is interpreted here.
    REGISTRY_VERIFIED = "VERIFIED"
    REGISTRY_NOT_FOUND = "NOT_FOUND"
    REGISTRY_STATUS_CHOICES = [
        (REGISTRY_VERIFIED, "Found in the Facility Registry"),
        (REGISTRY_NOT_FOUND, "Not found in the Facility Registry"),
    ]
    registry_status = models.CharField(max_length=12, choices=REGISTRY_STATUS_CHOICES, blank=True)
    registry_record = models.JSONField(default=dict, blank=True)
    registry_problem = models.CharField(max_length=255, blank=True)
    registry_checked_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(TenantScopedModel.Meta):
        verbose_name_plural = "branches"

    @property
    def has_sha_credentials(self):
        return bool(self.sha_api_credentials_encrypted)

    @property
    def missing_identifiers(self):
        """Required identifiers this branch doesn't have yet (legacy rows)."""
        missing = []
        if self.organization.is_registered_health_provider and not self.kmpdc_registration_number:
            missing.append("kmpdc_registration_number")
        if self.sha_claims_enabled and not self.sha_fr_code:
            missing.append("sha_fr_code")
        return missing

    @property
    def license_days_remaining(self):
        from django.utils import timezone

        if self.facility_license_valid_until is None:
            return None
        return (self.facility_license_valid_until - timezone.localdate()).days

    @property
    def license_status(self):
        """MISSING, VALID, EXPIRING (inside the first reminder lead time) or EXPIRED."""
        from django.conf import settings

        days = self.license_days_remaining
        if days is None:
            return self.LICENSE_MISSING
        if days < 0:
            return self.LICENSE_EXPIRED
        if days <= max(settings.FACILITY_LICENSE_REMINDER_DAYS, default=0):
            return self.LICENSE_EXPIRING
        return self.LICENSE_VALID

    def __str__(self):
        return f"{self.name} ({self.organization_id})"


class BranchIdentifierChange(TenantScopedModel):
    """
    Append-only history of a branch's registration identifiers — the
    previous and new value every time one changes (a licence renewal is a
    change to facility_license_number and/or facility_license_valid_until).
    Written by BranchSerializer; never updated or deleted (also enforced by
    a database trigger, migration 0017_branch_identifier_change_rls).
    """

    FIELD_CHOICES = [
        ("kmpdc_registration_number", "KMPDC registration number"),
        ("facility_license_number", "Facility licence number"),
        ("facility_license_valid_until", "Licence valid until"),
        ("sha_fr_code", "SHA FR code"),
    ]
    TRACKED_FIELDS = tuple(name for name, _ in FIELD_CHOICES)

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="identifier_changes")
    field = models.CharField(max_length=40, choices=FIELD_CHOICES)
    previous_value = models.CharField(max_length=64, blank=True)
    new_value = models.CharField(max_length=64, blank=True)
    # PROTECT, not SET_NULL: the append-only trigger refuses the UPDATE a
    # SET_NULL would issue, and who made a change is part of the record.
    changed_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Branch identifier history is append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Branch identifier history is append-only.")

    def __str__(self):
        return f"{self.branch_id}: {self.field} {self.previous_value!r} -> {self.new_value!r}"


class BranchRegulatoryRecord(TenantScopedModel):
    """
    One regulatory document a branch (a licensed facility) holds — a KMPDC
    facility registration certificate, an annual operating licence, a NACADA
    accreditation, a pharmacy premises licence — as many as the branch needs,
    each with as many files as it takes (BranchRegulatoryFile): a renewal, a
    multi-page scan, a receipt with its certificate.

    Recorded alongside, never instead of, the branch's registration numbers
    (Branch.kmpdc_registration_number, facility_license_*), whose history and
    reminders are unchanged.

    FHIR: none. This is organisation administration, not patient data, so it
    has no resource and no `EpisodeOfCare` hook.

    Removing a record hides it (`removed_at`); the row and its files are kept.
    """

    # VERIFY (guide.md §6): display labels only, for the person filling the
    # form in. No code system, identifier `system` URI or regulator registry
    # is derived from them; which regulators license which kind of facility
    # is for the owner to confirm. Anything else is "Other", named as written
    # on the document.
    REGULATOR_KMPDC = "KMPDC"
    REGULATOR_NACADA = "NACADA"
    REGULATOR_PPB = "PPB"
    REGULATOR_OTHER = "OTHER"
    REGULATOR_CHOICES = [
        (REGULATOR_KMPDC, "Kenya Medical Practitioners and Dentists Council (KMPDC)"),
        (REGULATOR_NACADA, "NACADA"),
        (REGULATOR_PPB, "Pharmacy and Poisons Board (PPB)"),
        (REGULATOR_OTHER, "Other (name it)"),
    ]

    STATUS_NO_EXPIRY = "NO_EXPIRY"
    STATUS_VALID = "VALID"
    STATUS_EXPIRING = "EXPIRING"
    STATUS_EXPIRED = "EXPIRED"

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="regulatory_records")
    regulator = models.CharField(max_length=8, choices=REGULATOR_CHOICES)
    # Only for OTHER: the regulator's name as written on the document.
    regulator_name = models.CharField(max_length=150, blank=True)
    # As written on the document (e.g. "Annual operating licence 2027").
    document_type = models.CharField(max_length=150)
    number = models.CharField(max_length=64, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at"]

    @property
    def regulator_display(self):
        if self.regulator == self.REGULATOR_OTHER:
            return self.regulator_name
        return self.get_regulator_display()

    @property
    def days_remaining(self):
        from django.utils import timezone

        if self.valid_until is None:
            return None
        return (self.valid_until - timezone.localdate()).days

    @property
    def status(self):
        """NO_EXPIRY, VALID, EXPIRING (inside the facility-licence reminder window) or EXPIRED."""
        from django.conf import settings

        days = self.days_remaining
        if days is None:
            return self.STATUS_NO_EXPIRY
        if days < 0:
            return self.STATUS_EXPIRED
        if days <= max(settings.FACILITY_LICENSE_REMINDER_DAYS, default=0):
            return self.STATUS_EXPIRING
        return self.STATUS_VALID

    def __str__(self):
        return f"{self.branch_id}: {self.regulator} {self.document_type}"


class BranchRegulatoryFile(TenantScopedModel):
    """
    One file of a BranchRegulatoryRecord (PDF, PNG or JPEG, checked by
    apps.accounts.practitioner_profile.check_upload). Served only through the
    authenticated, audited download endpoint, never a public media URL.
    Removing a file hides it (`removed_at`); the row and the stored file are
    kept. `created_at` is when it was uploaded.
    """

    record = models.ForeignKey(
        BranchRegulatoryRecord, on_delete=models.PROTECT, related_name="files"
    )
    file = models.FileField(upload_to="branches/regulatory/%Y/%m/", max_length=255)
    original_name = models.CharField(max_length=255)
    size = models.PositiveIntegerField()
    uploaded_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta(TenantScopedModel.Meta):
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.record_id}: {self.original_name}"


class Department(TenantScopedModel):
    """
    An organisational unit within a tenant — docs/04-MULTI-TENANCY.md §4.1's
    hierarchy stops at Branch, but real facilities subdivide further (a
    branch's Nursing department, Pharmacy, Records, etc.). Deliberately not
    required to belong to a Branch at creation time: a department can be
    created first and assigned/reassigned afterward (Org Admin's Branches &
    Departments screen), so `branch` is nullable rather than `PROTECT`.
    """

    branch = models.ForeignKey(
        Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name="departments"
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.organization_id})"


class Subscription(TenantScopedModel):
    """
    A tenant's SaaS billing subscription to CITRAMAC itself — distinct from
    `Organization.status` (account-provisioning status) and unrelated to
    patient/encounter billing (apps/billing). One active row per
    organization at a time.
    """

    BILLING_CYCLE_CHOICES = [("MONTHLY", "Monthly"), ("ANNUAL", "Annual")]
    STATUS_ACTIVE = "ACTIVE"
    STATUS_PAST_DUE = "PAST_DUE"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_CANCELED = "CANCELED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_PAST_DUE, "Past Due"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_CANCELED, "Canceled"),
    ]

    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="+")
    billing_cycle = models.CharField(max_length=8, choices=BILLING_CYCLE_CHOICES, default="ANNUAL")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    seats_used = models.PositiveIntegerField(default=0)
    started_on = models.DateField(null=True, blank=True)
    current_period_end = models.DateField()
    # The day the subscription first became PAST_DUE — whether the daily
    # lifecycle job moved it there at the end of its period, or a Super
    # Admin set it by hand (e.g. unpaid invoice). The grace period runs
    # from here. Maintained by save(); cleared once it's ACTIVE again.
    past_due_since = models.DateField(null=True, blank=True)
    # This tenant's own grace period, set by Super Admin; blank uses the
    # platform default (SubscriptionPolicy.grace_period_days).
    grace_period_days = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["organization"], name="unique_subscription_per_org")
        ]

    def save(self, *args, **kwargs):
        from django.utils import timezone

        if (
            self.status in (self.STATUS_PAST_DUE, self.STATUS_EXPIRED)
            and self.past_due_since is None
        ):
            self.past_due_since = timezone.localdate()
        elif self.status in (self.STATUS_ACTIVE, self.STATUS_CANCELED):
            self.past_due_since = None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "status" in update_fields:
            kwargs["update_fields"] = {*update_fields, "past_due_since"}
        super().save(*args, **kwargs)

    @property
    def grace_ends_on(self):
        from datetime import timedelta

        if self.past_due_since is None:
            return None
        return self.past_due_since + timedelta(days=self.effective_grace_period_days)

    @property
    def effective_grace_period_days(self):
        if self.grace_period_days is not None:
            return self.grace_period_days
        return SubscriptionPolicy.get_solo().grace_period_days

    @property
    def days_until_period_end(self):
        from django.utils import timezone

        return (self.current_period_end - timezone.localdate()).days

    @property
    def is_read_only(self):
        """EXPIRED tenants keep read and export access, but can't write."""
        return self.status == self.STATUS_EXPIRED

    @property
    def renewing_soon(self):
        return (
            self.status == self.STATUS_ACTIVE
            and self.days_until_period_end <= SubscriptionPolicy.get_solo().reminder_window_days
        )

    def __str__(self):
        return f"{self.organization.name} — {self.plan.name}"


def _default_reminder_days():
    return [30, 14, 7, 3, 1]


class SubscriptionPolicy(models.Model):
    """
    Singleton (always pk=1), Super Admin only: when tenants are reminded
    about their subscription ending, and how long they keep full access
    after it has. Drives apps.tenancy.subscription_lifecycle.

    Reminders go out when the period end is within each of
    `reminder_days_before` days, on the end date itself, and daily during
    the grace period. After the grace period the subscription is EXPIRED:
    the tenant can still read and export everything, but can't write
    (apps.accounts.authentication) — never a lockout from existing clinical
    records.
    """

    reminder_days_before = models.JSONField(default=_default_reminder_days, blank=True)
    grace_period_days = models.PositiveSmallIntegerField(default=14)
    # Shown in every reminder so a tenant knows who to call to renew.
    renewal_contact = models.CharField(
        max_length=255,
        blank=True,
        help_text="e.g. 'billing@example.com or +254 700 000 000'. Shown in every reminder.",
    )
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name_plural = "subscription policy"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def reminder_window_days(self):
        return max(self.reminder_days_before or [0])

    def __str__(self):
        return "Subscription policy"


class SubscriptionStatement(TenantScopedModel):
    """
    What an organisation owes CITRAMAC for one billing period, frozen when the
    period starts (owner decision 2026-11-26): the plan's base fee plus active
    branches, private rooms and shared rooms, each × the plan's monthly rate ×
    the months in the cycle. Counts, rates, amounts and the counting time are
    stored as they were; the row is never edited (database trigger, migration
    0027). A correction is a new statement that `supersedes` this one, made by
    Super Admin with a reason. Built by apps.tenancy.subscription_billing.
    SaaS billing, not clinical data: no FHIR resource.
    """

    METHOD_SCHEDULED = "SCHEDULED"
    METHOD_MANUAL = "MANUAL"
    METHOD_CORRECTION = "CORRECTION"
    METHOD_CHOICES = [
        (METHOD_SCHEDULED, "Issued at the start of the period"),
        (METHOD_MANUAL, "Issued by Super Admin"),
        (METHOD_CORRECTION, "Correction by Super Admin"),
    ]

    reference = models.CharField(max_length=64, unique=True)
    subscription = models.ForeignKey(
        Subscription, on_delete=models.PROTECT, related_name="statements"
    )
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="+")
    plan_name = models.CharField(max_length=100)
    billing_cycle = models.CharField(max_length=8, choices=Subscription.BILLING_CYCLE_CHOICES)
    months = models.PositiveSmallIntegerField()
    period_start = models.DateField()
    period_end = models.DateField()
    currency = models.CharField(max_length=3)
    # [{key, label, count, rate, months, amount, charged, note}] - rate and
    # amount as strings (or null when the plan sets no rate for that unit).
    lines = models.JSONField()
    # The counts behind the lines, including what was counted but not charged
    # (unclassified rooms, ward bays, beds outside a room), with names.
    usage = models.JSONField()
    total = models.DecimalField(max_digits=14, decimal_places=2)
    counted_at = models.DateTimeField()
    method = models.CharField(max_length=10, choices=METHOD_CHOICES)
    issued_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    supersedes = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="superseded_by",
    )
    reason = models.TextField(blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-period_start", "-created_at"]
        constraints = [
            # One original statement per organisation and period; corrections
            # chain from it through `supersedes` (one-to-one, so linear).
            models.UniqueConstraint(
                fields=["organization", "period_start"],
                condition=models.Q(supersedes__isnull=True),
                name="unique_original_statement_per_org_period",
            ),
            models.CheckConstraint(
                condition=models.Q(supersedes__isnull=True) | ~models.Q(reason=""),
                name="statement_correction_needs_reason",
            ),
        ]

    def __str__(self):
        return self.reference


class PlatformFeedback(TenantScopedModel):
    """
    A staff member's feedback on using CITRAMAC (owner request 2026-12-02):
    what works well, what needs improvement, and recommendations or issues to
    follow up. Who gave it is the signed-in account, never typed, so feedback
    can't be put in someone else's name; role and years of practice are as the
    person states them. Organisation and branch are where it was given.

    Never edited or deleted (database trigger, migration 0028). Super Admin
    sees every organisation's in one table; staff see their own. Product
    feedback, not patient data: no FHIR resource, no EpisodeOfCare hook.
    """

    branch = models.ForeignKey(
        "tenancy.Branch", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    submitted_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="platform_feedback"
    )
    name = models.CharField(max_length=301)
    role_designation = models.CharField(max_length=200)
    years_of_practice = models.PositiveSmallIntegerField()
    # 1-5 stars, the person's overall rating of the system. Required on every
    # new submission; null only on feedback given before ratings were asked.
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    works_well = models.TextField(blank=True)
    needs_improvement = models.TextField(blank=True)
    follow_up = models.TextField(blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return f"Feedback from {self.name}"
