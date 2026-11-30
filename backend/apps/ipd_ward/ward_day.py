"""
The inpatient's day (owner decision 2026-11-27, items 5a and 5b).

- **Nurse on shift.** The nurse in charge (any clinical staff) names the nurse
  responsible for an inpatient on a shift (`ShiftAssignment`, FHIR R4
  `CareTeam.participant` with the shift as its period). A change ends the
  previous row and adds a new one. The assigned nurse of the next shift is
  offered by default as the handover receiver.
- **Scheduled ward activities** (`WardActivity`, FHIR R4 `Task`): timed items such
  as the 07:00 nursing assessment or the 14:00 group, each assigned to a clinician
  whose role covers it and usually carrying out a care-plan action. Marking one
  done or not done records only who, when and (for not done) why; what was done
  is documented in the Interventions module that delivers it, so there is no
  second clinical store.

Every change is an audit event. Activities due today for a clinician are in
their My Tasks.
"""

from datetime import date

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission
from apps.care_pathway import facility_time, task_assignees
from apps.care_pathway.services import _valid_codes, user_display
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from .models import NursingNote, ShiftAssignment, WardActivity

CARE = "clinical.care.record"
CURRENT = ("ADMITTED", "TRANSFERRED")
SHIFTS = dict(NursingNote.SHIFT_CHOICES)
ACTIVITY_VS = "ward-activity"


def _audit(admission, event, detail):
    write_event(
        admission.organization_id,
        AuditLogEntry.ACTION_UPDATE,
        "client_registry.patient",
        admission.patient_id,
        {"event": event, "admission": str(admission.pk), **detail},
    )


def _require(user, admission):
    if not has_permission(user, CARE):
        raise PermissionDenied("Only clinical staff can change the ward day.")
    if admission.status not in CURRENT:
        raise ValidationError({"admission": "This client is not a current inpatient."})


def staff(admission):
    branch = admission.episode.branch_id if admission.episode_id else None
    return task_assignees.people_at_branch(admission.organization_id, branch)


def _person(admission, user_id, field):
    wanted = str(user_id or "").strip()
    person = next((p for p in staff(admission) if p["id"] == wanted), None)
    if person is None:
        raise ValidationError({field: "Choose clinical staff who work at this branch."})
    return wanted


def _shift_date(value):
    if not value:
        return facility_time.local_date()
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError({"shift_date": "Enter the shift's date."}) from exc


# ── Nurse on shift ───────────────────────────────────────────────────────────


def current_assignments(admission, day=None):
    qs = ShiftAssignment.objects.filter(admission=admission, ended_at__isnull=True)
    if day is not None:
        qs = qs.filter(shift_date=day)
    return qs.select_related("nurse").order_by("shift_date", "shift")


def assignment_row(a):
    return {
        "id": str(a.id),
        "shift_date": a.shift_date,
        "shift": a.shift,
        "shift_display": SHIFTS.get(a.shift, a.shift),
        "nurse_id": str(a.nurse_id),
        "nurse": user_display(a.nurse),
        "assigned_at": a.assigned_at,
    }


@transaction.atomic
def assign_nurse(user, admission, data):
    _require(user, admission)
    shift = str(data.get("shift") or "")
    if shift not in SHIFTS:
        raise ValidationError({"shift": "Choose the shift."})
    day = _shift_date(data.get("shift_date"))
    nurse_id = _person(admission, data.get("nurse"), "nurse")
    previous = (
        ShiftAssignment.objects.select_for_update()
        .filter(admission=admission, shift_date=day, shift=shift, ended_at__isnull=True)
        .first()
    )
    if previous and str(previous.nurse_id) == nurse_id:
        return previous
    if previous:
        previous.ended_at = timezone.now()
        previous.ended_by = user
        previous.save(update_fields=["ended_at", "ended_by", "updated_at"])
    assignment = ShiftAssignment.objects.create(
        organization_id=admission.organization_id,
        admission=admission,
        patient_id=admission.patient_id,
        shift_date=day,
        shift=shift,
        nurse_id=nurse_id,
        assigned_by=user,
    )
    _audit(
        admission,
        "SHIFT_NURSE_ASSIGNED",
        {
            "shift_date": day.isoformat(),
            "shift": shift,
            "from": str(previous.nurse_id) if previous else None,
            "to": nurse_id,
        },
    )
    return assignment


def default_receiver(admission, shift_date, shift):
    """The nurse assigned to the shift after (shift_date, shift), if any."""
    from datetime import timedelta

    if shift == "DAY":
        nxt = (shift_date, "NIGHT")
    else:
        nxt = (shift_date + timedelta(days=1), "DAY")
    a = current_assignments(admission).filter(shift_date=nxt[0], shift=nxt[1]).first()
    return str(a.nurse_id) if a else ""


# ── Scheduled ward activities ────────────────────────────────────────────────


