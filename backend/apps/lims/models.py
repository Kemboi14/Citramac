import secrets

from django.db import models
from django.utils import timezone

from apps.clinical_encounter.models import Encounter
from apps.dha_interop.models import LoincCodeIndex
from apps.tenancy.models import TenantScopedModel


def _generate_barcode():
    return f"SPEC-{timezone.now():%Y%m%d}-{secrets.token_hex(4).upper()}"


class LabOrder(TenantScopedModel):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.4, docs/10-API-SPECIFICATION.md §10.6 — Module 4."""

    STATUS_CHOICES = [
        ("ORDERED", "Ordered"),
        ("SPECIMEN_COLLECTED", "Specimen Collected"),
        ("RESULT_PENDING", "Result Pending"),
        ("RESULT_VALIDATED", "Result Validated"),
        ("SPECIMEN_REJECTED", "Specimen rejected — recollect"),
        ("CANCELLED", "Cancelled"),
    ]
    # R4 ServiceRequest.priority: codes of hl7.org/fhir/request-priority (read
    # from hl7.fhir.r4.core 4.0.1), served as the "lab-order-priority" value set.
    PRIORITY_VALUESET_ID = "lab-order-priority"
    PRIORITIES = [
        ("routine", "Routine"),
        ("urgent", "Urgent"),
        ("asap", "ASAP"),
        ("stat", "STAT"),
    ]

    encounter = models.ForeignKey(Encounter, on_delete=models.PROTECT, related_name="lab_orders")
    loinc_code = models.ForeignKey(LoincCodeIndex, on_delete=models.PROTECT, related_name="+")
    ordered_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    ordered_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="ORDERED")
    priority = models.CharField(max_length=10, choices=PRIORITIES, default="routine")
    # Why the test was asked for, as the clinician wrote it (R4
    # ServiceRequest.reasonCode.text; no code is inferred from it).
    reason = models.CharField(max_length=255, blank=True)
    # Cancelled before any result (R4 ServiceRequest.status revoked).
    cancelled_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.loinc_code.code} for {self.encounter}"


class LabSpecimen(TenantScopedModel):
    """Auto-generated barcode at accessioning — docs/07-CLINICAL-MODULES-SPEC.md §7.4."""

    lab_order = models.ForeignKey(LabOrder, on_delete=models.PROTECT, related_name="specimens")
    barcode = models.CharField(max_length=32, unique=True, default=_generate_barcode)
    specimen_type = models.CharField(max_length=100, blank=True)
    collected_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    collected_at = models.DateTimeField(default=timezone.now)
    # A sample the laboratory cannot use (R4 Specimen.status unsatisfactory).
    # The reason is a code of HL7 v2 table 0490 (terminology.hl7.org/CodeSystem/
    # v2-0490, read from hl7.fhir.r4.core 4.0.1), served as "specimen-reject-reason".
    REJECT_REASON_VALUESET_ID = "specimen-reject-reason"
    # Code → display exactly as in CodeSystem-v2-0490.json (version 2.9).
    REJECT_REASONS = [
        ("EX", "Expired"),
        ("QS", "Quantity not sufficient"),
        ("RA", "Missing patient ID number"),
        ("RB", "Broken container"),
        ("RC", "Clotting"),
        ("RD", "Missing collection date"),
        ("RE", "Missing patient name"),
        ("RH", "Hemolysis"),
        ("RI", "Identification problem"),
        ("RM", "Labeling"),
        ("RN", "Contamination"),
        ("RP", "Missing phlebotomist ID"),
        ("RR", "Improper storage"),
        ("RS", "Name misspelling"),
    ]
    rejected_reason = models.CharField(max_length=4, blank=True)
    rejected_note = models.CharField(max_length=255, blank=True)
    rejected_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    rejected_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.barcode


class LabResult(TenantScopedModel):
    """
    Quality control/validation gate — docs/07-CLINICAL-MODULES-SPEC.md §7.4:
    "senior lab scientist review & approval gate before results publish to
    clinicians." Enforced in apps.lims.views (a plain clinician sees nothing
    for an unvalidated result; Lab Technician/Auditor/Super Admin do).
    """

    lab_order = models.ForeignKey(LabOrder, on_delete=models.PROTECT, related_name="results")
    specimen = models.ForeignKey(
        LabSpecimen, on_delete=models.SET_NULL, null=True, blank=True, related_name="results"
    )
    result_value = models.CharField(max_length=255)
    unit = models.CharField(max_length=50, blank=True)
    reference_range = models.CharField(max_length=100, blank=True)
    is_abnormal = models.BooleanField(default=False)
    # Normal / abnormal / critical as flagged on the report (is_abnormal stays the
    # yes/no). Blank for results recorded before this existed. VERIFY: mapping to
    # R4 Observation.interpretation (HL7 ObservationInterpretation) codes.
    INTERPRETATION_CHOICES = [
        ("NORMAL", "Normal"),
        ("ABNORMAL", "Abnormal"),
        ("CRITICAL", "Critical"),
    ]
    interpretation = models.CharField(max_length=10, choices=INTERPRETATION_CHOICES, blank=True)

    recorded_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)

    is_validated = models.BooleanField(default=False)
    validated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    validated_at = models.DateTimeField(null=True, blank=True)

    # A correction of a validated result is a new row (R4 Observation.status
    # corrected); the result it corrects is never changed. It goes through
    # validation again and is shown in place of the earlier one once validated.
    supersedes = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="superseded_by"
    )
    correction_reason = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.result_value} {self.unit} for {self.lab_order}"
