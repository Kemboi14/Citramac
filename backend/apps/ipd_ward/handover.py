"""
Shift handover, one client at a time (owner decision 2026-11-27).

The outgoing nurse writes the handover in SBAR form (Situation, Background,
Assessment, Recommendation) for one current inpatient and shift, signs it, and
names the incoming nurse. The incoming nurse acknowledges it, noting any
questions or the read-back. Signing does not wait for the acknowledgement, but an
unacknowledged handover stays in the incoming nurse's My Tasks.

VERIFY (owner / nursing lead): acknowledgement by the receiving nurse follows
common practice for structured handover; no Kenyan HMIS or regulator rule was
found for this. The rule is kept here so it can be changed in one place.

A signed handover is never edited. A correction is a new handover for the same
shift, with a reason, that supersedes it. Every sign, correction and
acknowledgement is an audit event; the SBAR text and the acknowledgement note
reach the audit trail only as fingerprints.

The daily care schedule (`today`) is read-time: today's medicines due, booked
sessions and the care-plan actions with who delivers them. Nothing is stored.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission
from apps.accounts.practitioner_profile import require_current_licence
from apps.care_pathway import facility_time, task_assignees
from apps.care_pathway.services import user_display
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from .models import Admission, NursingNote, ShiftHandover

CARE = "clinical.care.record"
CURRENT = ("ADMITTED", "TRANSFERRED")
PARTS = ("situation", "background", "assessment", "recommendation")
REQUIRED = ("situation", "assessment", "recommendation")
SHIFTS = dict(NursingNote.SHIFT_CHOICES)


def _audit(handover, event, extra=None):
    write_event(
        handover.organization_id,
        AuditLogEntry.ACTION_UPDATE,
        "client_registry.patient",
        handover.patient_id,
        {"event": event, "handover": str(handover.pk), **(extra or {})},
    )


def _require_clinical(user):
    if not has_permission(user, CARE):
        raise PermissionDenied("Only clinical staff can write or acknowledge a handover.")


def _branch_id(admission):
    return admission.episode.branch_id if admission.episode_id else None


def receivers(admission):
    """Clinical staff who can open the admission's branch."""
    return task_assignees.people_at_branch(admission.organization_id, _branch_id(admission))


def row(h, user=None):
    return {
        "id": str(h.id),
        "admission": str(h.admission_id),
        "shift_date": h.shift_date,
        "shift": h.shift,
        "shift_display": SHIFTS.get(h.shift, h.shift),
        **{part: (h.sbar or {}).get(part, "") for part in PARTS},
        "outgoing": user_display(h.outgoing),
        "signed_at": h.signed_at,
        "incoming": user_display(h.incoming),
        "incoming_id": str(h.incoming_id) if h.incoming_id else "",
        "acknowledged_at": h.acknowledged_at,
        "acknowledgement_note": h.acknowledgement_note,
        "supersedes": str(h.supersedes_id) if h.supersedes_id else None,
        "superseded": hasattr(h, "superseded_by"),
        "correction_reason": h.correction_reason,
        "can_acknowledge": bool(
            user is not None
            and h.incoming_id == user.pk
            and h.acknowledged_at is None
            and not hasattr(h, "superseded_by")
        ),
    }


def for_admission(admission):
    return (
        ShiftHandover.objects.filter(admission=admission)
        .select_related("outgoing", "incoming", "superseded_by")
        .order_by("-shift_date", "-signed_at")
    )


@transaction.atomic
def sign(user, admission, data):
    _require_clinical(user)
    require_current_licence(user)
    # One handover per shift at a time: the supersede check below reads the
    # admission's handovers, so concurrent signs are serialised here.
    admission.refresh_from_db(from_queryset=type(admission).objects.select_for_update())
    if admission.status not in CURRENT:
        raise ValidationError({"admission": "Handovers are written for current inpatients."})
    shift = str(data.get("shift") or "")
    if shift not in SHIFTS:
        raise ValidationError({"shift": "Choose the shift."})
    shift_date = data.get("shift_date") or facility_time.local_date().isoformat()
    try:
        from datetime import date

        shift_date = date.fromisoformat(str(shift_date))
    except ValueError as exc:
        raise ValidationError({"shift_date": "Enter the shift's date."}) from exc
    if shift_date > facility_time.local_date():
        raise ValidationError({"shift_date": "A handover can't be for a future shift."})
    sbar = {}
    for part in PARTS:
        text = str(data.get(part) or "").strip()
        if part in REQUIRED and len(text) < 3:
            raise ValidationError({part: f"Write the {part}."})
        if len(text) > 4000:
            raise ValidationError({part: "Keep each part under 4,000 characters."})
        sbar[part] = text
    wanted = str(data.get("incoming") or "").strip()
    if not any(p["id"] == wanted for p in receivers(admission)):
        raise ValidationError({"incoming": "Choose the nurse taking over from the list."})
    if wanted == str(user.pk):
        raise ValidationError({"incoming": "Hand over to someone other than yourself."})

    previous = (
        ShiftHandover.objects.select_for_update(of=("self",))
        .filter(admission=admission, shift_date=shift_date, shift=shift, superseded_by__isnull=True)
        .first()
    )
    reason = str(data.get("correction_reason") or "").strip()
    if previous is not None and len(reason) < 5:
        raise ValidationError(
            {
                "correction_reason": "A handover for this shift is already signed. Say why "
                "you are correcting it."
            }
        )
    handover = ShiftHandover.objects.create(
        organization_id=admission.organization_id,
        admission=admission,
        patient_id=admission.patient_id,
        shift_date=shift_date,
        shift=shift,
        sbar=sbar,
        outgoing=user,
        incoming_id=wanted,
        supersedes=previous,
        correction_reason=reason[:500] if previous else "",
    )
    _audit(
        handover,
        "SHIFT_HANDOVER_CORRECTED" if previous else "SHIFT_HANDOVER_SIGNED",
        {"supersedes": str(previous.pk)} if previous else None,
    )
    return handover


