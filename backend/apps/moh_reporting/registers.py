"""
The patient-level MOH registers (guide.md 2026-12-04), read-time over the
clinical records and never stored:

- MOH 204A (under 5) and 204B (5 and over): one row per outpatient visit
  (visits.py), with attendance, sex, age and the diagnoses recorded.
- MOH 240: one row per laboratory order placed at the branch in the period.

They name clients, so they are shown on screen and printed (Preview / PDF) for
sign-off only. There is no spreadsheet export (the owner's open question of
2026-11-30 about patient-level spreadsheets stays closed). Every opening is
audited by the view.

MOH's own register columns have not been supplied. The columns are the facts
the system holds for each one. VERIFY the column layout with the county HRIO.
"""

from django.db.models import Prefetch, Q

from apps.care_pathway import facility_time
from apps.client_registry.models import Patient
from apps.lims.models import LabOrder, LabResult, LabSpecimen

from . import visits as visit_rules

GENDER = dict(Patient.GENDER_CHOICES)
ATTENDANCE = {"NEW": "New", "REVISIT": "Revisit", "": "Not recorded"}
GROUP_TITLES = {
    visit_rules.UNDER_FIVE: "MOH 204A — Outpatient register, under 5 years",
    visit_rules.FIVE_AND_OVER: "MOH 204B — Outpatient register, 5 years and over",
    visit_rules.AGE_UNKNOWN: "Outpatient visits — age not recorded",
}


def client_number(patient):
    return patient.citramac_number or patient.uhid_number or ""


def _diagnosis(dx):
    if dx.needs_recoding:
        return {"code": "", "label": dx.shown_label}
    return {"code": dx.icd11_code_id, "label": dx.icd11_display}


def register_204(branch, start, end, group):
    rows = []
    for visit in visit_rules.visits(branch, start, end, with_previous=True):
        if visit.age_group != group:
            continue
        seen, diagnoses = set(), []
        for dx in visit.diagnoses:
            key = dx.icd11_code_id if not dx.needs_recoding else f"review:{dx.pk}"
            if key not in seen:
                seen.add(key)
                diagnoses.append(_diagnosis(dx))
        rows.append(
            {
                "date": visit.day.isoformat(),
                "patient_id": str(visit.patient.id),
                "client_name": visit.patient.get_full_name(),
                "client_number": client_number(visit.patient),
                "sex": GENDER.get(visit.patient.gender, "Not recorded"),
                "age": visit.age_display,
                "attendance": visit.attendance,
                "attendance_label": ATTENDANCE[visit.attendance],
                "previous_visit": (
                    visit.previous_visit.isoformat() if visit.previous_visit else None
                ),
                "contacts": sorted(
                    {e.get_encounter_type_display() or "Contact" for e in visit.encounters}
                ),
                "diagnoses": diagnoses,
            }
        )
    return rows


def _latest_result(order):
    """The result in force: validated, and not replaced by a validated correction."""
    validated = [r for r in order.results.all() if r.is_validated]
    replaced = {r.supersedes_id for r in validated if r.supersedes_id}
    current = [r for r in validated if r.pk not in replaced]
    return max(current, key=lambda r: r.validated_at or r.recorded_at) if current else None


def _hours(start, end):
    if not (start and end):
        return None
    return round((end - start).total_seconds() / 3600, 1)


def register_240(branch, start, end):
    start_at, _ = facility_time.day_bounds(start)
    _, end_at = facility_time.day_bounds(end)
    orders = (
        LabOrder.objects.filter(
            Q(encounter__branch=branch)
            | Q(encounter__branch__isnull=True, encounter__episode__branch=branch),
            ordered_at__gte=start_at,
            ordered_at__lt=end_at,
        )
        .exclude(encounter__status="ENTERED_IN_ERROR")
        .select_related("encounter__patient", "loinc_code", "ordered_by")
        .prefetch_related(
            Prefetch("specimens", queryset=LabSpecimen.objects.order_by("collected_at")),
            Prefetch("results", queryset=LabResult.objects.order_by("recorded_at")),
        )
        .order_by("ordered_at")
    )
    rows = []
    for order in orders:
        patient = order.encounter.patient
        specimens = list(order.specimens.all())
        sample = specimens[-1] if specimens else None
        result = _latest_result(order)
        day = facility_time.local_date(order.ordered_at)
        visit_age = visit_rules.Visit(patient=patient, day=day)
        rows.append(
            {
                "date": day.isoformat(),
                "lab_number": sample.barcode if sample else "",
                "client_name": patient.get_full_name(),
                "client_number": client_number(patient),
                "sex": GENDER.get(patient.gender, "Not recorded"),
                "age": visit_age.age_display,
                "setting": (
                    "Inpatient" if order.encounter.encounter_type == "INPATIENT" else "Outpatient"
                ),
                "test": order.loinc_code.description,
                "priority": order.get_priority_display(),
                "requested_by": order.ordered_by.get_full_name() if order.ordered_by else "",
                "collected_at": (facility_time.local_format(sample.collected_at) if sample else ""),
                "samples_rejected": [
                    dict(LabSpecimen.REJECT_REASONS).get(s.rejected_reason, s.rejected_reason)
                    for s in specimens
                    if s.rejected_reason
                ],
                "result": (f"{result.result_value} {result.unit}".strip() if result else ""),
                "flag": result.get_interpretation_display() if result else "",
                "corrected": bool(result and result.supersedes_id),
                "validated_at": (facility_time.local_format(result.validated_at) if result else ""),
                "turnaround_hours": _hours(
                    sample.collected_at if sample else None,
                    result.validated_at if result else None,
                ),
                "status": order.get_status_display(),
            }
        )
    return rows
