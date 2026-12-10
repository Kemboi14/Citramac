from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from apps.security.models import SecurityPolicy
from apps.tenancy.models import Branch, Department, Organization

from .access import branches_for, is_org_admin_role, set_assignments, visible_branch_ids
from .models import ActivationInvite, Permission, Role, User


class IdentifySerializer(serializers.Serializer):
    activation_token = serializers.CharField()
    name = serializers.CharField()


class ConfirmEmailSerializer(serializers.Serializer):
    activation_token = serializers.CharField()
    email = serializers.EmailField()


class ResendOtpSerializer(serializers.Serializer):
    otp_token = serializers.CharField()
    # Lets the tenant-branded MFA screen (docs/14-TENANT-BRANDED-LOGIN-UX.md)
    # switch delivery channel before resending, e.g. user picks "Email"
    # after the default SMS send. Ignored for non-login OTP purposes.
    channel = serializers.ChoiceField(choices=["EMAIL", "SMS"], required=False)


class VerifyOtpSerializer(serializers.Serializer):
    otp_token = serializers.CharField()
    otp = serializers.RegexField(r"^\d{6}$")


class TenantDiscoverySerializer(serializers.Serializer):
    email = serializers.EmailField()


class SetPasswordSerializer(serializers.Serializer):
    # Deliberately no field-level validate_password() here: the real
    # validate_password() call (SetPasswordView) needs the resolved User
    # (from the password_setup_token) for the reuse-history check in
    # SecurityPolicyPasswordValidator, which isn't known yet at this
    # serializer's field-validation stage.
    password_setup_token = serializers.CharField()
    password = serializers.CharField()


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField()
    # "Remember me" (docs/14-TENANT-BRANDED-LOGIN-UX.md) — only controls
    # whether the refresh-token cookie persists across browser restarts, not
    # the token's own lifetime (SIMPLE_JWT.REFRESH_TOKEN_LIFETIME).
    remember = serializers.BooleanField(required=False, default=False)
    # True whenever TenantDiscoveryStep resolved a platform-staff email
    # (`{"tenant": null}`) rather than a real organization — see
    # TenantDiscoveryView's docstring. LoginView rejects this unless the
    # account genuinely has organization=None — see LoginView.post.
    no_organization = serializers.BooleanField(required=False, default=False)


class LoginVerifyOtpSerializer(serializers.Serializer):
    otp_token = serializers.CharField()
    otp = serializers.RegexField(r"^\d{6}$")


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField(required=False)


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(required=False)


# ─────────────────────────────────────────────────────────────────────────
# Governance: Roles & Permissions, Staff / MHP Team rosters
# (citramac_SUPER-ADMIN.html "Global Roles & Permissions" + "Platform Staff",
# citramac_ORG-admin.html "Roles & Permissions" + "Staff / MHP Team").
# ─────────────────────────────────────────────────────────────────────────


class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ["id", "codename", "label", "description", "module", "module_label", "scope"]

    module_label = serializers.SerializerMethodField()

    def get_module_label(self, obj):
        from .catalogue import MODULES

        return MODULES.get(obj.module, obj.module)


class RoleSerializer(serializers.ModelSerializer):
    """
    A platform-team role or one organisation's role (apps.accounts.catalogue,
    "Roles"). `holder_count` is the number of people holding it; `kind` is how
    the screens group it: "built_in" (locked administrator role), "standard"
    (the organisation's copy of a standard role) or "custom".
    """

    permissions = serializers.PrimaryKeyRelatedField(
        queryset=Permission.objects.all(), many=True, required=False
    )
    user_count = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    is_locked = serializers.BooleanField(read_only=True)
    kind = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = [
            "id",
            "name",
            "organization",
            "organization_name",
            "scope",
            "system_key",
            "kind",
            "is_locked",
            "is_active",
            "description",
            "permissions",
            "user_count",
        ]
        read_only_fields = ["organization", "scope", "system_key", "is_active"]

    def get_user_count(self, obj):
        count = getattr(obj, "user_count", None)
        return count if count is not None else obj.users.count()

    def get_kind(self, obj):
        if obj.is_locked:
            return "built_in"
        return "standard" if obj.system_key else "custom"

    def _owner(self):
        """(organization_id, is_platform) the role being written belongs to."""
        if self.instance is not None:
            return self.instance.organization_id, self.instance.scope == Role.SCOPE_PLATFORM
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and user.is_superuser:
            return None, True
        return getattr(user, "organization_id", None), False

    def validate_name(self, value):
        from .roles import name_problem

        if self.instance is not None and self.instance.is_locked:
            if value.strip() != self.instance.name:
                raise serializers.ValidationError(
                    f"{self.instance.name} is a built-in role; its name can't be changed."
                )
            return self.instance.name
        organization_id, _ = self._owner()
        problem = name_problem(value, organization_id, getattr(self.instance, "pk", None))
        if problem:
            raise serializers.ValidationError(problem)
        return value.strip()

    def validate_permissions(self, value):
        """
        Platform-team roles take platform permissions only; organisation roles
        organisation permissions only. Nobody edits a locked role's access.
        """
        if self.instance is not None and self.instance.is_locked:
            raise serializers.ValidationError(
                f"{self.instance.name} is a built-in role; its access is fixed."
            )
        _, is_platform = self._owner()
        wanted = "PLATFORM" if is_platform else "ORG"
        wrong = sorted(p.label or p.codename for p in value if p.scope != wanted)
        if wrong:
            kind = "an organisation" if is_platform else "a platform-team"
            raise serializers.ValidationError(
                f"These are {kind} permissions and can't be given to this role: "
                + ", ".join(wrong)
                + "."
            )
        return value


