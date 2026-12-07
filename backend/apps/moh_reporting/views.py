"""
MOH reporting API (guide.md 2026-12-04).

- GET  moh/settings/                        branches, facility metadata, what the user may do
- GET  moh/registers/204/?month=&branch=&group=A|B|unknown   the outpatient register
- GET  moh/registers/204/print/?…           Preview / `?output=pdf`
- POST moh/attendance/                      record new / revisit on a visit
- GET  moh/registers/240/?month=&branch=    the laboratory register (+ print/)
- moh/summaries/                             MOH 705A / 705B snapshots: list, compile,
                                             validate, submit, print, fhir

Holders of reports.moh.compile and the Org Admin, for their own branches. Every
register opening is a VIEW audit entry (EXPORT for a PDF); summaries are audited
on compile, each status change, every print and every FHIR read.
"""

import calendar
from datetime import date

from django.db import transaction
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.access import branches_for, has_permission, is_org_admin
from apps.care_pathway import facility_time
from apps.care_pathway.services import user_display
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import get_active_branch_id

from . import fhir, moh705, registers
from . import visits as visit_rules
from .models import MohSummaryReport

PERMISSION = "reports.moh.compile"
REGISTER_AUDIT_MODEL = {"204": "moh_reporting.register204", "240": "moh_reporting.register240"}
GROUPS = {
    "A": visit_rules.UNDER_FIVE,
    "B": visit_rules.FIVE_AND_OVER,
    "unknown": visit_rules.AGE_UNKNOWN,
}


def may_report(user):
    return is_org_admin(user) or has_permission(user, PERMISSION)


def _require(user):
    if not may_report(user):
        raise PermissionDenied(
            "MOH reports are for the health records officer (Keep MOH registers and reports) "
            "and the Org Admin."
        )


def _month(value):
    """'YYYY-MM' → (first day, last day) of that calendar month. The month must
    have ended: a monthly register or summary for a month still running is
    incomplete."""
    try:
        year, month = (int(part) for part in str(value).split("-"))
        start = date(year, month, 1)
    except (TypeError, ValueError):
        raise ValidationError({"month": "Choose a month (YYYY-MM)."}) from None
    end = start.replace(day=calendar.monthrange(year, month)[1])
    if end >= facility_time.local_date():
        raise ValidationError({"month": "Choose a month that has ended."})
    return start, end


def _branch(user, wanted):
    allowed = branches_for(user)
    if wanted:
        branch = allowed.filter(pk=wanted).first()
        if branch is None:
            raise ValidationError({"branch": "Choose one of your branches."})
        return branch
    active = get_active_branch_id()
    branch = allowed.filter(pk=active).first() if active else None
    if branch is None and allowed.count() == 1:
        branch = allowed.first()
    if branch is None:
        raise ValidationError({"branch": "Choose the branch (facility) to report for."})
    return branch


def _facility(branch):
    return {
        "branch_id": str(branch.id),
        "branch_name": branch.name,
        "mfl_code": branch.mfl_code,
        "khis_org_unit_uid": branch.khis_org_unit_uid,
        "county": branch.county,
        "sub_county": branch.sub_county,
        "ward": branch.admin_ward,
        "facility_level": branch.get_facility_level_display(),
    }


def _missing_facility(branch):
    missing = []
    if not branch.mfl_code:
        missing.append("MFL code")
    if not branch.khis_org_unit_uid:
        missing.append("KHIS organisation unit UID")
    if not branch.county:
        missing.append("county")
    if not branch.sub_county:
        missing.append("sub-county")
    if not branch.admin_ward:
        missing.append("ward")
    return missing


class SettingsView(APIView):
    def get(self, request):
        _require(request.user)
        working = get_active_branch_id()
        return Response(
            {
                "branches": [
                    {**_facility(b), "missing": _missing_facility(b)}
                    for b in branches_for(request.user).order_by("name")
                ],
                "working_branch": str(working) if working else None,
            }
        )


# ── Registers ─────────────────────────────────────────────────────────────


