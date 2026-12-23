import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.db.models.functions import TruncMonth
from django.http import FileResponse, JsonResponse
from django.utils import timezone
from rest_framework import generics, status, viewsets
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import ActivationInvite, User
from apps.accounts.permissions import (
    IsOrgAdmin,
    IsOwnOrganizationMember,
    IsPlatformSuperAdmin,
    IsPlatformSuperAdminOrOrgAdmin,
)
from apps.ipd_ward.models import Bed
from apps.notifications.sms import resolve_credentials_with_overrides, test_sms_connection
from apps.retention.mixins import NoHardDeleteMixin
from apps.tenancy.context import platform_admin_context
from apps.tenancy.crypto import decrypt_value
from config.errors import error_response

from .models import (
    HEALTH_PROVIDER_ORG_TYPES,
    Branch,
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
from .serializers import (
    BranchRegulatoryRecordSerializer,
    BranchSerializer,
    CreateOrganizationSerializer,
    DepartmentSerializer,
    MySubscriptionSerializer,
    OrganizationEmailSettingsSerializer,
    OrganizationSerializer,
    OrganizationSmsSettingsSerializer,
    OrganizationStatusSerializer,
    OrganizationThemeSerializer,
    PlatformAiSettingsSerializer,
    PlatformBrandingSerializer,
    PlatformEmailSettingsSerializer,
    PlatformHieSettingsSerializer,
    PlatformSmsSettingsSerializer,
    SubscriptionPlanSerializer,
    SubscriptionPolicySerializer,
    SubscriptionSerializer,
)

INVITE_TTL_DAYS = 7


def _reject_if_organization_suspended(organization):
    """Shared by BranchViewSet/DepartmentViewSet creation — a suspended
    organization's staff already can't log in at all (LoginView,
    TenantAwareJWTAuthentication), but a Super Admin acting from the
    platform console isn't gated by that, so this closes the same gap for
    creating new org structure under it."""
    if organization.status in Organization.BLOCKED_STATUSES:
        raise ValidationError(
            {
                "organization": (
                    "This organisation is suspended or archived — its structure can't be "
                    "changed."
                )
            }
        )


class OrganizationListCreateView(generics.ListCreateAPIView):
    """
    docs/04-MULTI-TENANCY.md §4.5 provisioning flow, step 1: "Super Admin
    creates the Organization record ... system generates a slug and a
    default Org Admin invite." Ties together the Phase 1 exit criteria in
    docs/11-ROADMAP-AND-PHASES.md: create an Organization, invite its Org
    Admin, and have that invite be a real, activatable ActivationInvite.

    Supports the Organizations screen's search/filter/group-by toolbar
    (citramac_SUPER-ADMIN.html): ?q=, ?status=, ?org_type=, ?ownership_type=.
    """

    permission_classes = [IsPlatformSuperAdmin]
    serializer_class = OrganizationSerializer

    def get_queryset(self):
        with platform_admin_context():
            queryset = Organization.objects.annotate(branch_count=Count("branch", distinct=True))
            params = self.request.query_params
            q = params.get("q")
            if q:
                queryset = queryset.filter(
                    Q(name__icontains=q) | Q(slug__icontains=q) | Q(dha_facility_code__icontains=q)
                )
            for field in ("status", "org_type", "ownership_type", "country", "county"):
                value = params.get(field)
                if value:
                    queryset = queryset.filter(**{field: value})
            return list(queryset.order_by("-created_at"))

    def create(self, request, *args, **kwargs):
        serializer = CreateOrganizationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with platform_admin_context(), transaction.atomic():
            organization = Organization.objects.create(
                name=data["name"],
                slug=data["slug"],
                org_type=data.get("org_type", "HOSPITAL"),
                facility_type=data.get("facility_type", ""),
                ownership_type=data.get("ownership_type", "PRIVATE"),
                dha_facility_code=data.get("dha_facility_code", ""),
                country=data.get("country") or "Kenya",
                county=data.get("county", ""),
                sub_county=data.get("sub_county", ""),
                status=Organization.STATUS_PENDING,
                logo_url=data.get("logo_url", ""),
                tagline=data.get("tagline", ""),
                primary_color=data.get("primary_color") or "#2e705f",
                support_email=data.get("support_email", ""),
                support_phone=data.get("support_phone", ""),
                website=data.get("website", ""),
                theme_overrides=data.get("theme_overrides") or {},
                psy_ai_allowed=data.get("psy_ai_allowed", False),
                psy_dictation_allowed=data.get("psy_dictation_allowed", False),
            )
            if organization.psy_ai_allowed or organization.psy_dictation_allowed:
                organization.psy_assist_changed_by = (
                    f"{request.user.get_full_name() or request.user.email} (Super Admin)"
                )
                organization.psy_assist_changed_at = timezone.now()
                organization.save(update_fields=["psy_assist_changed_by", "psy_assist_changed_at"])

            plan_code = data.get("subscription_plan_code")
            if plan_code:
                plan = SubscriptionPlan.objects.filter(code=plan_code).first()
                if plan:
                    organization.subscription_plan = plan
                    organization.save(update_fields=["subscription_plan"])
                    Subscription.objects.create(
                        organization=organization,
                        plan=plan,
                        billing_cycle=data.get("billing_cycle", "ANNUAL"),
                        started_on=timezone.localdate(),
                        current_period_end=timezone.localdate() + timedelta(days=365),
                    )

            org_admin_data = data["org_admin"]
            org_admin = User.objects.create_user(
                email=org_admin_data["email"],
                organization=organization,
                first_name=org_admin_data["first_name"],
                last_name=org_admin_data["last_name"],
                phone=org_admin_data.get("phone", ""),
                is_active=False,
            )
            # CreateOrganizationSerializer has no email_domains field, so
            # without this a brand-new org created through this screen would
            # never resolve on the tenant-branded login's discovery step
            # (apps.accounts.auth_views.TenantDiscoveryView) for anyone,
            # including its own Org Admin, until someone remembered to add
            # it by hand in Django admin.
            organization.register_email_domain(org_admin.email)

            from apps.accounts.catalogue import ROLE_KEY_ORG_ADMIN
            from apps.accounts.roles import organization_role

            org_admin_role = organization_role(organization, ROLE_KEY_ORG_ADMIN)
            if org_admin_role:
                from apps.accounts.access import set_assignments

                set_assignments(org_admin, [(org_admin_role, None)], created_by=request.user)

            invite = ActivationInvite.objects.create(
                organization=organization,
                user=org_admin,
                created_by=request.user,
                expires_at=timezone.now() + timezone.timedelta(days=INVITE_TTL_DAYS),
            )
            from apps.notifications.dispatch import queue_activation_invite

            queue_activation_invite(invite)

        return Response(OrganizationSerializer(organization).data, status=status.HTTP_201_CREATED)


class OrganizationDetailView(generics.RetrieveUpdateAPIView):
    """
    GET/PATCH a single Organization (Organizations table's edit drawer's
    "Save Changes"). `get_object` is overridden rather than left to DRF's
    default `get_queryset()`-based lookup: `get_object_or_404` requires a
    real QuerySet/Manager (it calls `.get()` on whatever it's given), and
    returning a `list(...)` here — as this used to do — makes DRF's own
    `hasattr(queryset, "get")` check fail on *every* pk, 404ing on every
    request regardless of whether the organization exists. The DB query
    itself must still run inside `platform_admin_context()`: `branch_count`
    joins across Branch, which is RLS-protected, and a Super Admin request's
    ambient tenant context is "no org" — without the bypass active at query
    time, that join would silently return 0 for every organization.
    """

    permission_classes = [IsPlatformSuperAdmin]
    serializer_class = OrganizationSerializer

    def get_object(self):
        with platform_admin_context():
            obj = generics.get_object_or_404(
                Organization.objects.annotate(branch_count=Count("branch", distinct=True)),
                pk=self.kwargs["pk"],
            )
        self.check_object_permissions(self.request, obj)
        return obj


class OrganizationStatusView(APIView):
    """
    Suspend/reactivate/verify an organization (row-action menu on the
    Organizations table + Branch Settings "Certification Status" cards).
    A normal field write, so it lands in AuditLogEntry automatically via
    apps.sysadmin_audit's generic signal wiring — no extra logging code
    needed here.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def post(self, request, pk):
        serializer = OrganizationStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
            organization.status = serializer.validated_data["status"]
            if (
                organization.status == Organization.STATUS_ACTIVE
                and not organization.mfl_verified_at
            ):
                organization.mfl_verified_at = timezone.now()
            organization.save()
        return Response(OrganizationSerializer(organization).data)


LOGO_ALLOWED_EXTENSIONS = (".png", ".jpg", ".jpeg", ".svg", ".webp")
LOGO_MAX_SIZE_BYTES = 30 * 1024 * 1024


def _validate_logo_upload(request, field="logo"):
    """
    Shared validation for both the platform-wide logo (PlatformBrandingView)
    and a specific organization's logo (OrganizationLogoUploadView) — same
    rules, same error shape (apps.accounts.auth_views's `{"error": {code,
    message}}` convention, not DRF's default `{"detail": ...}`, so the
    frontend's ApiError parsing actually surfaces the message).

    Returns (file, None) on success, or (None, error_response) on failure.
    """
    logo = request.FILES.get(field)
    label = "Icon" if field == "icon" else "Logo"
    if not logo:
        return None, Response(
            {"error": {"code": "NO_FILE", "message": "No file uploaded."}},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not logo.name.lower().endswith(LOGO_ALLOWED_EXTENSIONS):
        return None, Response(
            {
                "error": {
                    "code": "UNSUPPORTED_FILE_TYPE",
                    "message": f"{label} must be a PNG, JPG, WEBP, or SVG image.",
                }
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    if logo.size > LOGO_MAX_SIZE_BYTES:
        return None, Response(
            {"error": {"code": "FILE_TOO_LARGE", "message": f"{label} must be 30MB or smaller."}},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return logo, None


def _trimmed(upload):
    """The upload with its empty border trimmed (apps.tenancy.images), as a file
    Django storage can save, plus its extension."""
    from django.core.files.base import ContentFile

    from .images import trim_margins

    raw = upload.read()
    data, extension = trim_margins(raw, upload.name)
    stem, _, original = upload.name.rpartition(".")
    extension = extension or original.lower()
    return ContentFile(data, name=f"{stem or upload.name}.{extension}"), extension


class OrganizationLogoUploadView(APIView):
    """
    Attach/replace a specific organization's own logo (Add/Edit Organization
    drawer's "Branding" section — citramac_SUPER-ADMIN-v4.html — and Org
    Admin's own Branch Settings "Branding" section). Distinct from
    PlatformBrandingView: this sets `Organization.logo_url` (already a plain
    URLField, read by TenantDiscoveryView/TenantLoginStep for that org's
    branded login screen — docs/14-TENANT-BRANDED-LOGIN-UX.md), not the
    platform-wide mark. A real file upload, stored via Django's default
    storage under a per-org path, rather than requiring the caller to already
    have the image hosted somewhere and paste a URL — pasting a URL directly
    is still supported too, via the ordinary PATCH on OrganizationDetailView
    (Super Admin) or OrganizationThemeView-adjacent self-service (Org Admin).

    Same permission shape as OrganizationThemeView: Org Admin may only
    upload their own organization's logo, checked per-object since the pk
    is caller-supplied and get_object_or_404 alone doesn't confine it.
    `org_admin_can_create` isn't really about creation here — this is a
    file upload, so it has to be POST — but IsPlatformSuperAdminOrOrgAdmin's
    has_permission() blocks any Org Admin POST unless this flag is set,
    regardless of what the POST actually does.
    """

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]
    org_admin_can_create = True

    def post(self, request, pk):
        from django.core.files.storage import default_storage

        # `icon` (this organisation's sidebar only) or `logo` (its login screen).
        field = "icon" if "icon" in request.FILES else "logo"
        logo, error_response = _validate_logo_upload(request, field)
        if error_response:
            return error_response

        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
        self.check_object_permissions(request, organization)

        logo, extension = _trimmed(logo)
        with platform_admin_context():
            stored_path = default_storage.save(
                f"organizations/{field}s/{organization.slug}.{extension}", logo
            )
            url_field = f"{field}_url"
            setattr(
                organization,
                url_field,
                request.build_absolute_uri(default_storage.url(stored_path)),
            )
            organization.save(update_fields=[url_field])
        return Response(OrganizationSerializer(organization).data)


class PlatformBrandingView(APIView):
    """
    The CITRAMAC-the-product logo shown in every shell's sidebar and the
    generic (no-tenant-resolved) login screen — citramac_SUPER-ADMIN-v4.html.
    GET is intentionally open (AllowAny): the logo has to render on the login
    page before anyone has a token, and it isn't sensitive. Only Super Admin
    can upload a new one.
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsPlatformSuperAdmin()]

    def get(self, request):
        branding = PlatformBranding.get_solo()
        return Response(PlatformBrandingSerializer(branding, context={"request": request}).data)

    def post(self, request):
        # `icon` is the Super Admin mark used in platform emails and the
        # platform console; `logo` is the full public platform mark.
        field = "icon" if "icon" in request.FILES else "logo"
        upload, error_response = _validate_logo_upload(request, field)
        if error_response:
            return error_response

        branding = PlatformBranding.get_solo()
        setattr(branding, field, _trimmed(upload)[0])
        branding.updated_by = request.user
        branding.save()
        return Response(PlatformBrandingSerializer(branding, context={"request": request}).data)

    def patch(self, request):
        # Theme-only update — GET stays AllowAny (needed pre-login), but
        # get_permissions() above already restricts every non-GET method
        # (including this PATCH) to IsPlatformSuperAdmin.
        branding = PlatformBranding.get_solo()
        serializer = PlatformBrandingSerializer(
            branding, data=request.data, partial=True, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class PlatformEmailSettingsView(APIView):
    """
    Super Admin's platform-wide SMTP fallback (Settings screen) — used for
    platform staff email and for any tenant that hasn't configured its own
    SMTP (see OrganizationEmailSettingsView, apps.notifications.email).
    Unlike PlatformBrandingView, GET is Super-Admin-only: this holds SMTP
    credentials, not a public logo.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        email_settings = PlatformEmailSettings.get_solo()
        return Response(PlatformEmailSettingsSerializer(email_settings).data)

    def patch(self, request):
        email_settings = PlatformEmailSettings.get_solo()
        serializer = PlatformEmailSettingsSerializer(
            email_settings, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class OrganizationEmailSettingsView(APIView):
    """
    Self-service SMTP configuration for a single organization's outbound
    email — lets each tenant configure its own email without Super
    Admin/terraform involvement. A narrow endpoint over Organization's
    email_* fields only, mirroring OrganizationLogoUploadView's precedent of
    carving out one self-service concern rather than widening
    OrganizationDetailView's Super-Admin-only PATCH to the whole resource
    (which would also expose org_type/status/subscription_plan to Org
    Admins). Org Admins may only read/write their own organization —
    enforced by IsPlatformSuperAdminOrOrgAdmin's object-level check.
    """

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]

    def _get_organization(self, request, pk):
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
        self.check_object_permissions(request, organization)
        return organization

    def get(self, request, pk):
        organization = self._get_organization(request, pk)
        return Response(OrganizationEmailSettingsSerializer(organization).data)

    def patch(self, request, pk):
        organization = self._get_organization(request, pk)
        serializer = OrganizationEmailSettingsSerializer(
            organization, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class OrganizationSetupChecklistView(APIView):
    """What the Org Admin still has to fill in (apps.tenancy.setup_checklist) —
    the Org Admin dashboard's setup card. The organisation's own Org Admin only."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from rest_framework.exceptions import PermissionDenied

        from apps.accounts.access import is_org_admin

        from .setup_checklist import checklist

        if not is_org_admin(request.user) or request.user.organization_id != pk:
            raise PermissionDenied(
                "Only this organisation's Org Admin can see its setup checklist."
            )
        return Response({"items": checklist(request.user.organization, admin=request.user)})


class OrganizationThemeView(APIView):
    """
    Self-service org-wide light/dark theme (every color token except the
    platform-only status colors) — docs/03-DESIGN-SYSTEM.md §3.6. Same narrow-endpoint-over-one-concern precedent as
    OrganizationEmailSettingsView, rather than widening OrganizationDetailView's
    Super-Admin-only PATCH. Editing (PATCH) is Org-Admin-only, enforced by
    IsPlatformSuperAdminOrOrgAdmin's object-level check. GET is broader —
    IsOwnOrganizationMember, same get_permissions()-per-method shape as
    PlatformBrandingView — since AppShell.tsx (every portal's shared chrome)
    fetches this to apply the org's logo/colors over the platform baseline
    for *any* logged-in member of the org, not just whoever administers it.
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsOwnOrganizationMember()]
        return [IsPlatformSuperAdminOrOrgAdmin()]

    def _get_organization(self, request, pk):
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
        self.check_object_permissions(request, organization)
        return organization

    def get(self, request, pk):
        organization = self._get_organization(request, pk)
        return Response(OrganizationThemeSerializer(organization).data)

    def patch(self, request, pk):
        organization = self._get_organization(request, pk)
        serializer = OrganizationThemeSerializer(organization, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class PlatformSmsSettingsView(APIView):
    """
    Super Admin's platform-wide Onfon Media SMS gateway fallback (Settings
    screen) — used for any tenant that hasn't configured its own SMS
    gateway (see OrganizationSmsSettingsView, apps.notifications.sms). GET
    is Super-Admin-only, same as PlatformEmailSettingsView: this holds
    gateway credentials, not a public value.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        sms_settings = PlatformSmsSettings.get_solo()
        return Response(PlatformSmsSettingsSerializer(sms_settings).data)

    def patch(self, request):
        sms_settings = PlatformSmsSettings.get_solo()
        serializer = PlatformSmsSettingsSerializer(sms_settings, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class PlatformSmsTestView(APIView):
    """
    "Test connection" button on the Super Admin SMS Settings screen — sends
    a real one-off SMS via Onfon using the platform-wide fallback
    credentials, so an admin can confirm Onfon is reachable (and see
    exactly which credential is wrong, if not) before any tenant ends up
    depending on this for OTP delivery. Accepts optional sender_id/
    client_id/access_key/api_key overrides in the body so unsaved form
    edits can be tested without a PATCH first — same "blank keeps the
    saved value" semantics as the settings PATCH itself.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def post(self, request):
        phone = (request.data.get("phone") or "").strip()
        if not phone:
            return error_response(
                "PHONE_REQUIRED", "phone is required.", status.HTTP_400_BAD_REQUEST
            )

        sms_settings = PlatformSmsSettings.get_solo()
        credentials = resolve_credentials_with_overrides(
            sms_settings.sender_id,
            sms_settings.client_id,
            decrypt_value(sms_settings.access_key_encrypted),
            decrypt_value(sms_settings.api_key_encrypted),
            request.data,
        )
        if credentials is None:
            return Response(
                {
                    "success": False,
                    "message": "Sender ID, Client ID, Access Key and API Key are all required.",
                }
            )
        return Response(test_sms_connection(credentials, phone))


class PlatformAiSettingsView(APIView):
    """
    Super Admin's Anthropic API key + model for psychotherapy note assistance
    (AI Settings screen). Super-Admin-only for GET too — it describes a
    credential. The key itself is never returned.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        return Response(PlatformAiSettingsSerializer(PlatformAiSettings.get_solo()).data)

    def patch(self, request):
        ai_settings = PlatformAiSettings.get_solo()
        serializer = PlatformAiSettingsSerializer(ai_settings, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(PlatformAiSettingsSerializer(PlatformAiSettings.get_solo()).data)


class PlatformAiTestView(APIView):
    """
    "Test connection" on the AI Settings screen: one tiny request with no
    client data, using an unsaved key/model from the form when given, else the
    saved ones — same "blank keeps the saved value" semantics as the SMS test.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def post(self, request):
        from apps.care_pathway import psy_ai

        key = (request.data.get("api_key") or "").strip() or psy_ai.api_key()
        model = (request.data.get("model") or "").strip() or psy_ai.model_name()
        return Response(psy_ai.test_connection(key, model))


class PlatformHieSettingsView(APIView):
    """
    Super Admin's DHA HIE service account, callback and remittance settings
    (DHA / SHA Integration screen). Super-Admin-only for GET too — it
    describes a credential. The secret itself is never returned.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        return Response(PlatformHieSettingsSerializer(PlatformHieSettings.get_solo()).data)

    def patch(self, request):
        hie_settings = PlatformHieSettings.get_solo()
        serializer = PlatformHieSettingsSerializer(hie_settings, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        from django.core.cache import cache

        from apps.dha_interop.hie_api import HieNotConfigured, platform_credentials

        try:
            cache.delete(platform_credentials().cache_key)
        except HieNotConfigured:
            pass
        # New settings are a deliberate retry: calls paused after failures resume.
        from apps.dha_interop.hie_api import reset_breaker

        reset_breaker()
        return Response(PlatformHieSettingsSerializer(PlatformHieSettings.get_solo()).data)


class PlatformHieTestView(APIView):
    """
    "Test connection": signs in with the saved service account, then looks
    every SHA branch's FR code up in the DHA Facility Registry (recording the
    answer on the branch). No client data is sent.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def post(self, request):
        from apps.dha_interop.hie_api import test_connection
        from apps.dha_interop.registries import (
            RegistryError,
            facility_summary,
            verify_branch_facility,
        )

        result = test_connection()
        facilities = []
        if result["success"]:
            with platform_admin_context():
                for branch in (
                    Branch.objects.unscoped()
                    .filter(is_active=True)
                    .exclude(sha_fr_code="")
                    .select_related("organization")
                ):
                    try:
                        verify_branch_facility(branch)
                        facilities.append(
                            {
                                "branch": branch.name,
                                "organization": branch.organization.name,
                                **facility_summary(branch),
                            }
                        )
                    except RegistryError as exc:
                        facilities.append(
                            {
                                "branch": branch.name,
                                "organization": branch.organization.name,
                                "status": "ERROR",
                                "problem": exc.message,
                            }
                        )
        return Response({**result, "facilities": facilities})


class PlatformHieCallbackRegistrationView(APIView):
    """POST: register — or repair — the claim / preauth / authorisation status
    callbacks with the HIE for every SHA branch (idempotent). GET: read every
    branch's registration back from the HIE and report what would stop
    callbacks arriving (claims__guides__status-callbacks.md, troubleshooting)."""

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        from apps.insurance_claims.sha_callbacks import check_callbacks
        from apps.insurance_claims.sha_eligibility import ShaError

        report = []
        with platform_admin_context():
            for branch in (
                Branch.objects.unscoped()
                .filter(is_active=True, sha_claims_enabled=True)
                .exclude(sha_fr_code="")
            ):
                try:
                    report.append({"branch": branch.name, "checks": check_callbacks(branch)})
                except ShaError as exc:
                    report.append({"branch": branch.name, "error": exc.message})
        return Response({"branches": report})

    def post(self, request):
        from apps.insurance_claims.sha_callbacks import register_callbacks
        from apps.insurance_claims.sha_eligibility import ShaError

        results = []
        with platform_admin_context():
            for branch in (
                Branch.objects.unscoped()
                .filter(is_active=True, sha_claims_enabled=True)
                .exclude(sha_fr_code="")
            ):
                try:
                    results.append({"branch": branch.name, "results": register_callbacks(branch)})
                except ShaError as exc:
                    results.append({"branch": branch.name, "error": exc.message})
        return Response({"branches": results})


class PlatformHieLogView(APIView):
    """The latest HIE calls, for troubleshooting (bodies stay redacted on the
    server and are not returned). Filters: `service` (a key of
    ShaTransactionLog.SERVICES), `type`, `status` (SUCCESS / FAILED / PENDING /
    INTERRUPTED), `organization`, `days`, and `q` — a DHA trace id, the
    "HIE log xxxxxxxx" reference staff are shown, a request id or part of an
    endpoint."""

    permission_classes = [IsPlatformSuperAdmin]
    LIMIT = 200
    # A call still PENDING after this long had its process stop before the HIE
    # answered (the web worker's own limit is 120 s, gunicorn.conf.py).
    INTERRUPTED_AFTER = timedelta(minutes=5)

    def get(self, request):
        from apps.dha_interop.hie_api import (
            HieNotConfigured,
            breaker_state,
            platform_credentials_base_url,
        )
        from apps.dha_interop.models import ShaTransactionLog

        params = request.query_params
        now = timezone.now()
        stale = now - self.INTERRUPTED_AFTER
        with platform_admin_context():
            rows = ShaTransactionLog.objects.all()
            service = (params.get("service") or "").strip().upper()
            if service:
                if service not in ShaTransactionLog.SERVICES:
                    raise ValidationError({"service": ["Unknown DHA service."]})
                rows = rows.filter(transaction_type__in=ShaTransactionLog.SERVICES[service][1])
            type_filter = (params.get("type") or "").strip().upper()
            if type_filter:
                rows = rows.filter(transaction_type=type_filter)
            status_filter = (params.get("status") or "").strip().upper()
            if status_filter == "INTERRUPTED":
                rows = rows.filter(status="PENDING", created_at__lt=stale)
            elif status_filter == "PENDING":
                rows = rows.filter(status="PENDING", created_at__gte=stale)
            elif status_filter:
                rows = rows.filter(status=status_filter)
            organization = (params.get("organization") or "").strip()
            if organization:
                try:
                    rows = rows.filter(organization_id=uuid.UUID(organization))
                except ValueError:
                    raise ValidationError({"organization": ["Not an organisation id."]}) from None
            days = (params.get("days") or "").strip()
            if days:
                try:
                    rows = rows.filter(created_at__gte=now - timedelta(days=max(int(days), 1)))
                except ValueError:
                    raise ValidationError({"days": ["Enter a number of days."]}) from None
            # Staff quote a reference as shown to them: "(trace <id>)" or "HIE log <id>".
            query = (params.get("q") or "").strip().strip("()").strip()
            query = re.sub(r"^(?:hie\s+log|trace)\s+", "", query, flags=re.IGNORECASE).strip()
            if query:
                rows = rows.filter(
                    Q(trace_id__icontains=query)
                    | Q(id__istartswith=query)
                    | Q(request_id__istartswith=query)
                    | Q(endpoint__icontains=query)
                )
            total = rows.count()
            rows = list(rows[: self.LIMIT])
            organizations = dict(
                Organization.objects.filter(
                    id__in={r.organization_id for r in rows if r.organization_id}
                ).values_list("id", "name")
            )
            branches = dict(
                Branch.objects.unscoped()
                .filter(id__in={r.branch_id for r in rows if r.branch_id})
                .values_list("id", "name")
            )
            actors = {
                u.id: (u.get_full_name() or u.email)
                for u in User.objects.filter(
                    id__in={r.actor_user_id for r in rows if r.actor_user_id}
                )
            }
        try:
            breaker = breaker_state(platform_credentials_base_url())
        except HieNotConfigured:
            breaker = {"failures": 0, "open_until": 0}
        paused = max(int(breaker["open_until"] - now.timestamp()), 0)

        def status_of(r):
            if r.status == "PENDING" and r.created_at < stale:
                return "INTERRUPTED"
            return r.status

        return Response(
            {
                "connection": {
                    "recent_failures": breaker["failures"],
                    "paused_for_seconds": paused,
                },
                "services": [
                    {"key": key, "label": label}
                    for key, (label, _) in ShaTransactionLog.SERVICES.items()
                ],
                "count": total,
                "limit": self.LIMIT,
                "transactions": [
                    {
                        "id": str(r.id),
                        "reference": f"HIE log {str(r.id)[:8]}",
                        "at": r.created_at.isoformat(),
                        "service": ShaTransactionLog.service_of(r.transaction_type),
                        "type": r.get_transaction_type_display(),
                        "method": r.method,
                        "endpoint": r.endpoint,
                        "status": status_of(r),
                        "http_status": r.http_status,
                        "trace_id": r.trace_id,
                        "error": (
                            "The process stopped before the HIE answered, so the outcome is "
                            "unknown: check the record at the HIE before repeating it."
                            if status_of(r) == "INTERRUPTED"
                            else r.error_detail
                        ),
                        "duration_ms": r.duration_ms,
                        "retries": r.retry_count,
                        "organization": organizations.get(r.organization_id, ""),
                        "branch": branches.get(r.branch_id, ""),
                        "actor": actors.get(r.actor_user_id, ""),
                        "request_id": r.request_id,
                    }
                    for r in rows
                ],
            }
        )


class OrganizationSmsSettingsView(APIView):
    """
    Self-service Onfon Media SMS gateway configuration for a single
    organization's outbound SMS (OTP + appointment reminders) — lets each
    tenant configure its own gateway without Super Admin/terraform
    involvement. A narrow endpoint over Organization's sms_* fields only,
    same precedent as OrganizationEmailSettingsView. Org Admins may only
    read/write their own organization — enforced by
    IsPlatformSuperAdminOrOrgAdmin's object-level check.
    """

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]

    def _get_organization(self, request, pk):
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
        self.check_object_permissions(request, organization)
        return organization

    def get(self, request, pk):
        organization = self._get_organization(request, pk)
        return Response(OrganizationSmsSettingsSerializer(organization).data)

    def patch(self, request, pk):
        organization = self._get_organization(request, pk)
        serializer = OrganizationSmsSettingsSerializer(
            organization, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class OrganizationSmsTestView(APIView):
    """
    "Test connection" button on the Org Admin Branch Settings > SMS
    Configuration card — sends a real one-off SMS via Onfon using this
    organization's own gateway credentials. Same unsaved-edit-override and
    object-level access rules as OrganizationSmsSettingsView.
    """

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]

    def post(self, request, pk):
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=pk)
        self.check_object_permissions(request, organization)

        phone = (request.data.get("phone") or "").strip()
        if not phone:
            return error_response(
                "PHONE_REQUIRED", "phone is required.", status.HTTP_400_BAD_REQUEST
            )

        credentials = resolve_credentials_with_overrides(
            organization.sms_sender_id,
            organization.sms_client_id,
            decrypt_value(organization.sms_access_key_encrypted),
            decrypt_value(organization.sms_api_key_encrypted),
            request.data,
        )
        if credentials is None:
            return Response(
                {
                    "success": False,
                    "message": "Sender ID, Client ID, Access Key and API Key are all required.",
                }
            )
        return Response(test_sms_connection(credentials, phone))


def _license_status_filter(status):
    """Q for Branch.license_status — computed in SQL so it can filter a page."""
    today = timezone.localdate()
    window_end = today + timedelta(days=max(settings.FACILITY_LICENSE_REMINDER_DAYS, default=0))
    if status == Branch.LICENSE_MISSING:
        return Q(facility_license_valid_until__isnull=True)
    if status == Branch.LICENSE_EXPIRED:
        return Q(facility_license_valid_until__lt=today)
    if status == Branch.LICENSE_EXPIRING:
        return Q(
            facility_license_valid_until__gte=today, facility_license_valid_until__lte=window_end
        )
    if status == Branch.LICENSE_VALID:
        return Q(facility_license_valid_until__gt=window_end)
    raise ValidationError({"license_status": "Expected MISSING, VALID, EXPIRING or EXPIRED."})


class BranchViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    A branch is deactivated (is_active), never deleted: its clients, episodes
    and audit trail stay attached to it.

    Super Admin: every branch across every tenant (Branches screen). Org
    Admin: their own organization's branches, including creating new ones
    (Branches & Departments screen) — docs/04-MULTI-TENANCY.md §4.1: "Org
    Admin... manages that org's Branches". Enforced by TenantScopedManager
    auto-scoping for get_queryset() and IsPlatformSuperAdminOrOrgAdmin for
    object-level writes; perform_create below is what actually confines an
    Org Admin's new Branch to their own organization no matter what
    `organization` value the request body sends.
    """

    serializer_class = BranchSerializer
    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]
    org_admin_can_create = True

    def get_queryset(self):
        queryset = (
            Branch.objects.annotate(
                ward_count=Count("ward", distinct=True),
            )
            .select_related("organization")
            .prefetch_related("identifier_changes__changed_by")
        )
        params = self.request.query_params
        q = params.get("q")
        if q:
            queryset = queryset.filter(
                Q(name__icontains=q)
                | Q(mfl_code__icontains=q)
                | Q(kmpdc_registration_number__icontains=q)
                | Q(sha_fr_code__icontains=q)
            )
        for field in ("country", "county", "facility_level", "mhp_registration_status"):
            value = params.get(field)
            if value:
                queryset = queryset.filter(**{field: value})
        license_status = params.get("license_status")
        if license_status:
            queryset = queryset.filter(_license_status_filter(license_status))
        if params.get("missing_identifiers") == "true":
            queryset = queryset.filter(
                Q(
                    kmpdc_registration_number="",
                    organization__org_type__in=HEALTH_PROVIDER_ORG_TYPES,
                )
                | Q(sha_claims_enabled=True, sha_fr_code="")
            )
        return queryset.order_by("name")

    def perform_create(self, serializer):
        user = self.request.user
        if user.is_superuser:
            organization_id = self.request.data.get("organization")
            with platform_admin_context():
                organization = generics.get_object_or_404(Organization, pk=organization_id)
        else:
            # Org Admin's new Branch always belongs to their own
            # organization — any `organization` the request body sent is
            # ignored, not merely validated, so it can't be used to create
            # a Branch under a different tenant.
            organization = user.organization
        _reject_if_organization_suspended(organization)
        serializer.save(
            organization=organization,
            ownership_type=serializer.validated_data.get(
                "ownership_type", organization.ownership_type
            ),
        )


class BranchFacilityRegistryView(APIView):
    """Org Admin / Super Admin: look this branch's FR code up in the DHA
    Facility Registry now and record the registry's answer."""

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]

    def post(self, request, pk):
        from apps.dha_interop.registries import RegistryError, verify_branch_facility

        branch = generics.get_object_or_404(Branch, pk=pk)
        self.check_object_permissions(request, branch)
        try:
            verify_branch_facility(branch)
        except RegistryError as exc:
            return error_response(
                "registry_refused",
                exc.message,
                status.HTTP_400_BAD_REQUEST,
                fields={exc.field: [exc.message]} if exc.field else None,
            )
        return Response(BranchSerializer(branch, context={"request": request}).data)


# ── branch regulatory documents ─────────────────────────────────────────────

# More than any one document plausibly needs, few enough that one request
# can't be used to flood storage.
REGULATORY_MAX_FILES_PER_REQUEST = 20


def _check_regulatory_uploads(uploads):
    """Every file a PDF, PNG or JPEG of at most 10 MB (the professional-profile
    rule, reused); all are checked before any is stored."""
    from apps.accounts.practitioner_profile import check_upload

    if not uploads:
        raise ValidationError({"files": ["Choose at least one file to upload."]})
    if len(uploads) > REGULATORY_MAX_FILES_PER_REQUEST:
        raise ValidationError(
            {"files": [f"Upload at most {REGULATORY_MAX_FILES_PER_REQUEST} files at a time."]}
        )
    problems = []
    for upload in uploads:
        try:
            check_upload(upload)
        except ValidationError as exc:
            detail = (
                exc.detail.get("file", exc.detail) if isinstance(exc.detail, dict) else exc.detail
            )
            messages = detail if isinstance(detail, list) else [detail]
            problems.append(f"{upload.name}: " + " ".join(str(m) for m in messages))
    if problems:
        raise ValidationError({"files": problems})


def _store_regulatory_files(record, uploads, user):
    for upload in uploads:
        BranchRegulatoryFile.objects.create(
            organization_id=record.organization_id,
            record=record,
            file=upload,
            original_name=upload.name[:255],
            size=upload.size,
            uploaded_by=user,
        )


class _BranchRegulatoryBase(APIView):
    """
    A branch's regulatory documents (BranchRegulatoryRecord, each with many
    BranchRegulatoryFile). Same audience as Branch Settings: Org Admin for
    their own organisation's branches, Super Admin for any. Every write is
    audited by the generic save signals (apps.sysadmin_audit.signals — file
    names and ids, never contents); every download is a VIEW entry. Nothing is
    deleted: removing a record or a file hides it.
    """

    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]
    # Uploads are POSTs; IsPlatformSuperAdminOrOrgAdmin refuses an Org Admin
    # POST unless the view opts in.
    org_admin_can_create = True
    parser_classes = [MultiPartParser, FormParser]

    def get_branch(self, request, pk):
        branch = generics.get_object_or_404(Branch, pk=pk)
        self.check_object_permissions(request, branch)
        return branch

    @staticmethod
    def get_record(branch, record_id):
        return generics.get_object_or_404(
            BranchRegulatoryRecord, pk=record_id, branch=branch, removed_at__isnull=True
        )

    @staticmethod
    def get_file(record, file_id):
        return generics.get_object_or_404(
            BranchRegulatoryFile, pk=file_id, record=record, removed_at__isnull=True
        )

    @staticmethod
    def records_response(branch, status_code=status.HTTP_200_OK):
        records = (
            BranchRegulatoryRecord.objects.filter(branch=branch, removed_at__isnull=True)
            .select_related("created_by")
            .prefetch_related(
                Prefetch(
                    "files",
                    queryset=BranchRegulatoryFile.objects.filter(
                        removed_at__isnull=True
                    ).select_related("uploaded_by"),
                )
            )
        )
        return Response(
            BranchRegulatoryRecordSerializer(records, many=True).data, status=status_code
        )


class BranchRegulatoryRecordsView(_BranchRegulatoryBase):
    """GET: the branch's regulatory documents. POST (multipart): add one — its
    fields plus one or more files under `files`."""

    def get(self, request, pk):
        return self.records_response(self.get_branch(request, pk))

    def post(self, request, pk):
        branch = self.get_branch(request, pk)
        serializer = BranchRegulatoryRecordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploads = request.FILES.getlist("files")
        _check_regulatory_uploads(uploads)
        with transaction.atomic():
            record = serializer.save(
                organization_id=branch.organization_id, branch=branch, created_by=request.user
            )
            _store_regulatory_files(record, uploads, request.user)
        return self.records_response(branch, status.HTTP_201_CREATED)


class BranchRegulatoryRecordView(_BranchRegulatoryBase):
    """DELETE: remove a record — hidden with its files, the rows kept."""

    def delete(self, request, pk, record_id):
        branch = self.get_branch(request, pk)
        record = self.get_record(branch, record_id)
        record.removed_at = timezone.now()
        record.removed_by = request.user
        record.save(update_fields=["removed_at", "removed_by", "updated_at"])
        return self.records_response(branch)


class BranchRegulatoryFilesView(_BranchRegulatoryBase):
    """POST (multipart): add one or more files (`files`) to a record."""

    def post(self, request, pk, record_id):
        branch = self.get_branch(request, pk)
        record = self.get_record(branch, record_id)
        uploads = request.FILES.getlist("files")
        _check_regulatory_uploads(uploads)
        with transaction.atomic():
            _store_regulatory_files(record, uploads, request.user)
        return self.records_response(branch, status.HTTP_201_CREATED)


class BranchRegulatoryFileView(_BranchRegulatoryBase):
    """GET: the file itself (authenticated, audited). DELETE: remove it — hidden,
    the row and stored file kept."""

    def get(self, request, pk, record_id, file_id):
        from apps.sysadmin_audit.audit import write_entry
        from apps.sysadmin_audit.models import AuditLogEntry

        branch = self.get_branch(request, pk)
        record = self.get_record(branch, record_id)
        stored = self.get_file(record, file_id)
        try:
            handle = stored.file.open("rb")
        except FileNotFoundError:
            raise NotFound("The stored file could not be found.") from None
        write_entry(
            stored,
            AuditLogEntry.ACTION_VIEW,
            {
                "document": "branch_regulatory_file",
                "branch": str(branch.pk),
                "record": str(record.pk),
                "file": stored.original_name,
            },
        )
        return FileResponse(handle, as_attachment=False, filename=stored.original_name)

    def delete(self, request, pk, record_id, file_id):
        branch = self.get_branch(request, pk)
        record = self.get_record(branch, record_id)
        stored = self.get_file(record, file_id)
        stored.removed_at = timezone.now()
        stored.removed_by = request.user
        stored.save(update_fields=["removed_at", "removed_by", "updated_at"])
        return self.records_response(branch)


class DepartmentViewSet(viewsets.ModelViewSet):
    """
    Org unit one level below Branch (docs/04-MULTI-TENANCY.md §4.1) — a
    branch's Pharmacy, Records, Nursing, etc. Same tenant-scoping shape as
    BranchViewSet, but creation was never restricted to Super Admin here:
    there's no MFL/registration concept at this level.
    """

    serializer_class = DepartmentSerializer
    permission_classes = [IsPlatformSuperAdminOrOrgAdmin]
    org_admin_can_create = True

    def get_queryset(self):
        queryset = Department.objects.select_related("organization", "branch")
        params = self.request.query_params
        q = params.get("q")
        if q:
            queryset = queryset.filter(name__icontains=q)
        branch_id = params.get("branch")
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset.order_by("name")

    def _resolve_organization(self):
        user = self.request.user
        if user.is_superuser:
            organization_id = self.request.data.get("organization")
            with platform_admin_context():
                return generics.get_object_or_404(Organization, pk=organization_id)
        return user.organization

    def _validate_branch(self, branch, organization):
        if branch is not None and branch.organization_id != organization.id:
            raise ValidationError({"branch": "This branch does not belong to your organization."})
        if branch is not None and not branch.is_active:
            raise ValidationError({"branch": "This branch is no longer active."})

    def perform_create(self, serializer):
        organization = self._resolve_organization()
        _reject_if_organization_suspended(organization)
        branch = serializer.validated_data.get("branch")
        self._validate_branch(branch, organization)
        serializer.save(organization=organization)

    def perform_update(self, serializer):
        organization = serializer.instance.organization
        branch = serializer.validated_data.get("branch", serializer.instance.branch)
        self._validate_branch(branch, organization)
        serializer.save()


class SubscriptionPlanViewSet(viewsets.ModelViewSet):
    """Catalog is platform-owned: Super Admin has full CRUD, everyone
    authenticated can read it (needed to render plan choices during
    onboarding and the Org Admin's own plan display)."""

    serializer_class = SubscriptionPlanSerializer
    queryset = SubscriptionPlan.objects.all()

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsAuthenticated()]
        return [IsPlatformSuperAdmin()]


class SubscriptionViewSet(viewsets.ModelViewSet):
    """Super Admin: every tenant's subscription (Subscriptions & Billing
    screen). Org Admin: read-only, their own org's subscription only.

    IsPlatformSuperAdminOrOrgAdmin on its own only blocks an Org Admin's
    POST, so writes are gated to Super Admin explicitly here — otherwise an
    Org Admin could PATCH their own `status`/`current_period_end`/`plan`.
    DELETE is not offered at all: a subscription that ends is CANCELED or
    EXPIRED, never removed, so the tenant's billing history stays intact."""

    serializer_class = SubscriptionSerializer
    org_admin_can_create = False
    http_method_names = ["get", "post", "patch", "put", "head", "options"]

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsPlatformSuperAdminOrOrgAdmin()]
        return [IsPlatformSuperAdmin()]

    def get_queryset(self):
        return Subscription.objects.select_related("organization", "plan").order_by(
            "current_period_end"
        )

    def perform_create(self, serializer):
        organization_id = self.request.data.get("organization")
        with platform_admin_context():
            organization = generics.get_object_or_404(Organization, pk=organization_id)
        if Subscription.all_objects.filter(organization=organization).exists():
            raise ValidationError("This organization already has a subscription.")
        serializer.save(organization=organization)


class PlatformHealthView(APIView):
    """
    Super Admin topbar status light. Real checks only — the database, the
    cache/broker, and whether any notice failed to reach a tenant in the
    last 24 hours (NotificationDelivery FAILED/NOT_CONFIGURED) — so "All
    systems operational" is only ever shown when it's true. `/healthz` is
    the Kubernetes probe and isn't routed to the browser by the ingress.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        from django.core.cache import cache
        from django.db import connections
        from django.db.utils import OperationalError

        from apps.notifications.models import NotificationDelivery

        checks = {}
        try:
            connections["default"].cursor()
            checks["database"] = "ok"
        except OperationalError:
            checks["database"] = "unavailable"
        try:
            cache.set("platform-health-probe", "1", 10)
            checks["cache"] = "ok" if cache.get("platform-health-probe") == "1" else "unavailable"
        except Exception:  # noqa: BLE001 — any cache backend failure is "unavailable"
            checks["cache"] = "unavailable"
        undelivered = NotificationDelivery.objects.filter(
            status__in=[
                NotificationDelivery.STATUS_FAILED,
                NotificationDelivery.STATUS_NOT_CONFIGURED,
            ],
            updated_at__gte=timezone.now() - timedelta(days=1),
        ).count()
        checks["notification_delivery"] = "ok" if undelivered == 0 else "degraded"
        healthy = all(value == "ok" for value in checks.values())
        return Response(
            {
                "status": "ok" if healthy else "degraded",
                "checks": checks,
                "undelivered_notices_24h": undelivered,
            }
        )


class SubscriptionPolicyView(APIView):
    """Super Admin: reminder schedule, grace period and renewal contact for every tenant."""

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        return Response(SubscriptionPolicySerializer(SubscriptionPolicy.get_solo()).data)

    def patch(self, request):
        serializer = SubscriptionPolicySerializer(
            SubscriptionPolicy.get_solo(), data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class MySubscriptionView(APIView):
    """
    Any member of a tenant: their own organization's subscription state —
    drives the renewal/read-only banner every user sees and the Org Admin
    Subscription page. `null` for platform staff and for a tenant with no
    subscription record.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        subscription = (
            Subscription.objects.select_related("plan")
            .filter(organization_id=request.user.organization_id)
            .first()
            if request.user.organization_id
            else None
        )
        if subscription is None:
            # DRF's JSONRenderer renders `Response(None)` as an *empty* body,
            # which a client can't tell apart from "{}" — the frontend read it
            # as a subscription object and crashed the whole shell for Super
            # Admins and for tenants with no subscription record. Send a
            # literal JSON `null` so "no subscription" is unambiguous.
            return JsonResponse(None, safe=False)
        return Response(MySubscriptionSerializer(subscription).data)


class PlatformDashboardStatsView(APIView):
    """Stat cards + charts on the Super Admin Platform Dashboard."""

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        from apps.sysadmin_audit.models import AuditLogEntry

        with platform_admin_context():
            total_orgs = Organization.objects.count()
            pending = Organization.objects.filter(status=Organization.STATUS_PENDING).count()
            active_users = User.all_objects.filter(is_active=True).count()
            total_branches = Branch.objects.count()

            month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            orgs_added_this_month = Organization.objects.filter(created_at__gte=month_start).count()
            branches_added_this_month = Branch.objects.filter(created_at__gte=month_start).count()
            users_added_this_month = User.all_objects.filter(created_at__gte=month_start).count()

            since = timezone.now() - timedelta(days=210)
            growth = list(
                Organization.objects.filter(created_at__gte=since)
                .annotate(month=TruncMonth("created_at"))
                .values("month")
                .annotate(count=Count("id"))
                .order_by("month")
            )
            by_level = list(
                Branch.objects.values("facility_level")
                .annotate(count=Count("id"))
                .order_by("facility_level")
            )
            recent = OrganizationSerializer(
                Organization.objects.annotate(branch_count=Count("branch", distinct=True)).order_by(
                    "-created_at"
                )[:5],
                many=True,
            ).data

            activity_rows = list(AuditLogEntry.objects.all()[:8])
            actor_ids = {row.actor_user_id for row in activity_rows if row.actor_user_id}
            org_ids = {row.organization_id for row in activity_rows if row.organization_id}
            actors = {
                str(u.id): u.get_full_name() for u in User.all_objects.filter(id__in=actor_ids)
            }
            orgs = {str(o.id): o.name for o in Organization.objects.filter(id__in=org_ids)}
            recent_activity = [
                {
                    "id": str(row.id),
                    "actor_name": actors.get(str(row.actor_user_id), "System"),
                    "organization_name": orgs.get(str(row.organization_id), ""),
                    "action": row.action,
                    "model": row.model,
                    "timestamp": row.timestamp,
                }
                for row in activity_rows
            ]

        return Response(
            {
                "total_organizations": total_orgs,
                "total_branches": total_branches,
                "active_users": active_users,
                "pending_verification": pending,
                "orgs_added_this_month": orgs_added_this_month,
                "branches_added_this_month": branches_added_this_month,
                "users_added_this_month": users_added_this_month,
                "organization_growth": [
                    {"month": row["month"].strftime("%Y-%m"), "count": row["count"]}
                    for row in growth
                ],
                "branches_by_facility_level": by_level,
                "recently_onboarded": recent,
                "recent_activity": recent_activity,
            }
        )


class OrgDashboardStatsView(APIView):
    """Stat cards on the Org Admin dashboard — bed occupancy, admissions
    today, outpatient/MHP volume, staff on duty, ward occupancy breakdown."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.client_registry.models import Patient
        from apps.ipd_ward.models import Admission, Ward
        from apps.mhp_program.models import PsychotherapySession

        organization = request.user.organization
        today = timezone.localdate()

        beds = Bed.objects.select_related("ward").filter(ward__organization=organization)
        total_beds = beds.count()
        occupied_beds = beds.filter(status="OCCUPIED").count()

        admissions_today = Admission.objects.filter(admitted_at__date=today).count()
        outpatient_today = Patient.objects.filter(
            created_at__date=today, patient_category="OUTPATIENT"
        ).count()
        mhp_sessions_today = PsychotherapySession.objects.filter(session_date__date=today).count()
        staff_on_duty = User.all_objects.filter(
            organization=organization, is_on_duty=True, is_active=True
        ).count()

        ward_breakdown = []
        for ward in Ward.objects.filter(organization=organization).order_by("name"):
            ward_beds = beds.filter(ward=ward)
            ward_breakdown.append(
                {
                    "id": str(ward.id),
                    "name": ward.name,
                    "occupied": ward_beds.filter(status="OCCUPIED").count(),
                    "total": ward_beds.count(),
                }
            )

        return Response(
            {
                "bed_occupancy_percent": (
                    round((occupied_beds / total_beds) * 100) if total_beds else 0
                ),
                "beds_occupied": occupied_beds,
                "beds_total": total_beds,
                "admissions_today": admissions_today,
                "outpatient_mhp_volume": outpatient_today + mhp_sessions_today,
                "staff_on_duty": staff_on_duty,
                "ward_occupancy": ward_breakdown,
            }
        )


# ── CITRAMAC subscription billing: usage, rates and statements (2026-11-26) ──


def _subscription_for(organization_id):
    subscription = (
        Subscription.all_objects.select_related("organization", "plan")
        .filter(organization_id=organization_id)
        .first()
    )
    if subscription is None:
        raise NotFound("This organisation has no subscription.")
    return subscription


class OrganizationSubscriptionBillingView(APIView):
    """
    Super Admin. GET: the organisation's live usage (branches, private rooms,
    shared rooms, unclassified rooms), its plan's rates, what a statement
    would be today, and its statements. POST: "Issue statement now" for the
    current period, refused when one already bills it (a correction is
    SubscriptionStatementSupersedeView). See apps.tenancy.subscription_billing.
    """

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request, pk):
        from .subscription_billing import billing_overview

        with platform_admin_context():
            return Response(billing_overview(_subscription_for(pk)))

    def post(self, request, pk):
        from .subscription_billing import billing_overview, issue_now

        with platform_admin_context():
            subscription = _subscription_for(pk)
            issue_now(subscription, request.user)
            return Response(billing_overview(subscription), status=status.HTTP_201_CREATED)


class SubscriptionStatementSupersedeView(APIView):
    """Super Admin: correct a statement — a new statement for the same period,
    counted now, with a reason. The original is never changed."""

    permission_classes = [IsPlatformSuperAdmin]

    def post(self, request, pk):
        from .models import SubscriptionStatement
        from .subscription_billing import billing_overview, supersede

        with platform_admin_context():
            statement = generics.get_object_or_404(SubscriptionStatement.all_objects, pk=pk)
            supersede(statement, request.user, request.data.get("reason"))
            subscription = _subscription_for(statement.organization_id)
            return Response(billing_overview(subscription), status=status.HTTP_201_CREATED)


class MySubscriptionBillingView(APIView):
    """Org Admin, read-only: their own organisation's usage, plan rates and
    statements. Nothing here can be changed by the organisation."""

    permission_classes = [IsOrgAdmin]

    def get(self, request):
        from .subscription_billing import billing_overview

        subscription = (
            Subscription.objects.select_related("organization", "plan")
            .filter(organization_id=request.user.organization_id)
            .first()
        )
        if subscription is None:
            return JsonResponse(None, safe=False)
        return Response(billing_overview(subscription))


class SubscriptionStatementPrintView(APIView):
    """
    A statement in the shared document layout (apps.documents.printing), on
    CITRAMAC's letterhead, not the organisation's: preview as HTML,
    `?output=pdf` to download. Super Admin, or the organisation's own Org
    Admin. Every preview and download is a VIEW audit entry.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.accounts.permissions import _has_org_admin_role
        from apps.documents import printing
        from apps.sysadmin_audit.audit import write_entry
        from apps.sysadmin_audit.models import AuditLogEntry

        from .models import SubscriptionStatement
        from .subscription_billing import statement_print_context

        user = request.user
        if user.is_superuser:
            with platform_admin_context():
                statement = generics.get_object_or_404(SubscriptionStatement.all_objects, pk=pk)
                context = statement_print_context(statement, user)
        else:
            if not (user.organization_id and _has_org_admin_role(user)):
                raise PermissionDenied("Only the Org Admin can open subscription statements.")
            statement = generics.get_object_or_404(
                SubscriptionStatement.all_objects, pk=pk, organization_id=user.organization_id
            )
            context = statement_print_context(statement, user)
        output = "PDF download" if printing.wants_pdf(request) else "preview"
        write_entry(
            statement,
            AuditLogEntry.ACTION_VIEW,
            {"document": "subscription_statement", "output": output},
        )
        html = printing.render("documents/print/subscription_statement.html", context)
        return printing.respond(request, html, statement.reference)
