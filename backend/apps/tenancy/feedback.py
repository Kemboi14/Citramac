"""
Platform feedback (owner request 2026-12-02). Any staff member of an
organisation gives feedback on using CITRAMAC; Super Admin reads every
organisation's in one table. See tenancy.PlatformFeedback.

Who gave it is the signed-in account. Organisation and branch come from the
request (the working branch, else the person's primary branch), never from
the browser. Rows are never edited or deleted.
"""

import uuid

from django.db.models import Q
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformSuperAdmin

from .context import get_active_branch_id, platform_admin_context
from .models import Branch, PlatformFeedback

MAX_YEARS = 70
PAGE_SIZE = 50


class FeedbackSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default="")

    class Meta:
        model = PlatformFeedback
        fields = [
            "id",
            "created_at",
            "name",
            "role_designation",
            "years_of_practice",
            "rating",
            "works_well",
            "needs_improvement",
            "follow_up",
            "organization_name",
            "branch_name",
        ]
        read_only_fields = ["id", "created_at", "name", "organization_name", "branch_name"]

    def validate_role_designation(self, value):
        value = (value or "").strip()
        if not value:
            raise ValidationError("Say what your role or designation is.")
        return value

    def validate_years_of_practice(self, value):
        if value is None or value > MAX_YEARS:
            raise ValidationError(f"Enter your years of practice (0 to {MAX_YEARS}).")
        return value

    def validate_rating(self, value):
        if value is None or not 1 <= value <= 5:
            raise ValidationError("Choose a rating from 1 to 5 stars.")
        return value

    def validate(self, attrs):
        if "rating" not in attrs:
            raise ValidationError({"rating": "Choose a rating from 1 to 5 stars."})
        for key in ("works_well", "needs_improvement", "follow_up"):
            attrs[key] = (attrs.get(key) or "").strip()
        if not any(attrs[key] for key in ("works_well", "needs_improvement", "follow_up")):
            raise ValidationError(
                {"works_well": "Write something in at least one of the three feedback boxes."}
            )
        return attrs


def _role_names(user):
    return ", ".join(sorted(role.name for role in user.roles.all()))


def _branch_for(user):
    active = get_active_branch_id()
    if active:
        branch = Branch.objects.filter(pk=uuid.UUID(str(active))).first()
        if branch is not None:
            return branch
    return user.primary_branch


class MyFeedbackView(APIView):
    """GET: what the form starts with (name, suggested role).
    POST: give feedback. Staff of an organisation only (Super Admin is the
    reader, not a giver)."""

    permission_classes = [IsAuthenticated]

    def _require_staff(self, request):
        if not request.user.organization_id:
            raise PermissionDenied("Feedback is given by an organisation's staff.")

    def get(self, request):
        self._require_staff(request)
        return Response(
            {
                "name": request.user.get_full_name(),
                "suggested_role": _role_names(request.user),
            }
        )

    def post(self, request):
        self._require_staff(request)
        serializer = FeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        feedback = serializer.save(
            organization_id=request.user.organization_id,
            branch=_branch_for(request.user),
            submitted_by=request.user,
            name=request.user.get_full_name(),
        )
        return Response(FeedbackSerializer(feedback).data, status=status.HTTP_201_CREATED)


class FeedbackListSerializer(serializers.ModelSerializer):
    """The list shows who, where, when and the rating; the feedback itself is
    read on its own page (PlatformFeedbackDetailView)."""

    organization_name = serializers.CharField(source="organization.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default="")

    class Meta:
        model = PlatformFeedback
        fields = ["id", "created_at", "name", "rating", "organization_name", "branch_name"]


class PlatformFeedbackDetailView(APIView):
    """Super Admin: one piece of feedback in full."""

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request, pk):
        with platform_admin_context():
            entry = (
                PlatformFeedback.all_objects.select_related("organization", "branch")
                .filter(pk=pk)
                .first()
            )
            if entry is None:
                raise NotFound("This feedback was not found.")
            return Response(FeedbackSerializer(entry).data)


class PlatformFeedbackListView(APIView):
    """Super Admin: every organisation's feedback, newest first. Filters:
    `organization`, `branch`, `q` (searches name, role and the feedback);
    `page` of 50."""

    permission_classes = [IsPlatformSuperAdmin]

    def get(self, request):
        with platform_admin_context():
            rows = PlatformFeedback.all_objects.select_related("organization", "branch")
            organization = request.query_params.get("organization")
            branch = request.query_params.get("branch")
            q = (request.query_params.get("q") or "").strip()
            try:
                if organization:
                    rows = rows.filter(organization_id=uuid.UUID(organization))
                if branch:
                    rows = rows.filter(branch_id=uuid.UUID(branch))
            except ValueError as exc:
                raise ValidationError("Unknown organisation or branch.") from exc
            if q:
                rows = rows.filter(
                    Q(name__icontains=q)
                    | Q(role_designation__icontains=q)
                    | Q(works_well__icontains=q)
                    | Q(needs_improvement__icontains=q)
                    | Q(follow_up__icontains=q)
                )
            rows = rows.order_by("-created_at")
            total = rows.count()
            try:
                page = max(int(request.query_params.get("page", 1)), 1)
            except ValueError:
                page = 1
            start = (page - 1) * PAGE_SIZE
            results = FeedbackListSerializer(rows[start : start + PAGE_SIZE], many=True).data

            organizations = {}
            for row in PlatformFeedback.all_objects.select_related("organization", "branch"):
                org = organizations.setdefault(
                    str(row.organization_id),
                    {"id": str(row.organization_id), "name": row.organization.name, "branches": {}},
                )
                if row.branch_id:
                    org["branches"][str(row.branch_id)] = row.branch.name
        return Response(
            {
                "count": total,
                "page": page,
                "page_size": PAGE_SIZE,
                "results": results,
                "organizations": sorted(
                    (
                        {
                            "id": org["id"],
                            "name": org["name"],
                            "branches": sorted(
                                ({"id": k, "name": v} for k, v in org["branches"].items()),
                                key=lambda b: b["name"],
                            ),
                        }
                        for org in organizations.values()
                    ),
                    key=lambda o: o["name"],
                ),
            }
        )
