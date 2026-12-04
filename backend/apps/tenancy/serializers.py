import re

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from .context import platform_admin_context
from .crypto import encrypt_value
from .models import (
    Branch,
    BranchIdentifierChange,
    BranchRegulatoryFile,
    BranchRegulatoryRecord,
    Department,
    Organization,
    PlatformAiSettings,
    PlatformBranding,
    PlatformEmailSettings,
    PlatformHieSettings,
    PlatformSmsSettings,
    Subscription,
    SubscriptionPlan,
    SubscriptionPolicy,
)
from .theme import validate_theme_overrides_shape

KHIS_UID = re.compile(r"[A-Za-z][A-Za-z0-9]{10}")

# Per org_type, which label + validation pattern the single "identity code"
# field (Organization.dha_facility_code) should use — mirrors the mockup's
# per-org-type Add Organization drawer (citramac_SUPER-ADMIN.html
# `orgTypeConfig`). Kept server-side too so validation isn't only a UI nicety.
IDENTITY_CODE_PATTERNS = {
    "HOSPITAL": (r"^MFL-\d{4,6}$", "DHA MFL Code", "Expected format: MFL-#####"),
    "SCHOOL": (
        r"^MOE-\d{2}-\d{2}-\d{2,4}$",
        "MoE Registration No.",
        "Expected format: MOE-##-##-###",
    ),
    "UNIVERSITY": (
        r"^CUE/[A-Z]{2,3}/\d{4}/\d{1,3}$",
        "CUE Charter No.",
        "Expected format: CUE/CH/YYYY/##",
    ),
    "CORPORATE": (r"^PVT-[A-Z0-9]{6,10}$", "BRS Registration No.", "Expected format: PVT-########"),
    "INDIVIDUAL": (
        r"^[A-Z]{2,5}-[A-Z0-9]{3,8}$",
        "Practitioner License No.",
        "Expected format: COUNCIL-ID, e.g. KMPDC-A12345",
    ),
}


class OrgAdminInviteSerializer(serializers.Serializer):
    email = serializers.EmailField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")


class CreateOrganizationSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField(max_length=50)
    org_type = serializers.ChoiceField(choices=Organization.ORG_TYPE_CHOICES, default="HOSPITAL")
    facility_type = serializers.ChoiceField(
        choices=Organization.FACILITY_TYPE_CHOICES, required=False, allow_blank=True
    )
    ownership_type = serializers.ChoiceField(
        choices=Organization.OWNERSHIP_CHOICES, default="PRIVATE"
    )
    dha_facility_code = serializers.CharField(max_length=64, required=False, allow_blank=True)
    country = serializers.CharField(max_length=100, required=False, allow_blank=True)
    county = serializers.CharField(max_length=100, required=False, allow_blank=True)
    sub_county = serializers.CharField(max_length=100, required=False, allow_blank=True)
    subscription_plan_code = serializers.CharField(required=False, allow_blank=True)
    billing_cycle = serializers.ChoiceField(
        choices=Subscription.BILLING_CYCLE_CHOICES, default="ANNUAL"
    )
    # Branding (docs/14-TENANT-BRANDED-LOGIN-UX.md §14.3) — originally only
    # settable via Django admin or onboard_tenant's CLI flags; the Add
    # Organization drawer (citramac_SUPER-ADMIN-v4.html) lets Super Admin set
    # these at creation time too, same fields, same optionality.
    logo_url = serializers.URLField(required=False, allow_blank=True)
    tagline = serializers.CharField(max_length=255, required=False, allow_blank=True)
    primary_color = serializers.CharField(max_length=7, required=False, allow_blank=True)
    support_email = serializers.EmailField(required=False, allow_blank=True)
    support_phone = serializers.CharField(max_length=32, required=False, allow_blank=True)
    website = serializers.URLField(required=False, allow_blank=True)
    # App-wide light/dark theme (docs/03-DESIGN-SYSTEM.md §3.6, shape in
    # apps/tenancy/theme.py) — stored as Organization.theme_overrides.
    # Distinct from primary_color above, which only recolors the pre-login
    # tenant login panel. Status colors are platform-wide only.
    theme_overrides = serializers.JSONField(required=False)
    # Psychotherapy note assistance: Super Admin may allow it at creation; it
    # stays off until the new organisation's Org Admin turns it on.
    psy_ai_allowed = serializers.BooleanField(required=False, default=False)
    psy_dictation_allowed = serializers.BooleanField(required=False, default=False)
    org_admin = OrgAdminInviteSerializer()

    def validate_slug(self, value):
        if Organization.objects.filter(slug=value).exists():
            raise serializers.ValidationError("An organization with this slug already exists.")
        return value

    def validate_theme_overrides(self, value):
        return validate_theme_overrides_shape(value)

    def validate(self, attrs):
        org_type = attrs.get("org_type", "HOSPITAL")
        if org_type == "HOSPITAL" and not attrs.get("facility_type"):
            raise serializers.ValidationError(
                {"facility_type": "Required for Hospital / Healthcare Provider organizations."}
            )
        code = attrs.get("dha_facility_code", "")
        pattern = IDENTITY_CODE_PATTERNS.get(org_type)
        if code and pattern and not re.match(pattern[0], code, re.I):
            raise serializers.ValidationError({"dha_facility_code": pattern[2]})
        return attrs