class RoleAssignmentSerializer(serializers.Serializer):
    """One (role, branch) pair; branch null = every branch of the organization."""

    id = serializers.UUIDField(read_only=True)
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    role_name = serializers.CharField(source="role.name", read_only=True)
    # all_objects: see StaffSerializer.branch_access below.
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.all_objects.all(), required=False, allow_null=True
    )
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)


def validate_assignments(assignments, organization):
    """
    Every role must be one of this organisation's own active roles (a standard
    definition's id stands for the organisation's copy of it), every branch one
    of its active branches. Returns [(Role, Branch|None)].
    """
    from .roles import own_role

    if not assignments:
        raise serializers.ValidationError(
            {"assignments": "Give the staff member at least one role."}
        )
    pairs = []
    for item in assignments:
        role, branch = item["role"], item.get("branch")
        if role.scope == Role.SCOPE_ORG_TEMPLATE:
            role = own_role(organization, role)
        if (
            role is None
            or role.scope != Role.SCOPE_ORG_TEMPLATE
            or role.organization_id != organization.id
        ):
            name = getattr(item["role"], "name", "This role")
            raise serializers.ValidationError(
                {"assignments": f"“{name}” isn't one of this organisation's roles."}
            )
        if not role.is_active:
            raise serializers.ValidationError(
                {"assignments": f"“{role.name}” has been retired and can't be given to anyone."}
            )
        if branch is not None and branch.organization_id != organization.id:
            raise serializers.ValidationError(
                {"assignments": "One or more branches do not belong to this organization."}
            )
        if branch is not None and not branch.is_active:
            raise serializers.ValidationError(
                {"assignments": f"{branch.name} is no longer active."}
            )
        pairs.append((role, branch))
    return pairs


def _covers_branch(pairs, branch):
    """Whether these assignments let the holder work at `branch`."""
    return any(b is None or b.id == branch.id or is_org_admin_role(r) for r, b in pairs)


class StaffDirectorySerializer(serializers.ModelSerializer):
    """The roster as other staff see it: who someone is, not how to reach them
    or the state of their account (those are the Org Admin's)."""

    role_names = serializers.SerializerMethodField()
    primary_branch_name = serializers.CharField(
        source="primary_branch.name", read_only=True, default=""
    )

    class Meta:
        model = User
        fields = ["id", "first_name", "last_name", "role_names", "primary_branch_name"]
        read_only_fields = fields

    def get_role_names(self, obj):
        return sorted({role.name for role in obj.roles.all()})