def _register(request, form, output):
    _require(request.user)
    start, end = _month(request.query_params.get("month"))
    branch = _branch(request.user, request.query_params.get("branch"))
    if form == "204":
        key = request.query_params.get("group") or "B"
        if key not in GROUPS:
            raise ValidationError({"group": "Choose A (under 5), B (5 and over) or unknown."})
        rows = registers.register_204(branch, start, end, GROUPS[key])
        title = registers.GROUP_TITLES[GROUPS[key]]
    else:
        key = None
        rows = registers.register_240(branch, start, end)
        title = "MOH 240 — Laboratory register"
    write_event(
        request.user.organization_id,
        AuditLogEntry.ACTION_EXPORT if output == "PDF download" else AuditLogEntry.ACTION_VIEW,
        REGISTER_AUDIT_MODEL[form],
        branch.id,
        {
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "group": key,
            "rows": len(rows),
            "output": output,
        },
    )
    return {
        "form": form,
        "group": key,
        "title": title,
        "organization_name": request.user.organization.name,
        **_facility(branch),
        "missing_facility": _missing_facility(branch),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "rows": rows,
    }, branch


class RegisterView(APIView):
    form = "204"

    def get(self, request):
        data, _ = _register(request, self.form, "screen")
        return Response(data)


class RegisterPrintView(APIView):
    """The register in the shared document layout, landscape. Preview or PDF only:
    it names clients, so there is no spreadsheet."""

    form = "204"

    def get(self, request):
        from apps.documents import printing

        output = "PDF download" if printing.wants_pdf(request) else "preview"
        data, branch = _register(request, self.form, output)
        context = {
            "title": data["title"],
            "letterhead": printing.letterhead(request.user.organization, branch),
            "meta": [
                ("MFL code", data["mfl_code"] or "—"),
                ("Period", f"{data['period_start']} to {data['period_end']}"),
            ],
            "data": data,
            "printed_by": user_display(request.user),
        }
        html = printing.render(f"documents/print/moh_register_{self.form}.html", context)
        filename = printing.safe_filename(
            f"moh-{self.form}{data['group'] or ''}", data["branch_name"], data["period_end"]
        )
        return printing.respond(request, html, filename)


class AttendanceSerializer(serializers.Serializer):
    patient = serializers.UUIDField()
    date = serializers.DateField()
    branch = serializers.UUIDField(required=False)
    attendance = serializers.ChoiceField(choices=["NEW", "REVISIT"])


class AttendanceView(APIView):
    """Record new / revisit on one outpatient visit (MOH 204)."""

    def post(self, request):
        _require(request.user)
        body = AttendanceSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        branch = _branch(request.user, data.get("branch"))
        with transaction.atomic():
            visit = visit_rules.find_visit(branch, data["patient"], data["date"])
            if visit is None:
                raise ValidationError(
                    {"patient": "There is no outpatient visit for this client on that day here."}
                )
            visit_rules.record_attendance(visit, data["attendance"], request.user)
        return Response({"attendance": data["attendance"]})


# ── MOH 705 summaries ────────────────────────────────────────────────────


class SummarySerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    compiled_by_name = serializers.SerializerMethodField()
    validated_by_name = serializers.SerializerMethodField()
    submitted_by_name = serializers.SerializerMethodField()
    superseded_by_id = serializers.SerializerMethodField()
    report_title = serializers.CharField(source="get_report_code_display", read_only=True)

    class Meta:
        model = MohSummaryReport
        fields = [
            "id",
            "branch",
            "branch_name",
            "report_code",
            "report_title",
            "period_start",
            "period_end",
            "definition",
            "summary_data",
            "status",
            "compiled_by_name",
            "compiled_at",
            "validated_by_name",
            "validated_at",
            "submitted_by_name",
            "submitted_at",
            "submitted_on",
            "submission_note",
            "supersedes",
            "superseded_by_id",
            "amendment_reason",
        ]
        read_only_fields = fields

    def get_compiled_by_name(self, obj):
        return user_display(obj.compiled_by)

    def get_validated_by_name(self, obj):
        return user_display(obj.validated_by)

    def get_submitted_by_name(self, obj):
        return user_display(obj.submitted_by)

    def get_superseded_by_id(self, obj):
        replacement = getattr(obj, "superseded_by", None)
        return str(replacement.id) if replacement else None