class OrganizationSerializer(serializers.ModelSerializer):
    identity_code_label = serializers.SerializerMethodField()
    branch_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "slug",
            "org_type",
            "facility_type",
            "ownership_type",
            "dha_facility_code",
            "identity_code_label",
            "sha_provider_code",
            "country",
            "county",
            "sub_county",
            "status",
            "is_active",
            "mfl_verified_at",
            "enabled_modules",
            "branch_count",
            "created_at",
            "logo_url",
            "icon_url",
            "tagline",
            "primary_color",
            "support_email",
            "support_phone",
            "website",
            "theme_overrides",
            "psy_ai_allowed",
            "psy_dictation_allowed",
            "psy_ai_enabled",
            "psy_dictation_enabled",
            "psy_assist_changed_by",
            "psy_assist_changed_at",
        ]
        # Super Admin *allows*; only the organisation's own Org Admin turns on.
        read_only_fields = [
            "is_active",
            "mfl_verified_at",
            "created_at",
            "psy_ai_enabled",
            "psy_dictation_enabled",
            "psy_assist_changed_by",
            "psy_assist_changed_at",
        ]

    def update(self, instance, validated_data):
        # Withdrawing permission also switches the capability off, so turning it
        # back on needs the Org Admin's fresh confirmation.
        changed = False
        for allowed, enabled in (
            ("psy_ai_allowed", "psy_ai_enabled"),
            ("psy_dictation_allowed", "psy_dictation_enabled"),
        ):
            if allowed in validated_data and validated_data[allowed] != getattr(instance, allowed):
                changed = True
                if not validated_data[allowed]:
                    setattr(instance, enabled, False)
        if changed:
            request = self.context.get("request")
            user = getattr(request, "user", None)
            instance.psy_assist_changed_by = (
                f"{user.get_full_name() or user.email} (Super Admin)" if user else "Super Admin"
            )
            instance.psy_assist_changed_at = timezone.now()
        return super().update(instance, validated_data)

    def get_identity_code_label(self, obj):
        return IDENTITY_CODE_PATTERNS.get(obj.org_type, (None, "DHA MFL Code", None))[1]

    def get_branch_count(self, obj):
        count = getattr(obj, "branch_count", None)
        return count if count is not None else obj.branch_set.count()

    def validate_theme_overrides(self, value):
        return validate_theme_overrides_shape(value)


class OrganizationStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Organization.STATUS_CHOICES)


class BranchIdentifierChangeSerializer(serializers.ModelSerializer):
    field_label = serializers.CharField(source="get_field_display", read_only=True)
    changed_by_email = serializers.CharField(source="changed_by.email", read_only=True, default="")

    class Meta:
        model = BranchIdentifierChange
        fields = [
            "id",
            "field",
            "field_label",
            "previous_value",
            "new_value",
            "changed_by_email",
            "created_at",
        ]
        read_only_fields = fields


class BranchRegulatoryFileSerializer(serializers.ModelSerializer):
    uploaded_at = serializers.DateTimeField(source="created_at", read_only=True)
    uploaded_by_email = serializers.CharField(
        source="uploaded_by.email", read_only=True, default=""
    )

    class Meta:
        model = BranchRegulatoryFile
        fields = ["id", "original_name", "size", "uploaded_at", "uploaded_by_email"]
        read_only_fields = fields


