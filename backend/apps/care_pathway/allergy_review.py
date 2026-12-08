"""
Suspected allergy: the client may react to something but nobody can confirm it
(guide.md 2026-12-08).

A suspected allergy is an AllergyRecord a clinician enters as UNCONFIRMED (R4
AllergyIntolerance.verificationStatus `unconfirmed`, "a low level of certainty
about the propensity for a reaction"). It is told apart from a client-reported
allergy (also UNCONFIRMED) by its own flag, `AllergyRecord.suspected`. Recording one assigns an
allergy review to a named clinician — a CareTask (R4 Task) whose focus is the
record. The review ends when a clinician confirms, refutes or resolves the
allergy; what it leads to (a specialist referral, say) goes through the
existing referral paths.

Prescribing a medicine that matches a suspected allergy warns; it never blocks
(owner's decision, 2026-12-08).
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.client_registry.models import AllergyRecord, Patient
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import episode_scope, task_assignees
from .models import CareTask, LocalConcept

FOCUS = "AllergyRecord"
ACTION = "allergy_review"
NOTE_MAX = 1000


def is_suspected(record):
    return record.suspected and record.verification_status == "UNCONFIRMED"


def _branch_id(patient):
    episode = episode_scope.current_episode(patient)
    return episode.branch_id if episode else None


def reviewers(patient):
    """[{"id", "name"}] — clinical staff at the client's branch who can be given the review."""
    return task_assignees.people_at_branch(patient.organization_id, _branch_id(patient))


def live_records(patient):
    return patient.allergy_records.exclude(verification_status="REFUTED").exclude(
        clinical_status="RESOLVED"
    )


def refresh_status(patient):
    """Known when any live allergy is not merely suspected, suspected when only
    suspected ones remain, and asked again (unknown) when none is left."""
    if patient.allergy_status not in ("ACTIVE_ALLERGIES", "SUSPECTED"):
        return
    live = list(live_records(patient))
    if any(not is_suspected(r) for r in live):
        status = "ACTIVE_ALLERGIES"
    elif live:
        status = "SUSPECTED"
    else:
        status = "UNKNOWN"
    if patient.allergy_status != status:
        patient.allergy_status = status
        patient.save(update_fields=["allergy_status", "updated_at"])


@transaction.atomic
def add_suspected(patient, user, cleaned, data):
    """Record the suspected allergy and its review task, assigned to a named clinician."""
    from . import task_notify

    patient = Patient.objects.select_for_update().get(pk=patient.pk)
    person_id = str(data.get("reviewer") or "").strip()
    person = next((p for p in reviewers(patient) if p["id"] == person_id), None)
    if person is None:
        raise ValidationError(
            {"reviewer": "Choose the clinician who will review this suspected allergy."}
        )
    note = str(data.get("review_note") or "").strip()
    if len(note) > NOTE_MAX:
        raise ValidationError({"review_note": f"Keep the note under {NOTE_MAX} characters."})
    concept = LocalConcept.objects.filter(
        valueset_id="triage-action", code=ACTION, active=True
    ).first()
    if concept is None:
        raise ValidationError(
            {"reviewer": "Allergy review isn't set up on this system yet. Ask your administrator."}
        )

    existing = (
        AllergyRecord.objects.select_for_update()
        .filter(
            patient=patient,
            suspected=True,
            verification_status="UNCONFIRMED",
            clinical_status="ACTIVE",
            substance__iexact=cleaned["substance"],
        )
        .order_by("-noted_at", "-pk")
        .first()
    )
    if existing is not None:
        return existing

    record = AllergyRecord.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        source="CLINICIAN",
        verification_status="UNCONFIRMED",
        suspected=True,
        recorded_by=user,
        **cleaned,
    )
    if patient.allergy_status in ("UNKNOWN", "NONE"):
        patient.allergy_status = "SUSPECTED"
        patient.save(update_fields=["allergy_status", "updated_at"])
    else:
        refresh_status(patient)
    task = CareTask.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        episode=episode_scope.current_episode(patient),
        action_code=ACTION,
        action_label=concept.display,
        action_detail=note
        or "Review the suspected allergy: confirm or refute it, and refer if needed.",
        owner=person["name"][:150],
        assignee_id=person["id"],
        status="INITIATED",
        created_by=user,
        focus_type=FOCUS,
        focus_id=str(record.pk),
    )
    task_notify.quiet_task_assigned(task, user, title="Allergy review assigned", module="Allergies")
    return record