class StaffSerializer(serializers.ModelSerializer):
    # Roles and branches are changed only through `assignments` — the union
    # fields are read-only so no PATCH can grant a role around its checks.
    roles = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    assignments = RoleAssignmentSerializer(many=True, required=False, source="role_assignments")
    role_names = serializers.SerializerMethodField()
    # `Branch.objects`/`Department.objects` are TenantScopedManager-backed —
    # `.all()` bakes in whatever ambient tenant context is active at the
    # moment it's called. For an explicit class-body field declaration
    # like this one, that's Django *startup* (module import), with no
    # tenant context at all — `.all()` would return `.none()` forever,
    # rejecting every real branch/department id on every real request.
    # `all_objects` (the unscoped manager) sidesteps that; validate() below
    # is what actually enforces "must belong to this org" instead.
    branch_access = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    primary_branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.all_objects.all(), required=False, allow_null=True
    )
    primary_branch_name = serializers.CharField(source="primary_branch.name", read_only=True)
    department = serializers.PrimaryKeyRelatedField(
        queryset=Department.all_objects.all(), required=False, allow_null=True
    )
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    organization = serializers.PrimaryKeyRelatedField(read_only=True)
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    is_locked = serializers.SerializerMethodField()
    access_status = serializers.SerializerMethodField()
    nacada_status = serializers.SerializerMethodField()
    invite_email = serializers.SerializerMethodField()
    professional_profile = serializers.SerializerMethodField()
    awaiting_activation = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "staff_id",
            "first_name",
            "last_name",
            "email",
            "phone",
            "avatar",
            "roles",
            "role_names",
            "assignments",
            "organization",
            "organization_name",
            "primary_branch",
            "primary_branch_name",
            "department",
            "department_name",
            "branch_access",
            "is_active",
            "is_superuser",
            "is_on_duty",
            "last_login",
            "is_locked",
            "access_starts_at",
            "access_ends_at",
            "access_status",
            "nacada_status",
            "invite_email",
            "professional_profile",
            "awaiting_activation",
        ]
        # `avatar` is read-only here — it's self-service only (MyProfileView),
        # never set by an Org/Platform Admin on someone else's behalf; this
        # roster view just displays whatever the staff member has set.
        read_only_fields = ["last_login", "avatar", "is_superuser"]

    def get_role_names(self, obj):
        return [role.name for role in obj.roles.all()]

    def get_is_locked(self, obj):
        """
        Whether this account is currently in the LoginView lockout window —
        same cache key LoginView (auth_views.py) and the unlock actions
        (views.py) build, so this reflects real lockout state, not a
        separate/derived signal.
        """
        lockout_key = f"login-lockout:{obj.email.strip().casefold()}"
        max_attempts = SecurityPolicy.get_solo().max_failed_login_attempts
        return cache.get(lockout_key, 0) >= max_attempts

    def get_awaiting_activation(self, obj):
        """Inactive with an invitation not yet accepted — a new account, or one
        whose email was changed. Only accepting it (which proves the address)
        makes the account active; an admin cannot simply switch it back on."""
        return _awaiting_activation(obj)

    def get_invite_email(self, obj):
        """
        For someone who has never signed in: what happened to their latest
        activation email — PENDING, SENT, FAILED or NOT_CONFIGURED, from the
        outbox row itself, so the roster never claims an invite went when
        it did not. None once they have signed in, or for an invite queued
        before invites went through the outbox.
        """
        if obj.is_active or (obj.last_login is not None and not _awaiting_activation(obj)):
            return None
        from apps.notifications.dispatch import latest_invite_delivery

        delivery = latest_invite_delivery(obj)
        if delivery is None:
            return None
        return {"status": delivery.status, "queued_at": delivery.created_at}

    def get_access_status(self, obj):
        """
        None when this account has no time-bound restriction at all (the
        common case) — "not_started"/"active"/"expired" otherwise, driving
        the roster's status badge without duplicating
        User.is_within_access_window's window logic here.
        """
        if not obj.access_starts_at and not obj.access_ends_at:
            return None
        now = timezone.now()
        if obj.access_starts_at and now < obj.access_starts_at:
            return "not_started"
        if obj.access_ends_at and now >= obj.access_ends_at:
            return "expired"
        return "active"

    def validate_email(self, value):
        value = value.strip()
        others = User.all_objects.filter(email__iexact=value)
        if self.instance is not None:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def _email_changes(self, attrs):
        return (
            self.instance is not None
            and "email" in attrs
            and attrs["email"].casefold() != self.instance.email.casefold()
        )

    def validate(self, attrs):
        request = self.context.get("request")
        if self._email_changes(attrs):
            if request is not None and request.user.pk == self.instance.pk:
                raise serializers.ValidationError(
                    {"email": "You can't change your own email here. Ask another administrator."}
                )
            # The new address must be proved by accepting the invitation.
            attrs.pop("is_active", None)
        elif attrs.get("is_active") and self.instance is not None:
            if not self.instance.is_active and _awaiting_activation(self.instance):
                raise serializers.ValidationError(
                    {
                        "is_active": (
                            "This person must accept the invitation sent to their email "
                            "before the account can be used."
                        )
                    }
                )
        organization = self.instance.organization if self.instance else None
        if organization is not None:
            for field_name in ("primary_branch", "department"):
                value = attrs.get(field_name)
                if value is not None and value.organization_id != organization.id:
                    raise serializers.ValidationError(
                        {field_name: "Does not belong to this staff member's organization."}
                    )
                if value is not None and not value.is_active:
                    label = "branch" if field_name == "primary_branch" else "department"
                    raise serializers.ValidationError(
                        {field_name: f"This {label} is no longer active."}
                    )
            if "role_assignments" in attrs:
                attrs["role_assignments"] = validate_assignments(
                    attrs["role_assignments"], organization
                )
            pairs = attrs.get("role_assignments") or [
                (a.role, a.branch) for a in self.instance.role_assignments.all()
            ]
            primary = attrs.get("primary_branch", self.instance.primary_branch)
            if primary is not None and pairs and not _covers_branch(pairs, primary):
                raise serializers.ValidationError(
                    {"primary_branch": "The primary branch must be one this person is assigned to."}
                )

        starts = attrs.get("access_starts_at", getattr(self.instance, "access_starts_at", None))
        ends = attrs.get("access_ends_at", getattr(self.instance, "access_ends_at", None))
        if starts and ends and ends <= starts:
            raise serializers.ValidationError(
                {"access_ends_at": "Must be after the access start date."}
            )
        if attrs.get("is_active") and ends and ends <= timezone.now():
            raise serializers.ValidationError(
                {
                    "is_active": (
                        "Cannot activate — this account's access end date is in the past. "
                        "Update or clear it first."
                    )
                }
            )
        return attrs

    def get_nacada_status(self, obj):
        credential = getattr(obj, "practitioner_credential", None)
        return credential.nacada_status if credential else None

    def get_professional_profile(self, obj):
        """Status of the staff member's professional profile (practitioner_profile.summary)."""
        from .practitioner_profile import summary

        if not obj.organization_id:
            return None
        return summary(obj)

    def update(self, instance, validated_data):
        email_changed = self._email_changes(validated_data)
        pairs = validated_data.pop("role_assignments", None)
        request = self.context.get("request")
        with transaction.atomic():
            instance = super().update(instance, validated_data)
            if pairs is not None:
                set_assignments(instance, pairs, created_by=getattr(request, "user", None))
            if email_changed:
                _require_activation_at_new_email(instance, getattr(request, "user", None))
        return instance