class BranchRegulatoryRecordSerializer(serializers.ModelSerializer):
    """A branch's regulatory document and its files (never their contents or
    storage paths — files are fetched through the audited download endpoint)."""

    regulator_label = serializers.CharField(source="get_regulator_display", read_only=True)
    regulator_display = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    days_remaining = serializers.IntegerField(read_only=True, allow_null=True)
    created_by_email = serializers.CharField(source="created_by.email", read_only=True, default="")
    files = serializers.SerializerMethodField()

    class Meta:
        model = BranchRegulatoryRecord
        fields = [
            "id",
            "branch",
            "regulator",
            "regulator_label",
            "regulator_name",
            "regulator_display",
            "document_type",
            "number",
            "issued_on",
            "valid_until",
            "status",
            "days_remaining",
            "created_at",
            "created_by_email",
            "files",
        ]
        read_only_fields = ["id", "branch", "created_at"]

    def get_files(self, record):
        visible = [f for f in record.files.all() if f.removed_at is None]
        return BranchRegulatoryFileSerializer(visible, many=True).data

    def validate_document_type(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the document type as written on it.")
        return value

    def validate(self, attrs):
        errors = {}
        regulator = attrs.get("regulator")
        name = (attrs.get("regulator_name") or "").strip()
        if regulator == BranchRegulatoryRecord.REGULATOR_OTHER:
            if not name:
                errors["regulator_name"] = "Name the regulator, as written on the document."
            attrs["regulator_name"] = name
        else:
            attrs["regulator_name"] = ""
        attrs["number"] = (attrs.get("number") or "").strip()
        issued_on = attrs.get("issued_on")
        valid_until = attrs.get("valid_until")
        if issued_on and issued_on > timezone.localdate():
            errors["issued_on"] = "The issue date can't be in the future."
        if issued_on and valid_until and valid_until <= issued_on:
            errors["valid_until"] = "Valid until must be after the issue date."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class BranchSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    is_registered_health_provider = serializers.BooleanField(
        source="organization.is_registered_health_provider", read_only=True
    )
    missing_identifiers = serializers.ListField(read_only=True)
    license_status = serializers.CharField(read_only=True)
    license_days_remaining = serializers.IntegerField(read_only=True, allow_null=True)
    identifier_history = BranchIdentifierChangeSerializer(
        source="identifier_changes", many=True, read_only=True
    )
    ward_count = serializers.SerializerMethodField()
    bed_count = serializers.SerializerMethodField()
    has_sha_credentials = serializers.BooleanField(read_only=True)
    # A facility-scoped DHA HIE client (optional — the platform's service
    # account serves every branch otherwise). Write-only; stored encrypted as
    # one JSON value (apps.dha_interop.hie_api.branch_credentials reads it).
    sha_client_id = serializers.CharField(write_only=True, required=False, allow_blank=True)
    sha_client_secret = serializers.CharField(write_only=True, required=False, allow_blank=True)
    remove_sha_credentials = serializers.BooleanField(
        write_only=True, required=False, default=False
    )
    facility_registry = serializers.SerializerMethodField()

    class Meta:
        model = Branch
        fields = [
            "id",
            "organization",
            "organization_name",
            "name",
            "facility_level",
            "ownership_type",
            "address",
            "country",
            "county",
            "sub_county",
            "admin_ward",
            "gps_coordinates",
            "mfl_code",
            "khis_org_unit_uid",
            "kmpdc_registration_number",
            "facility_license_number",
            "facility_license_valid_until",
            "sha_fr_code",
            "is_registered_health_provider",
            "missing_identifiers",
            "license_status",
            "license_days_remaining",
            "identifier_history",
            "phone",
            "email",
            "outpatient_capacity_per_day",
            "mhp_registration_status",
            "sha_claims_enabled",
            "mpesa_paybill_enabled",
            "sms_reminders_enabled",
            "has_sha_credentials",
            "sha_client_id",
            "sha_client_secret",
            "remove_sha_credentials",
            "facility_registry",
            "is_active",
            "ward_count",
            "bed_count",
        ]
        read_only_fields = ["organization"]

    def validate_khis_org_unit_uid(self, value):
        # DHIS2 identifiers are 11 characters: a letter, then letters or digits.
        value = (value or "").strip()
        if value and not KHIS_UID.fullmatch(value):
            raise serializers.ValidationError(
                "A KHIS organisation unit UID is 11 characters: a letter, then letters or "
                "digits (as KHIS shows it)."
            )
        return value

    def get_ward_count(self, obj):
        return getattr(obj, "ward_count", None) or obj.ward_set.count()

    def get_bed_count(self, obj):
        if hasattr(obj, "bed_count"):
            return obj.bed_count
        from apps.ipd_ward.models import Bed

        return Bed.all_objects.filter(ward__branch=obj).count()

    def _target_organization(self):
        """The organization this branch belongs (or will belong) to — the
        same resolution BranchViewSet.perform_create applies on create."""
        if self.instance is not None:
            return self.instance.organization
        request = self.context.get("request")
        if request is None:
            return None
        if request.user.is_superuser:
            with platform_admin_context():
                try:
                    return Organization.objects.filter(pk=request.data.get("organization")).first()
                except DjangoValidationError:
                    return None  # malformed id — perform_create reports it
        return request.user.organization

    def validate(self, attrs):
        for field in BranchIdentifierChange.TRACKED_FIELDS:
            if isinstance(attrs.get(field), str):
                attrs[field] = attrs[field].strip()

        def current(field):
            if field in attrs:
                return attrs[field]
            return getattr(self.instance, field, None)

        def enforced(field, *also_triggered_by):
            # A legacy branch missing an identifier isn't blocked from an
            # unrelated partial edit (e.g. deactivating it) — it's flagged
            # via missing_identifiers instead. Creating a branch, a full
            # update, or touching the identifier itself always enforces it.
            if self.instance is None or not self.partial:
                return True
            return any(f in attrs for f in (field, *also_triggered_by))

        errors = {}
        if bool((attrs.get("sha_client_id") or "").strip()) != bool(
            (attrs.get("sha_client_secret") or "").strip()
        ):
            # bandit B105 false positive: validation message.
            errors["sha_client_secret"] = (  # nosec B105
                "Enter both the facility client ID and its secret."
            )
        organization = self._target_organization()
        if (
            organization is not None
            and organization.is_registered_health_provider
            and not current("kmpdc_registration_number")
            and enforced("kmpdc_registration_number")
        ):
            errors["kmpdc_registration_number"] = (
                "The KMPDC registration number is required for every branch of a registered "
                "health provider."
            )
        if (
            current("sha_claims_enabled")
            and not current("sha_fr_code")
            and enforced("sha_fr_code", "sha_claims_enabled")
        ):
            errors["sha_fr_code"] = (
                "The SHA FR code is required for a branch that submits SHA claims — enter it, or "
                "turn off SHA claims for this branch."
            )
        license_number = current("facility_license_number")
        valid_until = current("facility_license_valid_until")
        touched = {"facility_license_number", "facility_license_valid_until"} & set(attrs)
        if touched and license_number and not valid_until:
            errors["facility_license_valid_until"] = (
                "Enter the date this licence is valid until — renewal reminders depend on it."
            )
        if touched and valid_until and not license_number:
            errors["facility_license_number"] = "Enter the licence number this expiry date is for."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def _record_identifier_changes(self, branch, previous):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        for field in BranchIdentifierChange.TRACKED_FIELDS:
            before, after = previous[field], getattr(branch, field)
            if before == after:
                continue
            BranchIdentifierChange.objects.create(
                organization=branch.organization,
                branch=branch,
                field=field,
                previous_value="" if before is None else str(before),
                new_value="" if after is None else str(after),
                changed_by=user if getattr(user, "is_authenticated", False) else None,
            )

    def get_facility_registry(self, obj):
        from apps.dha_interop.registries import facility_summary

        return facility_summary(obj)

    def _pop_credentials(self, validated_data):
        import json

        client_id = (validated_data.pop("sha_client_id", None) or "").strip()
        secret = (validated_data.pop("sha_client_secret", None) or "").strip()
        if validated_data.pop("remove_sha_credentials", False):
            validated_data["sha_api_credentials_encrypted"] = ""
        elif client_id and secret:
            validated_data["sha_api_credentials_encrypted"] = encrypt_value(
                json.dumps({"client_id": client_id, "client_secret": secret})
            )

    def create(self, validated_data):
        self._pop_credentials(validated_data)
        blank = Branch()
        previous = {f: getattr(blank, f) for f in BranchIdentifierChange.TRACKED_FIELDS}
        with transaction.atomic():
            branch = super().create(validated_data)
            self._record_identifier_changes(branch, previous)
        return branch

    def update(self, instance, validated_data):
        self._pop_credentials(validated_data)
        previous = {f: getattr(instance, f) for f in BranchIdentifierChange.TRACKED_FIELDS}
        with transaction.atomic():
            branch = super().update(instance, validated_data)
            self._record_identifier_changes(branch, previous)
        return branch


class DepartmentSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default="")

    class Meta:
        model = Department
        fields = [
            "id",
            "organization",
            "organization_name",
            "branch",
            "branch_name",
            "name",
            "description",
            "is_active",
        ]
        read_only_fields = ["organization"]


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    """Rates are monthly, in KES, set by Super Admin only (owner decision
    2026-11-26). Blank (null) = that unit is not charged on this plan; no
    rate is ever filled in for them. Every change is audited by the generic
    write-audit signals."""

    rate_per_branch = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    rate_per_private_room = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    rate_per_shared_room = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, allow_null=True, required=False
    )

    class Meta:
        model = SubscriptionPlan
        fields = [
            "id",
            "code",
            "name",
            "max_branches",
            "max_staff_seats",
            "included_modules",
            "price_monthly",
            "rate_per_branch",
            "rate_per_private_room",
            "rate_per_shared_room",
            "is_active",
        ]

    def validate_price_monthly(self, value):
        if value < 0:
            raise serializers.ValidationError("The base fee can't be negative.")
        return value


class SubscriptionSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    renewing_soon = serializers.BooleanField(read_only=True)
    grace_ends_on = serializers.DateField(read_only=True)
    days_until_period_end = serializers.IntegerField(read_only=True)
    is_read_only = serializers.BooleanField(read_only=True)
    effective_grace_period_days = serializers.IntegerField(read_only=True)

    class Meta:
        model = Subscription
        fields = [
            "id",
            "organization",
            "organization_name",
            "plan",
            "plan_name",
            "billing_cycle",
            "status",
            "seats_used",
            "started_on",
            "current_period_end",
            "past_due_since",
            "grace_ends_on",
            "days_until_period_end",
            "renewing_soon",
            "is_read_only",
            "grace_period_days",
            "effective_grace_period_days",
        ]
        read_only_fields = ["past_due_since"]

    def validate_grace_period_days(self, value):
        # Same ceiling as the platform default (SubscriptionPolicySerializer).
        if value is not None and value > 90:
            raise serializers.ValidationError("At most 90 days.")
        return value

    def update(self, instance, validated_data):
        """
        Renewal: moving the period end into the future on a PAST_DUE or
        EXPIRED subscription returns it to ACTIVE (unless the same request
        sets a status explicitly), and tells the tenant it's renewed.
        """
        from django.utils import timezone

        was_lapsed = instance.status in (Subscription.STATUS_PAST_DUE, Subscription.STATUS_EXPIRED)
        new_end = validated_data.get("current_period_end")
        renewed = (
            was_lapsed
            and "status" not in validated_data
            and new_end is not None
            and new_end >= timezone.localdate()
        )
        if renewed:
            validated_data["status"] = Subscription.STATUS_ACTIVE
        period_end = validated_data.get("current_period_end", instance.current_period_end)
        if (
            validated_data.get("status") == Subscription.STATUS_ACTIVE
            and period_end < timezone.localdate()
        ):
            # Would be moved straight back to PAST_DUE by the next daily run,
            # after telling the tenant it had been renewed.
            raise serializers.ValidationError(
                {
                    "status": (
                        "An Active subscription needs a period end date today or later. "
                        "Set a new renewal date to renew it."
                    )
                }
            )
        subscription = super().update(instance, validated_data)
        if was_lapsed and subscription.status == Subscription.STATUS_ACTIVE:
            from .subscription_lifecycle import notify_renewed

            notify_renewed(subscription)
        return subscription


class SubscriptionPolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPolicy
        fields = ["reminder_days_before", "grace_period_days", "renewal_contact", "updated_at"]
        read_only_fields = ["updated_at"]

    def validate_reminder_days_before(self, value):
        if (
            not isinstance(value, list)
            or not value
            or not all(isinstance(v, int) and 0 < v <= 365 for v in value)
        ):
            raise serializers.ValidationError(
                "At least one reminder, each a whole number of days between 1 and 365."
            )
        return sorted(set(value), reverse=True)

    def validate_grace_period_days(self, value):
        if value > 90:
            raise serializers.ValidationError("At most 90 days.")
        return value


class MySubscriptionSerializer(serializers.ModelSerializer):
    """What every member of a tenant sees about their own subscription (banner, Org Admin page)."""

    plan_name = serializers.CharField(source="plan.name", read_only=True)
    grace_ends_on = serializers.DateField(read_only=True)
    days_until_period_end = serializers.IntegerField(read_only=True)
    is_read_only = serializers.BooleanField(read_only=True)
    renewing_soon = serializers.BooleanField(read_only=True)
    renewal_contact = serializers.SerializerMethodField()
    grace_period_days = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = [
            "status",
            "plan_name",
            "billing_cycle",
            "started_on",
            "current_period_end",
            "past_due_since",
            "grace_ends_on",
            "days_until_period_end",
            "renewing_soon",
            "is_read_only",
            "renewal_contact",
            "grace_period_days",
        ]
        read_only_fields = fields

    def get_renewal_contact(self, obj):
        return SubscriptionPolicy.get_solo().renewal_contact

    def get_grace_period_days(self, obj):
        return obj.effective_grace_period_days