REFERRED = "referred"
REFER_MAX = 200


def open_review(record):
    return (
        CareTask.objects.filter(
            focus_type=FOCUS, focus_id=str(record.pk), status__in=CareTask.OPEN_STATUSES
        )
        .order_by("-created_at")
        .first()
    )


def review_info(record, user=None):
    """What the allergy screen shows about a suspected allergy's review, and whether
    the signed-in clinician is the one who may act on it."""
    if not is_suspected(record):
        return None
    task = open_review(record)
    if task is None:
        return None
    return {
        "reviewer": task.owner,
        "referred": task.outcome == REFERRED,
        "referral": task.outcome_note if task.outcome == REFERRED else "",
        "can_review": bool(user and task.assignee_id == user.pk),
    }


def require_reviewer(record, user):
    """Only the clinician a suspected allergy was assigned to confirms, rules out,
    changes or refers it while its review is open."""
    if not is_suspected(record):
        return
    task = open_review(record)
    if task is not None and task.assignee_id != user.pk:
        write_event(
            record.organization_id,
            AuditLogEntry.ACTION_DISCOVERY_FAILED,
            "care_pathway.allergy_review",
            str(record.pk),
            {"reason": "not_assigned_reviewer"},
        )
        raise PermissionDenied(f"This suspected allergy is being reviewed by {task.owner}.")


@transaction.atomic
def verify(record, user, verdict):
    """Confirm or refute a suspected record while locking it and its task."""
    record = AllergyRecord.objects.select_for_update().get(pk=record.pk)
    require_reviewer(record, user)
    record.verification_status = verdict
    record.recorded_by = user
    record.save(update_fields=["verification_status", "recorded_by", "updated_at"])
    close_reviews(record, user)
    refresh_status(record.patient)
    return record


@transaction.atomic
def refer(record, user, data):
    """Not sure: the reviewer refers the client on. The allergy stays suspected (it
    still warns) and the review stays open, in progress, until the result lets them
    confirm or rule it out."""
    record = AllergyRecord.objects.select_for_update().get(pk=record.pk)
    if not is_suspected(record):
        raise ValidationError({"detail": "Only a suspected allergy is referred."})
    require_reviewer(record, user)
    task = open_review(record)
    if task is None:
        raise ValidationError({"detail": "This allergy has no open review."})
    # The destination and reason are written in the referral letter itself
    # (DOC-REF-01), which the screen opens next; this only marks the review.
    to = str(data.get("referred_to") or "").strip() or "Specialist referral letter"
    reason = str(data.get("reason") or "").strip()
    if len(to) > REFER_MAX:
        raise ValidationError({"referred_to": f"Keep this under {REFER_MAX} characters."})
    task.status = "PENDING"
    task.outcome = REFERRED
    task.outcome_note = (f"{to} — {reason}" if reason else to)[:500]
    task.save(update_fields=["status", "outcome", "outcome_note", "updated_at"])
    return task


def close_reviews(record, user):
    """The review is done once the allergy is no longer merely suspected."""
    if is_suspected(record) and record.clinical_status == "ACTIVE":
        return 0
    now = timezone.now()
    outcome = "confirmed" if record.verification_status == "CONFIRMED" else "ruled_out"
    tasks = (
        CareTask.objects.select_for_update()
        .filter(focus_type=FOCUS, focus_id=str(record.pk), status__in=CareTask.OPEN_STATUSES)
        .order_by("pk")
    )
    for task in tasks:
        task.status = "COMPLETED"
        task.completed_at = now
        task.completed_by = user
        task.outcome = outcome
        task.save(update_fields=["status", "completed_at", "completed_by", "outcome", "updated_at"])
    return len(tasks)