def _awaiting_activation(user):
    if user.is_active:
        return False
    from apps.tenancy.context import platform_admin_context

    with platform_admin_context():
        return ActivationInvite.objects.filter(user=user, used_at__isnull=True).exists()


def _require_activation_at_new_email(user, changed_by):
    """
    After an admin changes someone's email: sign them out everywhere and send
    an invitation to the new address. The account stays inactive until they
    accept it, which confirms the address with a code and sets a new password
    (auth_views activation flow). An inactive account is refused on every
    request, so open sessions end at once; outstanding refresh tokens are
    blacklisted as well.
    """
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

    from apps.notifications.dispatch import queue_activation_invite
    from apps.sysadmin_audit.audit import write_entry
    from apps.sysadmin_audit.models import AuditLogEntry
    from apps.tenancy.context import platform_admin_context

    from .views import INVITE_TTL_DAYS

    user.is_active = False
    user.is_on_duty = False
    user.save(update_fields=["is_active", "is_on_duty"])
    with platform_admin_context():
        for token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=token)
        ActivationInvite.objects.filter(user=user, used_at__isnull=True).update(
            used_at=timezone.now()
        )
        invite = ActivationInvite.objects.create(
            organization=user.organization,
            user=user,
            created_by=changed_by,
            expires_at=timezone.now() + timezone.timedelta(days=INVITE_TTL_DAYS),
        )
        queue_activation_invite(invite)
    write_entry(
        user,
        AuditLogEntry.ACTION_UPDATE,
        {"email": "changed", "signed_out": True, "activation_invite": "sent to new email"},
    )