class PlatformBrandingSerializer(serializers.ModelSerializer):
    """
    citramac_SUPER-ADMIN-v4.html sidebar brand mark, uploaded once by Super
    Admin and shown across every shell + the generic login screen. `logo` is
    returned as an absolute URL (frontend and backend are different origins
    in dev) rather than the storage-relative path DRF's FileField gives by
    default.
    """

    logo = serializers.SerializerMethodField()
    # Square icon for the platform console's sidebar only (Super Admin).
    icon = serializers.SerializerMethodField()

    class Meta:
        model = PlatformBranding
        fields = ["logo", "icon", "theme_overrides", "updated_at"]

    def validate_theme_overrides(self, value):
        return validate_theme_overrides_shape(value, allow_status=True)

    def _url(self, file):
        if not file:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(file.url) if request else file.url

    def get_logo(self, obj):
        return self._url(obj.logo)

    def get_icon(self, obj):
        return self._url(obj.icon)


class PlatformEmailSettingsSerializer(serializers.ModelSerializer):
    """
    Super Admin's platform-wide SMTP fallback (Settings screen) — the
    Organization-level equivalent is OrganizationEmailSettingsSerializer.
    `host_password` is write-only and only ever encrypted-at-rest
    (apps/tenancy/crypto.py), same pattern as BranchSerializer's
    sha_client_secret.
    """

    has_credentials = serializers.BooleanField(read_only=True)
    host_password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new SMTP password (encrypted at rest).",
    )

    class Meta:
        model = PlatformEmailSettings
        fields = [
            "host",
            "port",
            "host_user",
            "host_password",
            "has_credentials",
            "use_tls",
            "use_ssl",
            "default_from_email",
            "updated_at",
        ]

    def validate(self, attrs):
        use_tls = attrs.get("use_tls", getattr(self.instance, "use_tls", False))
        use_ssl = attrs.get("use_ssl", getattr(self.instance, "use_ssl", False))
        if use_tls and use_ssl:
            raise serializers.ValidationError(
                "use_tls and use_ssl are mutually exclusive — set only one."
            )
        return attrs

    def update(self, instance, validated_data):
        password = validated_data.pop("host_password", None)
        if password:
            validated_data["host_password_encrypted"] = encrypt_value(password)
        return super().update(instance, validated_data)


class OrganizationEmailSettingsSerializer(serializers.ModelSerializer):
    """
    Self-service SMTP configuration for a single tenant (Org Admin's own
    "Email Configuration" settings screen, or Super Admin editing it on a
    tenant's behalf) — a narrow field subset of Organization, mirroring
    BranchSerializer's write-only-encrypted-credential pattern.
    """

    has_email_credentials = serializers.BooleanField(read_only=True)
    email_host_password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new SMTP password (encrypted at rest).",
    )

    class Meta:
        model = Organization
        fields = [
            "email_host",
            "email_port",
            "email_host_user",
            "email_host_password",
            "has_email_credentials",
            "email_use_tls",
            "email_use_ssl",
            "email_from_address",
        ]

    def validate(self, attrs):
        use_tls = attrs.get("email_use_tls", getattr(self.instance, "email_use_tls", False))
        use_ssl = attrs.get("email_use_ssl", getattr(self.instance, "email_use_ssl", False))
        if use_tls and use_ssl:
            raise serializers.ValidationError(
                "email_use_tls and email_use_ssl are mutually exclusive — set only one."
            )
        return attrs

    def update(self, instance, validated_data):
        password = validated_data.pop("email_host_password", None)
        if password:
            validated_data["email_host_password_encrypted"] = encrypt_value(password)
        return super().update(instance, validated_data)