class CompileSerializer(serializers.Serializer):
    report_code = serializers.ChoiceField(choices=[c for c, _ in MohSummaryReport.CODE_CHOICES])
    month = serializers.CharField()
    branch = serializers.UUIDField(required=False)
    amendment_reason = serializers.CharField(required=False, allow_blank=True, max_length=500)


class SubmitSerializer(serializers.Serializer):
    submitted_on = serializers.DateField()
    submission_note = serializers.CharField(required=False, allow_blank=True, max_length=255)


AUDIT_ACTIONS = {"compiled": AuditLogEntry.ACTION_CREATE, "view": AuditLogEntry.ACTION_VIEW}


def _audit(report, action_name, **extra):
    write_event(
        report.organization_id,
        AUDIT_ACTIONS.get(action_name, AuditLogEntry.ACTION_UPDATE),
        "moh_reporting.mohsummaryreport",
        report.pk,
        {"action": action_name, "report_code": report.report_code, **extra},
    )


class SummaryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """A summary is compiled, validated and marked submitted, never edited or
    deleted. Compiling again for the same branch, form and month supersedes the
    current one (an amendment, with a reason, once it was submitted)."""

    serializer_class = SummarySerializer

    def get_queryset(self):
        _require(self.request.user)
        queryset = MohSummaryReport.objects.select_related(
            "branch", "compiled_by", "validated_by", "submitted_by", "superseded_by"
        ).filter(branch__in=branches_for(self.request.user))
        branch = self.request.query_params.get("branch")
        if branch:
            queryset = queryset.filter(branch_id=branch)
        return queryset

    def retrieve(self, request, *args, **kwargs):
        report = self.get_object()
        data = self.get_serializer(report).data
        # Corrections made since compiling are never blocked; they show here.
        now = moh705.compile_report(
            report.organization,
            report.branch,
            report.report_code,
            report.period_start,
            report.period_end,
        )
        data["differs_from_records"] = moh705.figures(now) != moh705.figures(report.summary_data)
        return Response(data)

    def create(self, request):
        _require(request.user)
        body = CompileSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        start, end = _month(data["month"])
        branch = _branch(request.user, data.get("branch"))
        reason = (data.get("amendment_reason") or "").strip()
        with transaction.atomic():
            # The first compile of a month has no row to lock; the branch is.
            type(branch).objects.select_for_update().filter(pk=branch.pk).first()
            current = (
                MohSummaryReport.objects.select_for_update(of=("self",))
                .filter(
                    branch=branch,
                    report_code=data["report_code"],
                    period_start=start,
                    superseded_by__isnull=True,
                )
                .first()
            )
            if current and current.status == MohSummaryReport.SUBMITTED and not reason:
                raise ValidationError(
                    {
                        "amendment_reason": "This month was already submitted. Say why it is "
                        "being compiled again (it will replace the submitted figures)."
                    }
                )
            report = MohSummaryReport.objects.create(
                organization=request.user.organization,
                branch=branch,
                report_code=data["report_code"],
                period_start=start,
                period_end=end,
                definition=moh705.DEFINITION,
                summary_data=moh705.compile_report(
                    request.user.organization, branch, data["report_code"], start, end
                ),
                compiled_by=request.user,
                supersedes=current,
                amendment_reason=reason,
            )
        _audit(
            report,
            "compiled",
            period_start=start.isoformat(),
            supersedes=str(current.pk) if current else None,
        )
        return Response(self.get_serializer(report).data, status=status.HTTP_201_CREATED)

    def _transition(self, pk, expected, message):
        report = MohSummaryReport.objects.select_for_update().get(
            pk=self.get_queryset().get(pk=pk).pk
        )
        if hasattr(report, "superseded_by"):
            raise ValidationError({"status": "A newer report has replaced this one."})
        if report.status != expected:
            raise ValidationError({"status": message})
        return report

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        with transaction.atomic():
            report = self._transition(
                pk, MohSummaryReport.DRAFT, "Only a draft report can be validated."
            )
            report.status = MohSummaryReport.VALIDATED
            report.validated_by = request.user
            report.validated_at = timezone.now()
            report.save(update_fields=["status", "validated_by", "validated_at", "updated_at"])
        _audit(report, "validated")
        return Response(self.get_serializer(report).data)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        body = SubmitSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        with transaction.atomic():
            report = self._transition(
                pk,
                MohSummaryReport.VALIDATED,
                "Validate the report before marking it submitted.",
            )
            submitted_on = body.validated_data["submitted_on"]
            if submitted_on > facility_time.local_date():
                raise ValidationError({"submitted_on": "The date can't be in the future."})
            if submitted_on <= report.period_end:
                raise ValidationError(
                    {"submitted_on": "A month's report is submitted after the month has ended."}
                )
            report.status = MohSummaryReport.SUBMITTED
            report.submitted_by = request.user
            report.submitted_at = timezone.now()
            report.submitted_on = submitted_on
            report.submission_note = body.validated_data.get("submission_note", "").strip()
            report.save(
                update_fields=[
                    "status",
                    "submitted_by",
                    "submitted_at",
                    "submitted_on",
                    "submission_note",
                    "updated_at",
                ]
            )
        _audit(report, "submitted", submitted_on=submitted_on.isoformat())
        return Response(self.get_serializer(report).data)

    @action(detail=True, methods=["get"], url_path="print")
    def print_report(self, request, pk=None):
        from apps.documents import printing, tabular

        report = self.get_object()
        summary = report.summary_data
        output = tabular.output_label(request)
        if printing.wants_pdf(request):
            output = "PDF download"
        _audit(report, "view", output=output)
        period = f"{summary['period_start']} to {summary['period_end']}"
        about = [
            ("Organisation", summary["organization_name"]),
            ("Facility", summary["branch_name"]),
            ("MFL code", summary.get("mfl_code") or "—"),
            ("KHIS organisation unit", summary.get("khis_org_unit_uid") or "—"),
            ("County / sub-county / ward", _place(summary)),
            ("Period", period),
            ("Status", report.get_status_display()),
            ("Compiled", f"{_when(report.compiled_at)} by {user_display(report.compiled_by)}"),
            ("Rows", summary.get("definition_label", "")),
        ]
        filename = printing.safe_filename(
            report.report_code.lower(), summary["branch_name"], summary["period_end"]
        )
        spreadsheet = tabular.wanted(request)
        if spreadsheet:
            return tabular.respond(
                tabular.TabularReport(
                    title=summary["title"],
                    filename=filename,
                    about=about,
                    sheets=[tabular.sections_sheet(summary)],
                    notes=tabular.section_notes(summary),
                ),
                spreadsheet,
            )
        context = {
            "title": summary["title"],
            "letterhead": printing.letterhead(report.organization, report.branch),
            "meta": [("MFL code", summary.get("mfl_code") or "—"), ("Period", period)],
            "summary": summary,
            "report": report,
            "about": about,
            "compiled_by": user_display(report.compiled_by),
            "validated_by": user_display(report.validated_by),
            "validated_at": _when(report.validated_at),
            "printed_by": user_display(request.user),
        }
        html = printing.render("documents/print/moh705.html", context)
        return printing.respond(request, html, filename)

    @action(detail=True, methods=["get"], url_path="fhir")
    def fhir_bundle(self, request, pk=None):
        report = self.get_object()
        _audit(report, "view", output="FHIR")
        return Response(fhir.bundle_for(report), content_type="application/fhir+json")


def _place(summary):
    parts = [summary.get("county"), summary.get("sub_county"), summary.get("ward")]
    return " / ".join(p or "—" for p in parts)


def _when(value):
    return facility_time.local_format(value, "%d %b %Y %H:%M") if value else ""
