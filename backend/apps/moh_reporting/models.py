"""
MOH monthly summary reports, stored as submitted (guide.md 2026-12-04).

A summary (MOH 705A / 705B) is compiled from the outpatient visits the system
already holds (apps.moh_reporting.visits) and kept as a frozen snapshot: counts
only, no names, identifiers or free text. It moves DRAFT → VALIDATED →
SUBMITTED and is never edited. Compiling again for the same branch, form and
month makes a new report that supersedes the current one; replacing a
SUBMITTED report is an amendment and needs a reason. Clinical records are never
locked by a report: a later correction shows on the report as "differs from the
records", and an amendment is compiled.

The registers (MOH 204, MOH 240) are patient-level and are not stored here:
they are read-time views over the clinical records (no second store).

FHIR: a summary MeasureReport, read-time from the snapshot (apps.moh_reporting.fhir).
"""

from django.db import models
from django.utils import timezone

from apps.tenancy.models import TenantScopedModel


class MohSummaryReport(TenantScopedModel):
    MOH705A = "MOH705A"
    MOH705B = "MOH705B"
    CODE_CHOICES = [
        (MOH705A, "MOH 705A — Outpatient morbidity summary, under 5"),
        (MOH705B, "MOH 705B — Outpatient morbidity summary, 5 years and over"),
    ]
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    SUBMITTED = "SUBMITTED"
    STATUS_CHOICES = [(DRAFT, "Draft"), (VALIDATED, "Validated"), (SUBMITTED, "Submitted")]

    branch = models.ForeignKey("tenancy.Branch", on_delete=models.PROTECT, related_name="+")
    report_code = models.CharField(max_length=8, choices=CODE_CHOICES)
    period_start = models.DateField()
    period_end = models.DateField()
    # Which compilation rules produced the snapshot (moh705.DEFINITION).
    definition = models.CharField(max_length=64)
    summary_data = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)

    compiled_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    compiled_at = models.DateTimeField(default=timezone.now)
    validated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    validated_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    # The day the figures were entered into KHIS, and any reference or note the
    # records officer keeps with it. The system does not send to KHIS.
    submitted_on = models.DateField(null=True, blank=True)
    submission_note = models.CharField(max_length=255, blank=True)

    # A newer report for the same branch, form and month replaces this one.
    supersedes = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="superseded_by"
    )
    amendment_reason = models.CharField(max_length=500, blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-period_start", "report_code", "-compiled_at"]

    def __str__(self):
        return f"{self.report_code} {self.period_start:%Y-%m} ({self.status})"