class OrganizationThemeSerializer(serializers.ModelSerializer):
    """
    Self-service org-wide branding (Org Admin's "Brand Colors"/"Logo"
    settings screen) — docs/03-DESIGN-SYSTEM.md §3.6. Also settable by Super
    Admin directly on `OrganizationSerializer` (the Organizations table's
    create+edit drawer) — this narrower endpoint exists so an Org Admin, who
    can't reach `OrganizationDetailView`'s broader Super-Admin-only PATCH,
    still has a scoped way to change these fields on their own org.
    Distinct from `Organization.primary_color`, which only recolors the
    pre-login tenant login panel. `logo_url` is read-only here — actually
    replacing the logo is a real file upload, via
    OrganizationLogoUploadView, not a pasted URL through this endpoint;
    it's included so the same "Branding" screen can show the current logo
    without a second round-trip.
    """

    class Meta:
        model = Organization
        fields = ["theme_overrides", "logo_url", "icon_url"]
        read_only_fields = ["logo_url", "icon_url"]

    def validate_theme_overrides(self, value):
        return validate_theme_overrides_shape(value)


class PlatformSmsSettingsSerializer(serializers.ModelSerializer):
    """
    Super Admin's platform-wide Onfon Media SMS gateway fallback (Settings
    screen) — the Organization-level equivalent is
    OrganizationSmsSettingsSerializer. `access_key`/`api_key` are write-only
    and only ever encrypted-at-rest (apps/tenancy/crypto.py), same pattern
    as PlatformEmailSettingsSerializer's host_password.
    """

    has_credentials = serializers.BooleanField(read_only=True)
    access_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new Onfon Access Key (encrypted at rest).",
    )
    api_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new Onfon API Key (encrypted at rest).",
    )

    class Meta:
        model = PlatformSmsSettings
        fields = [
            "provider",
            "sender_id",
            "client_id",
            "access_key",
            "api_key",
            "has_credentials",
            "updated_at",
        ]

    def update(self, instance, validated_data):
        access_key = validated_data.pop("access_key", None)
        if access_key:
            validated_data["access_key_encrypted"] = encrypt_value(access_key)
        api_key = validated_data.pop("api_key", None)
        if api_key:
            validated_data["api_key_encrypted"] = encrypt_value(api_key)
        return super().update(instance, validated_data)


class PlatformAiSettingsSerializer(serializers.ModelSerializer):
    """
    Super Admin's Anthropic API key for psychotherapy note assistance (AI
    Settings screen). `api_key` is write-only and only ever encrypted at rest
    (apps/tenancy/crypto.py), same pattern as PlatformSmsSettingsSerializer;
    `remove_api_key` falls back to the server's ANTHROPIC_API_KEY, if any.
    """

    has_credentials = serializers.BooleanField(read_only=True)
    api_key = serializers.CharField(write_only=True, required=False, allow_blank=True)
    remove_api_key = serializers.BooleanField(write_only=True, required=False, default=False)
    key_source = serializers.SerializerMethodField()
    default_model = serializers.SerializerMethodField()
    server_switch_on = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta:
        model = PlatformAiSettings
        fields = [
            "api_key",
            "remove_api_key",
            "has_credentials",
            "key_source",
            "model",
            "default_model",
            "server_switch_on",
            "updated_at",
            "updated_by_name",
        ]

    def get_key_source(self, obj):
        from apps.care_pathway import psy_ai

        return psy_ai.key_source()

    def get_default_model(self, obj):
        from apps.care_pathway import psy_ai

        return psy_ai.default_model()

    def get_server_switch_on(self, obj):
        from django.conf import settings

        return bool(getattr(settings, "PSYCHOTHERAPY_AI_ENABLED", False))

    def get_updated_by_name(self, obj):
        user = obj.updated_by
        return (user.get_full_name() or user.email) if user else ""

    def validate_model(self, value):
        return value.strip()

    def update(self, instance, validated_data):
        api_key = (validated_data.pop("api_key", None) or "").strip()
        if validated_data.pop("remove_api_key", False):
            validated_data["api_key_encrypted"] = ""
        elif api_key:
            validated_data["api_key_encrypted"] = encrypt_value(api_key)
        return super().update(instance, validated_data)