@transaction.atomic
def acknowledge(user, handover_id, note):
    _require_clinical(user)
    handover = ShiftHandover.objects.select_for_update().filter(pk=handover_id).first()
    if handover is None:
        raise ValidationError({"handover": "Handover not found."})
    if handover.incoming_id != user.pk:
        raise PermissionDenied("Only the nurse it was handed to can acknowledge it.")
    if handover.acknowledged_at:
        raise ValidationError({"handover": "Already acknowledged."})
    if ShiftHandover.objects.filter(supersedes=handover).exists():
        raise ValidationError({"handover": "This handover was corrected; acknowledge the new one."})
    note = str(note or "").strip()
    if len(note) > 2000:
        raise ValidationError({"note": "Keep the note under 2,000 characters."})
    handover.acknowledged_at = timezone.now()
    handover.acknowledgement_note = note
    handover.save(update_fields=["acknowledged_at", "acknowledgement_note", "updated_at"])
    _audit(handover, "SHIFT_HANDOVER_ACKNOWLEDGED")
    return handover


def to_acknowledge(user, now):
    """My Tasks items: handovers given to this nurse and not yet acknowledged."""
    out = []
    for h in (
        ShiftHandover.objects.filter(
            incoming=user,
            acknowledged_at__isnull=True,
            superseded_by__isnull=True,
            admission__status__in=CURRENT,
        )
        .select_related("patient", "outgoing")
        .order_by("signed_at")
    ):
        out.append(
            {
                "key": f"handover:{h.pk}",
                "category": "Handover",
                "text": f"Acknowledge {SHIFTS.get(h.shift, h.shift).lower()} handover from "
                f"{user_display(h.outgoing)}",
                "link": "/clinical/ipd/nursing",
                "due_at": h.signed_at,
                "overdue": False,
                "patient_id": str(h.patient_id),
                "patient": h.patient.get_full_name(),
                "why": "Handed over to you",
            }
        )
    return out


def today(admission, user=None):
    """The client's day: medicines due, booked sessions, care-plan actions."""
    from apps.care_pathway.models import CarePlan
    from apps.client_registry.models import Appointment

    from .models import MedicationAdministration

    start, end = facility_time.day_bounds(facility_time.local_date())
    medicines = [
        {
            "id": str(m.pk),
            "at": m.scheduled_time,
            "what": str(m.prescription_item) if m.prescription_item_id else "Medication",
            "status": m.status,
        }
        for m in MedicationAdministration.objects.filter(
            admission=admission, scheduled_time__gte=start, scheduled_time__lt=end
        )
        .select_related("prescription_item__drug")
        .order_by("scheduled_time")
    ]
    sessions = [
        {
            "id": str(a.pk),
            "at": a.scheduled_for,
            "what": a.appointment_type or "Appointment",
            "with": user_display(a.provider),
            "status": a.status,
        }
        for a in Appointment.objects.filter(
            patient_id=admission.patient_id, scheduled_for__gte=start, scheduled_for__lt=end
        )
        .exclude(status="CANCELLED")
        .select_related("provider")
        .order_by("scheduled_for")
    ]
    plan = (
        CarePlan.objects.filter(episode_id=admission.episode_id).first()
        if admission.episode_id
        else None
    )
    actions = (
        [
            {
                "key": a.action_key,
                "title": a.title,
                "responsible": user_display(a.responsible),
                "status": a.get_status_display(),
            }
            for a in plan.activities.exclude(decision="DECLINED")
            .exclude(status="COMPLETED")
            .select_related("responsible")
        ]
        if plan
        else []
    )
    from apps.care_pathway.services import concept_labels

    from . import ward_day

    labels = concept_labels()
    day = facility_time.local_date()
    return {
        "medicines": medicines,
        "sessions": sessions,
        "actions": actions,
        "activities": [
            ward_day.activity_row(a, user, labels) for a in ward_day.day_activities(admission, day)
        ],
        "nurses": [
            ward_day.assignment_row(a) for a in ward_day.current_assignments(admission, day)
        ],
    }


def admission_for(user, admission_id):
    admission = Admission.objects.select_related("episode").filter(pk=admission_id).first()
    if admission is None:
        raise ValidationError({"admission": "Admission not found."})
    return admission