class MyProfileSerializer(serializers.ModelSerializer):
    """
    Self-service "My Profile" — every authenticated user, any role, any
    portal (Super Admin/Org Admin/Clinical Workspace), can view/update
    their own name, phone and avatar. Deliberately excludes
    roles/branch_access/is_active/staff_id/organization — those stay
    governance-only, edited via StaffSerializer/PlatformStaffViewSet by an
    admin, never by the user themself.
    """

    role_names = serializers.SerializerMethodField()
    # Permission codenames held at the working branch — the clinical sidebar hides
    # menus a person can't use (the server checks every action regardless).
    permissions = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    # Read-only "where am I" context for the topbar organisation · branch
    # pill (frontend/src/shells/OrgBranchPill.tsx). Served here rather than
    # from /platform/branches/ because that list is admin-only, and every
    # clinician needs to see their own branch names.
    primary_branch = serializers.SerializerMethodField()
    branches = serializers.SerializerMethodField()
    all_branches = serializers.SerializerMethodField()
    department_name = serializers.CharField(source="department.name", read_only=True, default=None)
    # What is still outstanding on the person's professional profile — drives
    # the app-wide "complete your profile" banner.
    professional_profile = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "first_name",
            "last_name",
            "email",
            "phone",
            "avatar",
            "professional_profile",
            "role_names",
            "permissions",
            "organization_id",
            "organization_name",
            "primary_branch",
            "branches",
            "all_branches",
            "department_name",
        ]
        read_only_fields = ["email", "organization_id"]

    def get_professional_profile(self, obj):
        from .practitioner_profile import summary

        if not obj.organization_id or obj.is_superuser:
            return None
        return summary(obj)

    def get_permissions(self, obj):
        from apps.tenancy.context import platform_admin_context

        from .access import active_roles

        if not obj.organization_id or obj.is_superuser:
            return []
        with platform_admin_context():
            return sorted(
                set(active_roles(obj).values_list("permissions__codename", flat=True)) - {None}
            )

    def get_role_names(self, obj):
        return [role.name for role in obj.roles.all()]

    def get_primary_branch(self, obj):
        branch = obj.primary_branch
        if branch is None or not branch.is_active:
            return None
        return {"id": str(branch.id), "name": branch.name}

    def get_branches(self, obj):
        """Every active branch this person works at — all of them for an org-wide account."""
        if not obj.organization_id:
            return []
        return [
            {
                "id": str(branch.id),
                "name": branch.name,
                "is_primary": branch.id == obj.primary_branch_id,
                "roles": sorted(
                    a.role.name
                    for a in obj.role_assignments.all()
                    if a.branch_id in (None, branch.id) or is_org_admin_role(a.role)
                ),
            }
            for branch in branches_for(obj)
        ]

    def get_all_branches(self, obj):
        """True when this person may work across every branch at once (Org Admin, org-wide role)."""
        return bool(obj.organization_id) and visible_branch_ids(obj) is None

    def validate_avatar(self, value):
        if value and value.size > settings.AVATAR_MAX_SIZE_BYTES:
            max_mb = settings.AVATAR_MAX_SIZE_BYTES // (1024 * 1024)
            raise serializers.ValidationError(f"Profile picture must be {max_mb}MB or smaller.")
        return value


class SuperAdminInviteSerializer(serializers.Serializer):
    """Invites a second Super Admin (PlatformStaffViewSet._invite_super_admin).
    No role — Super Admin is the account itself — but a reason, always."""

    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    reason = serializers.CharField(max_length=500, trim_whitespace=True)
    access_ends_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_email(self, value):
        if User.all_objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate_access_ends_at(self, value):
        if value is not None and value <= timezone.now():
            raise serializers.ValidationError("Must be in the future.")
        return value


class StaffInviteSerializer(serializers.Serializer):
    """Provisions an inactive User + ActivationInvite — mirrors the Org
    Admin invite flow used during Organization onboarding.

    `organization` is only meaningful when a Super Admin is the caller
    (StaffViewSet.create): an Org Admin's staff always land in their own
    org regardless of what's submitted here — see StaffViewSet.create.
    """

    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    staff_id = serializers.CharField(max_length=64, required=False, allow_blank=True)
    # Either `assignments` (one or more role-at-branch pairs) or the single
    # `role`, which is then held at `primary_branch` (or org-wide without one).
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all(), required=False)
    assignments = RoleAssignmentSerializer(many=True, required=False)
    # `all_objects`, not `objects` — see StaffSerializer's identical fields
    # for why a TenantScopedManager-backed `.objects.all()` here would bake
    # in an empty queryset forever. `organization` isn't resolved yet at
    # this point (StaffViewSet.create resolves it after validation, from
    # either the caller's own org or a superuser's payload), so the
    # "must belong to this org" check happens in
    # StaffViewSet._create_staff instead of here.
    primary_branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.all_objects.all(), required=False, allow_null=True
    )
    department = serializers.PrimaryKeyRelatedField(
        queryset=Department.all_objects.all(), required=False, allow_null=True
    )
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(), required=False, allow_null=True
    )
    access_starts_at = serializers.DateTimeField(required=False, allow_null=True)
    access_ends_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_email(self, value):
        if User.all_objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate(self, attrs):
        starts = attrs.get("access_starts_at")
        ends = attrs.get("access_ends_at")
        if starts and ends and ends <= starts:
            raise serializers.ValidationError(
                {"access_ends_at": "Must be after the access start date."}
            )
        if not attrs.get("assignments"):
            if not attrs.get("role"):
                raise serializers.ValidationError({"assignments": "Give the staff member a role."})
            attrs["assignments"] = [{"role": attrs["role"], "branch": attrs.get("primary_branch")}]
        return attrs