class OrganizationSmsSettingsSerializer(serializers.ModelSerializer):
    """
    Self-service Onfon Media SMS gateway configuration for a single tenant
    (Org Admin's own "SMS Configuration" settings screen, or Super Admin
    editing it on a tenant's behalf) — a narrow field subset of
    Organization, mirroring OrganizationEmailSettingsSerializer.
    """

    has_sms_credentials = serializers.BooleanField(read_only=True)
    sms_access_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new Onfon Access Key (encrypted at rest).",
    )
    sms_api_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        help_text="Write-only. Set to store a new Onfon API Key (encrypted at rest).",
    )

    class Meta:
        model = Organization
        fields = [
            "sms_provider",
            "sms_sender_id",
            "sms_client_id",
            "sms_access_key",
            "sms_api_key",
            "has_sms_credentials",
        ]

    def update(self, instance, validated_data):
        access_key = validated_data.pop("sms_access_key", None)
        if access_key:
            validated_data["sms_access_key_encrypted"] = encrypt_value(access_key)
        api_key = validated_data.pop("sms_api_key", None)
        if api_key:
            validated_data["sms_api_key_encrypted"] = encrypt_value(api_key)
        return super().update(instance, validated_data)


class PlatformHieSettingsSerializer(serializers.ModelSerializer):
    """
    Super Admin's DHA HIE service account (DHA / SHA Integration screen).
    `client_secret` is write-only and only ever stored encrypted
    (apps/tenancy/crypto.py), same pattern as PlatformAiSettingsSerializer.
    `callback_url` is what to give DHA; it embeds the unguessable token that
    authenticates inbound status callbacks.
    """

    has_credentials = serializers.BooleanField(read_only=True)
    client_secret = serializers.CharField(write_only=True, required=False, allow_blank=True)
    remove_client_secret = serializers.BooleanField(write_only=True, required=False, default=False)
    rotate_callback_token = serializers.BooleanField(write_only=True, required=False, default=False)
    source = serializers.SerializerMethodField()
    callback_url = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta:
        model = PlatformHieSettings
        fields = [
            "environment",
            "base_url",
            "client_id",
            "client_secret",
            "remove_client_secret",
            "has_credentials",
            "source",
            "tenant_id",
            "tenant_code",
            "public_api_base_url",
            "callback_url",
            "rotate_callback_token",
            "remittance_path",
            "remittance_claims_path",
            "updated_at",
            "updated_by_name",
        ]

    def get_source(self, obj):
        from django.conf import settings

        if obj.has_credentials and obj.base_url:
            return "saved"
        if getattr(settings, "HIE_API_CLIENT_ID", "") and getattr(settings, "HIE_API_BASE_URL", ""):
            return "environment"
        return "none"

    def get_callback_url(self, obj):
        from apps.insurance_claims.sha_callbacks import callback_token

        token = callback_token()
        base = (obj.public_api_base_url or "").rstrip("/")
        if not (base and token):
            return ""
        return f"{base}/integrations/dha/{token}/callbacks/<entity>-status/"

    def get_updated_by_name(self, obj):
        user = obj.updated_by
        return (user.get_full_name() or user.email) if user else ""

    def validate_base_url(self, value):
        return value.strip().rstrip("/")

    def validate_public_api_base_url(self, value):
        return value.strip().rstrip("/")

    def validate_remittance_path(self, value):
        return value.strip()

    def validate_remittance_claims_path(self, value):
        return value.strip()

    def update(self, instance, validated_data):
        import secrets

        secret = (validated_data.pop("client_secret", None) or "").strip()
        if validated_data.pop("remove_client_secret", False):
            # bandit B105 false positive: removing the secret.
            validated_data["client_secret_encrypted"] = ""  # nosec B105
        elif secret:
            validated_data["client_secret_encrypted"] = encrypt_value(secret)
        if validated_data.pop("rotate_callback_token", False):
            validated_data["callback_token_encrypted"] = encrypt_value(secrets.token_urlsafe(32))
        return super().update(instance, validated_data)
