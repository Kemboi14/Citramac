"""
A medication order's status after it is placed — R4 MedicationRequest.status.

An order is never edited. A prescriber holds it, resumes it or stops it, with a
reason from the served `medication-order-status-reason` value set (HL7's
medicationrequest-status-reason, hl7.fhir.r4.core 4.0.1) and a note. The person
who placed it, or a senior clinician (`clinical.cosign`), marks it entered in
error. A dose change is a new order that replaces this one (`place_order` with
`replaces`), which stops the old one in the same transaction.

Every change is an append-only PrescriptionStatusChange row (the Provenance
behind the status) and an audit entry. An order that is not active leaves the
MAR's due doses, can't be given, dispensed or confirmed, and its open
confirmation request is withdrawn. Nothing already given, dispensed or charged
changes. Owner decision 2026-12-03.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

STATUS_REASON_VALUESET_ID = "medication-order-status-reason"
STATUS_REASON_SYSTEM = "http://terminology.hl7.org/CodeSystem/medicationrequest-status-reason"
REPLACED_TEXT = "Replaced by a new order"
COMPLETED_TEXT = "Course complete"

# action → (statuses it may start from, status it leads to)
ACTIONS = {
    "hold": (("active",), "on-hold"),
    "resume": (("on-hold",), "active"),
    "stop": (("active", "on-hold"), "stopped"),
    "entered_in_error": (("active", "on-hold"), "entered-in-error"),
}
ACTION_WORDS = {
    "hold": "held",
    "resume": "resumed",
    "stop": "stopped",
    "entered_in_error": "marked entered in error",
}


def course_ended(item, now=None):
    return bool(item.ends_at and item.ends_at <= (now or timezone.now()))


def not_actionable_message(item, doing):
    """Why nothing may be done with an order that is not active, or ""."""
    if item.status == "active":
        if course_ended(item):
            # Ended, and not yet marked completed by the sweep.
            from .facility_time import local_format

            return f"This order's course ended on {local_format(item.ends_at, '%d %b %Y %H:%M')}, so it can't be {doing}."
        return ""
    label = dict(type(item).STATUS_CHOICES).get(item.status, item.status).lower()
    return f"This order is {label}, so it can't be {doing}."


def require_active(item, doing):
    message = not_actionable_message(item, doing)
    if message:
        raise ValidationError({"detail": message})


def may_change(item, user, action):
    """Who may change an order's status: a prescriber (current licence checked
    when it is done). Entered in error: the person who placed it, or a senior."""
    from . import plan_extras
    from .interventions import can_prescribe

    if action == "entered_in_error":
        return item.prescription.prescribed_by_id == user.pk or plan_extras.can_cosign(user)
    return can_prescribe(user)


def _reason(code):
    from .models import LocalConcept

    concept = LocalConcept.objects.filter(
        valueset_id=STATUS_REASON_VALUESET_ID, code=code or "", active=True
    ).first()
    if concept is None:
        raise ValidationError({"reason": "Choose the reason from the list."})
    return concept


def _withdraw_confirmation(item, user):
    from .interventions import confirmation_request

    req = confirmation_request(item)
    while req is not None:
        req.status = "WITHDRAWN"
        req.decided_by = user
        req.decided_at = timezone.now()
        req.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
        req = confirmation_request(item)


def _record(item, user, to_status, *, reason_code="", reason_text="", note=""):
    from apps.clinical_encounter.models import PrescriptionStatusChange
    from apps.sysadmin_audit.audit import write_entry
    from apps.sysadmin_audit.models import AuditLogEntry

    from_status = item.status
    now = timezone.now()
    item.status = to_status
    item.status_changed_by = user
    item.status_changed_at = now
    item.status_reason_code = reason_code
    item.status_reason_text = reason_text
    item.save(
        update_fields=[
            "status",
            "status_changed_by",
            "status_changed_at",
            "status_reason_code",
            "status_reason_text",
            "updated_at",
        ]
    )
    change = PrescriptionStatusChange.objects.create(
        organization_id=item.organization_id,
        item=item,
        from_status=from_status,
        to_status=to_status,
        reason_code=reason_code,
        reason_text=reason_text,
        note=note,
        changed_by=user,
        changed_at=now,
    )
    write_entry(
        item,
        AuditLogEntry.ACTION_UPDATE,
        {
            "order_status": {"from": from_status, "to": to_status},
            "reason": reason_code or reason_text,
        },
    )
    if to_status != "active":
        _withdraw_confirmation(item, user)
    return change


@transaction.atomic
def change_status(item, user, action, reason_code="", note=""):
    """Hold, resume, stop or mark entered in error. Returns the change row."""
    from apps.accounts.practitioner_profile import require_current_licence

    if action not in ACTIONS:
        raise ValidationError({"action": "Use hold, resume, stop or entered_in_error."})
    item = type(item).objects.select_for_update().get(pk=item.pk)
    allowed_from, to_status = ACTIONS[action]
    if item.status not in allowed_from or course_ended(item):
        raise ValidationError(
            {"detail": not_actionable_message(item, ACTION_WORDS[action]) or "No change."}
        )
    if not may_change(item, user, action):
        raise PermissionDenied(
            "Only the person who placed this order or a senior clinician can mark it entered in error."
            if action == "entered_in_error"
            else "Only a prescriber can hold, resume or stop a medication order."
        )
    require_current_licence(user)
    note = (note or "").strip()
    reason_text = ""
    if action in ("hold", "stop"):
        concept = _reason(reason_code)
        reason_code, reason_text = concept.code, concept.display
    else:
        reason_code = ""
    if action != "resume" and len(note) < 5:
        raise ValidationError({"note": "Say what happened, in a sentence."})
    return _record(
        item, user, to_status, reason_code=reason_code, reason_text=reason_text, note=note
    )


def complete_finished_courses(now=None):
    """Mark every active or held order whose course has ended `completed`, with
    a status change by the system. Returns how many."""
    from apps.clinical_encounter.models import PrescriptionItem

    now = now or timezone.now()
    done = 0
    due = PrescriptionItem.all_objects.filter(
        status__in=("active", "on-hold"), ends_at__lte=now
    ).values_list("pk", flat=True)
    for pk in list(due):
        with transaction.atomic():
            item = PrescriptionItem.all_objects.select_for_update().get(pk=pk)
            if item.status not in ("active", "on-hold") or not course_ended(item, now):
                continue
            _record(
                item,
                None,
                "completed",
                reason_text=COMPLETED_TEXT,
                note=f"The {item.duration_days}-day course ended.",
            )
            done += 1
    return done


def current_rows(patient):
    """The client's current orders, newest first: active or on hold, course not
    ended (an ended course may still read active until the sweep marks it)."""
    from apps.clinical_encounter.models import PrescriptionItem

    from .services import user_display

    now = timezone.now()
    items = (
        PrescriptionItem.objects.filter(
            prescription__encounter__patient=patient, status__in=("active", "on-hold")
        )
        .select_related("drug", "prescription__prescribed_by")
        .order_by("-prescription__prescribed_at")
    )
    return [
        {
            "id": str(item.pk),
            "drug": item.drug.generic_name,
            "dose": item.dose,
            "route": item.route,
            "frequency": item.frequency,
            "duration": item.duration,
            "status": item.status,
            "prescribed_by": user_display(item.prescription.prescribed_by),
            "prescribed_at": item.prescription.prescribed_at.isoformat(),
        }
        for item in items
        if not course_ended(item, now)
    ]


def stop_replaced(old, user, new_item):
    """Called by place_order inside its transaction: the order a new one replaces
    is stopped, with text only (no HL7 reason fits "dose changed")."""
    old = type(old).objects.select_for_update().get(pk=old.pk)
    if old.status not in ("active", "on-hold"):
        raise ValidationError({"replaces": not_actionable_message(old, "replaced")})
    if old.prescription.encounter.patient_id != new_item.prescription.encounter.patient_id:
        raise ValidationError({"replaces": "That order is for another client."})
    return _record(
        old, user, "stopped", reason_text=REPLACED_TEXT, note=f"Replaced by order {new_item.pk}."
    )


def dispensed_quantity(item):
    """Units handed over against the order, reversals excluded."""
    from django.db.models import Sum

    return (
        item.dispense_records.filter(reversed_at__isnull=True).aggregate(
            total=Sum("quantity_dispensed")
        )["total"]
        or 0
    )


def history(item):
    return [
        {
            "from": c.from_status,
            "to": c.to_status,
            "reason_code": c.reason_code,
            "reason": c.reason_text,
            "note": c.note,
            "by": (c.changed_by.get_full_name() or c.changed_by.email) if c.changed_by_id else "",
            "at": c.changed_at,
        }
        for c in item.status_changes.select_related("changed_by")
    ]