def activity_row(a, user=None, labels=None):
    labels = labels or {}
    return {
        "id": str(a.id),
        "scheduled_for": a.scheduled_for,
        "activity": a.activity,
        "activity_display": labels.get((ACTIVITY_VS, a.activity), a.activity),
        "detail": a.detail,
        "assignee_id": str(a.assignee_id),
        "assignee": user_display(a.assignee),
        "care_plan_action": a.care_plan_activity.action_key if a.care_plan_activity_id else "",
        "care_plan_title": a.care_plan_activity.title if a.care_plan_activity_id else "",
        "status": a.status,
        "status_display": a.get_status_display(),
        "status_reason": a.status_reason,
        "status_by": user_display(a.status_by),
        "status_at": a.status_at,
        "mine": bool(user is not None and a.assignee_id == user.pk),
    }


def _plan_action(admission, key):
    if not key:
        return None
    from apps.care_pathway.models import CarePlan

    plan = CarePlan.objects.filter(episode_id=admission.episode_id).first()
    action = (
        plan.activities.filter(action_key=key).exclude(decision="DECLINED").first()
        if plan
        else None
    )
    if action is None:
        raise ValidationError({"care_plan_action": "Choose an action on the client's care plan."})
    return action


@transaction.atomic
def schedule(user, admission, data):
    _require(user, admission)
    activity = str(data.get("activity") or "")
    if activity not in _valid_codes(ACTIVITY_VS):
        raise ValidationError({"activity": "Choose the activity from the list."})
    detail = str(data.get("detail") or "").strip()[:200]
    if activity == "OTHER" and len(detail) < 3:
        raise ValidationError({"detail": "Describe the activity."})
    raw = data.get("scheduled_for")
    when = parse_datetime(str(raw)) if raw else None
    if when is None:
        raise ValidationError({"scheduled_for": "Choose a date and time."})
    when = facility_time.make_local_aware(when) if not timezone.is_aware(when) else when
    action = _plan_action(admission, str(data.get("care_plan_action") or ""))
    assignee = _person(admission, data.get("assignee"), "assignee")
    if action is not None:
        from apps.care_pathway import care_plan_delivery
        from apps.care_pathway.models import CarePlan

        plan = CarePlan.objects.get(pk=action.care_plan_id)
        if not care_plan_delivery.is_eligible(plan, action, assignee):
            _, words = care_plan_delivery.scope_for(action)
            raise ValidationError({"assignee": f"{action.title} needs {words}."})
    row = WardActivity.objects.create(
        organization_id=admission.organization_id,
        admission=admission,
        patient_id=admission.patient_id,
        scheduled_for=when,
        activity=activity,
        detail=detail,
        assignee_id=assignee,
        care_plan_activity=action,
        created_by=user,
    )
    _audit(admission, "WARD_ACTIVITY_SCHEDULED", {"activity": str(row.pk), "code": activity})
    return row


@transaction.atomic
def set_status(user, activity_id, status, reason=""):
    row = (
        WardActivity.objects.select_for_update(of=("self",))
        .select_related("admission")
        .filter(pk=activity_id)
        .first()
    )
    if row is None:
        raise ValidationError({"activity": "Activity not found."})
    _require(user, row.admission)
    if status not in ("DONE", "NOT_DONE", "CANCELLED"):
        raise ValidationError({"status": "Mark it done, not done or cancelled."})
    if row.status != "SCHEDULED":
        raise ValidationError({"status": "This activity has already been closed."})
    reason = str(reason or "").strip()
    if status in ("NOT_DONE", "CANCELLED") and len(reason) < 3:
        raise ValidationError({"reason": "Say why."})
    row.status = status
    row.status_reason = reason[:300]
    row.status_by = user
    row.status_at = timezone.now()
    row.save(update_fields=["status", "status_reason", "status_by", "status_at", "updated_at"])
    _audit(row.admission, "WARD_ACTIVITY_" + status, {"activity": str(row.pk)})
    return row


def day_activities(admission, day):
    start, end = facility_time.day_bounds(day)
    return (
        WardActivity.objects.filter(
            admission=admission, scheduled_for__gte=start, scheduled_for__lt=end
        )
        .select_related("assignee", "status_by", "care_plan_activity")
        .order_by("scheduled_for")
    )


def my_activities(user, now):
    """My Tasks items: today's scheduled ward activities assigned to this clinician."""
    from apps.care_pathway.services import concept_labels

    labels = concept_labels()
    start, end = facility_time.day_bounds(facility_time.local_date())
    out = []
    for a in (
        WardActivity.objects.filter(
            assignee=user,
            status="SCHEDULED",
            scheduled_for__gte=start,
            scheduled_for__lt=end,
            admission__status__in=CURRENT,
        )
        .select_related("patient")
        .order_by("scheduled_for")
    ):
        name = labels.get((ACTIVITY_VS, a.activity), a.activity)
        out.append(
            {
                "key": f"ward-activity:{a.pk}",
                "category": "Ward",
                "text": f"{name}{' — ' + a.detail if a.detail else ''}",
                "link": "/clinical/ipd/nursing",
                "due_at": a.scheduled_for,
                "overdue": a.scheduled_for < now,
                "patient_id": str(a.patient_id),
                "patient": a.patient.get_full_name(),
                "why": "Scheduled for you today",
            }
        )
    return out


def parse_day(value):
    if not value:
        return facility_time.local_date()
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError({"date": "Enter a date."}) from exc
