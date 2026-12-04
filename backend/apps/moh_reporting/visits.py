"""
Outpatient visits, as the MOH 204 register and the MOH 705 summaries count them
(guide.md 2026-12-04).

One visit = one client, one branch, one facility day with at least one
outpatient contact. An outpatient contact is any encounter at the branch that
is not an inpatient stay and not entered in error, opened while the client was
not admitted. So a ward round, or a psychiatry review of an admitted client, is
never counted, while the triage that led to an admission is. Triage, intake,
psychiatry, psychotherapy and outpatient encounters on the same day are one
visit.

Attendance (new / revisit) is not inferred. The health records officer records
it on the register against the visit's first encounter
(Encounter.moh_attendance). The register shows the client's previous outpatient
visit here to help them decide. VERIFY with the county HRIO how MOH defines
a "new" attendance (first ever, first this year, or first for this condition).

Age is the client's exact age on the visit day from their date of birth; with
only an estimated age, that age is used and marked estimated. A client with no
age recorded is in neither the under-5 nor the 5-and-over form, and is listed
separately so they are never silently dropped.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Q
from django.utils import timezone

from apps.care_pathway import facility_time
from apps.clinical_encounter.models import DiagnosisCode, Encounter
from apps.ipd_ward.models import Admission

UNDER_FIVE = "A"
FIVE_AND_OVER = "B"
AGE_UNKNOWN = "unknown"


@dataclass
class Visit:
    patient: object
    day: object
    encounters: list = field(default_factory=list)
    diagnoses: list = field(default_factory=list)
    previous_visit: object = None  # the client's previous visit day at this branch

    @property
    def first_encounter(self):
        return self.encounters[0]

    @property
    def attendance(self):
        for encounter in self.encounters:
            if encounter.moh_attendance:
                return encounter.moh_attendance
        return ""

    @property
    def age(self):
        """(years, months or None, estimated) on the visit day, or None."""
        patient = self.patient
        if patient.date_of_birth:
            dob, on = patient.date_of_birth, self.day
            months = (on.year - dob.year) * 12 + on.month - dob.month - (on.day < dob.day)
            return months // 12, months, False
        if patient.estimated_age is not None:
            return patient.estimated_age, None, True
        return None

    @property
    def age_group(self):
        age = self.age
        if age is None:
            return AGE_UNKNOWN
        return UNDER_FIVE if age[0] < 5 else FIVE_AND_OVER

    @property
    def age_display(self):
        age = self.age
        if age is None:
            return "Not recorded"
        years, months, estimated = age
        if estimated:
            return f"{years} y (estimated)"
        if years < 5:
            return f"{years} y {months % 12} m"
        return f"{years} y"


def _branch_q(branch):
    return Q(branch=branch) | Q(branch__isnull=True, episode__branch=branch)


def _admitted_intervals(patient_ids, before):
    intervals = defaultdict(list)
    rows = Admission.objects.filter(
        patient_id__in=patient_ids, admitted_at__isnull=False, admitted_at__lt=before
    ).values_list("patient_id", "admitted_at", "discharged_at")
    for patient_id, admitted, discharged in rows:
        intervals[patient_id].append((admitted, discharged))
    return intervals


def _while_admitted(intervals, patient_id, when):
    return any(
        admitted <= when and (discharged is None or discharged > when)
        for admitted, discharged in intervals.get(patient_id, ())
    )


def _outpatient_encounters(branch, start_at, end_at):
    encounters = list(
        Encounter.objects.filter(_branch_q(branch), opened_at__gte=start_at, opened_at__lt=end_at)
        .exclude(encounter_type="INPATIENT")
        .exclude(status="ENTERED_IN_ERROR")
        .select_related("patient")
        .order_by("opened_at")
    )
    intervals = _admitted_intervals({e.patient_id for e in encounters}, end_at)
    return [e for e in encounters if not _while_admitted(intervals, e.patient_id, e.opened_at)]


def visits(branch, start, end, with_previous=False):
    """The outpatient visits at `branch` from `start` to `end` (facility dates,
    inclusive), in date order, each with its encounters and the diagnoses
    recorded on them."""
    start_at, _ = facility_time.day_bounds(start)
    _, end_at = facility_time.day_bounds(end)
    by_key = {}
    for encounter in _outpatient_encounters(branch, start_at, end_at):
        day = facility_time.local_date(encounter.opened_at)
        key = (encounter.patient_id, day)
        if key not in by_key:
            by_key[key] = Visit(patient=encounter.patient, day=day)
        by_key[key].encounters.append(encounter)

    by_encounter = {e.id: v for v in by_key.values() for e in v.encounters}
    diagnoses = (
        DiagnosisCode.objects.filter(encounter_id__in=by_encounter)
        .exclude(verification_status__in=DiagnosisCode.NOT_ASSERTED)
        .order_by("-is_primary", "noted_at")
    )
    for dx in diagnoses:
        by_encounter[dx.encounter_id].diagnoses.append(dx)

    result = sorted(by_key.values(), key=lambda v: (v.day, v.first_encounter.opened_at))
    if with_previous and result:
        _attach_previous(branch, result, start_at)
    return result


def _attach_previous(branch, result, start_at):
    """Each visit's previous outpatient visit day at this branch (any time
    before it), shown to help the records officer decide new / revisit."""
    patient_ids = {v.patient.id for v in result}
    earlier = defaultdict(set)
    rows = (
        Encounter.objects.filter(_branch_q(branch), patient_id__in=patient_ids)
        .filter(opened_at__lt=timezone.now())
        .exclude(encounter_type="INPATIENT")
        .exclude(status="ENTERED_IN_ERROR")
        .values_list("patient_id", "opened_at")
    )
    rows = list(rows)
    intervals = _admitted_intervals(patient_ids, timezone.now())
    for patient_id, opened in rows:
        if not _while_admitted(intervals, patient_id, opened):
            earlier[patient_id].add(facility_time.local_date(opened))
    for visit in result:
        before = [d for d in earlier[visit.patient.id] if d < visit.day]
        visit.previous_visit = max(before) if before else None


def find_visit(branch, patient_id, day):
    for visit in visits(branch, day, day):
        if visit.patient.id == patient_id:
            return visit
    return None


def record_attendance(visit, attendance, user):
    """Set new / revisit on the visit: on its first encounter, cleared from the
    others so the visit has one answer. Audited by the model signals."""
    now = timezone.now()
    first = visit.first_encounter
    for encounter in visit.encounters:
        value = attendance if encounter.pk == first.pk else ""
        if encounter.moh_attendance == value:
            continue
        encounter.moh_attendance = value
        encounter.moh_attendance_recorded_by = user if value else None
        encounter.moh_attendance_recorded_at = now if value else None
        encounter.save(
            update_fields=[
                "moh_attendance",
                "moh_attendance_recorded_by",
                "moh_attendance_recorded_at",
                "updated_at",
            ]
        )
