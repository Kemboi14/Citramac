"""
Medical review (owner decision 2026-12-28): the prescriber's physical-health
review, recorded on its own short form — why it was done, what was found,
whether a physical cause is likely, the outcome and the plan. The plan is the
actions the signature carries out (medical_review_plan.py).

One store: the review is an InterventionRecord (module `medical_review`), so its
history, billing and correction are those of every delivery. The findings are
its `note`, the plan its `next_action`, the outcome in words its `outcome`; the
codes are kept in `medical_review`.

Signing it does the linked work (modules communicate):
- the client's open medical review tasks are completed by it;
- FIT completes the care plan's medical review action, unless the plan still
  has further reviews to deliver;
- RE_REVIEW keeps the action open and raises a dated re-review task;
- TRANSFER keeps the action open and raises an urgent transfer task on the care
  plan's referral action.
Correcting a review recorded in error reopens what it closed.

FHIR R4 (not emitted yet): Procedure (`reasonCode`, `outcome`) with a
ClinicalImpression (`description` the findings, `finding` / `summary` the
physical cause, `note` the plan); the re-review and transfer are Tasks.
VERIFY: SNOMED CT codes for the three value sets before any are emitted.
"""

from datetime import datetime

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import access, episode_scope, facility_time, medical_review_plan
from .models import CarePlanActivity, CareTask, EpisodeOfCare, InterventionRecord

MODULE = "medical_review"
ACTION_KEY = "medical_review"

REASON = "medical-review-reason"
PHYSICAL_CAUSE = "medical-review-physical-cause"
OUTCOME = "medical-review-outcome"

FIT, RE_REVIEW, TRANSFER = "FIT_FOR_CARE_HERE", "TREAT_AND_RE_REVIEW", "TRANSFER"

# The dated re-review is completed only by the next signed review (CareTaskView).
RE_REVIEW_FOCUS = "MEDICAL_RE_REVIEW"
# Section N's urgent medical review and the one the triage signature raises
# share the first code.
REVIEW_TASKS = ("urgent_medical_review", RE_REVIEW_FOCUS.lower())
TRANSFER_TASK = "emergency_transfer"

MAX_TEXT = 4000
MAX_NOTE = 500


def _audit(patient, action, event, **detail):
    write_event(
        patient.organization_id,
        action,
        "client_registry.patient",
        patient.id,
        {"event": event, **detail},
    )


def _values(data, patient, episode):
    """The form, checked: every problem is reported at once, by field."""
    from .services import concept_labels

    labels = concept_labels()
    errors, out = {}, {}
    for field, valueset, message in (
        ("reason", REASON, "Choose why the review was done."),
        ("physical_cause", PHYSICAL_CAUSE, "Say whether a physical cause is likely."),
        ("outcome", OUTCOME, "Choose the outcome of the review."),
    ):
        code = data.get(field)
        label = labels.get((valueset, code)) if isinstance(code, str) else None
        if label is None:
            errors[field] = message
        out[field], out[f"{field}_label"] = code, label
    for field, limit, message in (
        ("findings", MAX_TEXT, "Record the symptoms and examination findings."),
        ("impression", MAX_NOTE, ""),
    ):
        value = data.get(field)
        text = value.strip() if isinstance(value, str) else ""
        if message and len(text) < 5:
            errors[field] = message
        elif len(text) > limit:
            errors[field] = f"Keep this under {limit} characters."
        out[field] = text
    out["re_review_at"] = None
    if out["outcome"] == RE_REVIEW:
        try:
            due = facility_time.make_local_aware(
                datetime.fromisoformat(str(data.get("re_review_at") or ""))
            )
        except ValueError:
            errors["re_review_at"] = "Enter when the client is to be re-reviewed."
        else:
            if due <= timezone.now():
                errors["re_review_at"] = "The re-review must be in the future."
            out["re_review_at"] = due
    try:
        out["plan"] = medical_review_plan.clean(
            data.get("plan"),
            patient,
            episode,
            required=out["outcome"] == RE_REVIEW,
            transfer=out["outcome"] == TRANSFER,
        )
    except ValidationError as exc:
        errors.update(exc.detail)
    if errors:
        raise ValidationError(errors)
    return out


def _outcome_text(values):
    text = values["outcome_label"]
    if values["re_review_at"]:
        text += f" by {facility_time.local_format(values['re_review_at'], '%d %b %Y %H:%M')}"
    text += f". Physical cause: {values['physical_cause_label'].lower()}"
    return f"{text} — {values['impression']}" if values["impression"] else text


def _open_review_tasks(patient, episode):
    return episode_scope.in_current_episode(
        CareTask.objects.filter(
            patient=patient, action_code__in=REVIEW_TASKS, status__in=CareTask.OPEN_STATUSES
        ),
        patient,
        episode=episode,
    )


def _action(episode):
    """The episode's medical review action, or None."""
    return (
        CarePlanActivity.objects.filter(care_plan__episode=episode, action_key=ACTION_KEY)
        .exclude(decision="DECLINED")
        .first()
    )


def _raise_re_review(record, activity, values, user):
    return CareTask.objects.create(
        organization_id=record.organization_id,
        patient=record.patient,
        episode=record.episode,
        action_code=RE_REVIEW_FOCUS.lower(),
        action_label="Medical re-review",
        action_detail=record.next_action,
        owner=(user.get_full_name() or str(user))[:150],
        assignee=user,
        created_by=user,
        priority="urgent",
        due_at=values["re_review_at"],
        focus_type=RE_REVIEW_FOCUS,
        care_plan_activity=activity,
    )


def _raise_transfer(record, values, user):
    """The transfer, on the care plan's referral action. One already open in
    this episode is that transfer: a second is not raised."""
    from . import care_plan, services, triage_care_plan

    patient, episode = record.patient, record.episode
    details = values["plan"]["transfer"]
    label = f"Transfer to {details['destination']}"[:255]
    existing = episode_scope.in_current_episode(
        CareTask.objects.filter(
            patient=patient, action_code=TRANSFER_TASK, status__in=CareTask.OPEN_STATUSES
        ),
        patient,
        episode=episode,
    ).first()
    if existing:
        existing.action_label, existing.action_detail = label, details["reason"]
        existing.priority = details["urgency"]
        existing.save(update_fields=["action_label", "action_detail", "priority", "updated_at"])
        return existing
    task = CareTask.objects.create(
        organization_id=record.organization_id,
        patient=patient,
        episode=episode,
        action_code=TRANSFER_TASK,
        action_label=label,
        action_detail=details["reason"],
        owner=(user.get_full_name() or str(user))[:150],
        assignee=user,
        created_by=user,
        priority=details["urgency"],
        due_at=timezone.now(),
    )
    plan = services.writable_care_plan(patient, user)
    if not plan.activities.filter(action_key="referral").exclude(decision="DECLINED").exists():
        # Urgent, or higher where the record already recommends it.
        rec = care_plan.recommend(patient).get("referral")
        priority = "ORANGE"
        if rec and care_plan.RANK[rec["priority"]] < care_plan.RANK[priority]:
            priority = rec["priority"]
        care_plan.decide_action(plan, user, "referral", "ADDED", priority=priority)
    triage_care_plan.link_tasks_to_episode(
        episode, patient, [(task, [])], user, source="medical review"
    )
    return task


@transaction.atomic
def sign(patient, user, data):
    """Record a completed medical review and do the work it implies."""
    from apps.accounts.practitioner_profile import require_current_licence

    from . import intervention_catalogue, services

    access.require(user, access.PRESCRIBE)
    require_current_licence(user)
    request_id = str(data.get("client_request_id") or "").strip()[:64]
    if not request_id:
        raise ValidationError({"client_request_id": "Reload the page and try again."})
    # Locks the episode: two signatures at once are taken one after the other.
    episode = (
        EpisodeOfCare.objects.select_for_update()
        .filter(patient=patient, status__in=EpisodeOfCare.OPEN_STATUSES)
        .order_by("-period_start")
        .first()
    )
    if episode is None:
        raise services.StateConflict(
            "This client has no open episode of care. Start a new episode before a medical review."
        )
    repeated = InterventionRecord.objects.filter(
        patient=patient, module=MODULE, medical_review__client_request_id=request_id
    ).first()
    if repeated:
        return repeated
    values = _values(data, patient, episode)

    activity = _action(episode)
    if activity:
        activity = CarePlanActivity.objects.select_for_update().get(pk=activity.pk)
    delivered = (
        InterventionRecord.objects.filter(activity=activity, voided_at__isnull=True).count()
        if activity
        else 0
    )
    more_planned = bool(
        activity and activity.planned_sessions and delivered + 1 < activity.planned_sessions
    )
    completes = bool(activity and values["outcome"] == FIT and not more_planned)
    was_open = bool(activity and activity.status != "COMPLETED")

    now = timezone.now()
    closed = list(_open_review_tasks(patient, episode).select_for_update())
    for task in closed:
        task.status = "COMPLETED"
        task.outcome = values["outcome"]
        task.completed_at = now
        task.completed_by = user
        task.save(update_fields=["status", "outcome", "completed_at", "completed_by", "updated_at"])
    linked_open = (
        list(
            activity.triage_tasks.filter(status__in=CareTask.OPEN_STATUSES).values_list(
                "pk", flat=True
            )
        )
        if activity
        else []
    )

    service = intervention_catalogue.billing_service_for(MODULE)
    record = services.record_intervention(
        user,
        patient,
        {
            "module": MODULE,
            "intervention": f"Medical review — {values['reason_label']}"[:255],
            "performed_at": now,
            "note": values["findings"],
            "outcome": _outcome_text(values),
            "completes_activity": completes,
            "keeps_activity_open": values["outcome"] != FIT,
            "billable": service is not None,
            "billing_service": service,
            "auto_link": False,
        },
        activity=activity,
    )
    done = medical_review_plan.carry_out(record, values["plan"], user, values["reason_label"])
    record.next_action = medical_review_plan.as_text(done, values["plan"])
    raised = None
    if values["outcome"] == RE_REVIEW:
        raised = _raise_re_review(record, activity, values, user)
    elif values["outcome"] == TRANSFER:
        raised = _raise_transfer(record, values, user)
    if raised:
        due = facility_time.local_format(raised.due_at, "%d %b %Y %H:%M")
        done.append(
            {
                "kind": values["outcome"],
                "text": (
                    f"Medical re-review — {raised.owner}, by {due}"
                    if values["outcome"] == RE_REVIEW
                    else raised.action_label
                ),
                "tasks": [str(raised.pk)],
            }
        )
    also_closed = CareTask.objects.filter(pk__in=linked_open, status="COMPLETED").values_list(
        "pk", flat=True
    )
    record.medical_review = {
        "client_request_id": request_id,
        "reason": values["reason"],
        "physical_cause": values["physical_cause"],
        "impression": values["impression"],
        "outcome": values["outcome"],
        "re_review_at": values["re_review_at"].isoformat() if values["re_review_at"] else None,
        "plan": {"actions": done, "note": values["plan"]["note"]},
        # What this signature changed, so a correction can undo it.
        "closed_tasks": [str(t.pk) for t in closed] + [str(pk) for pk in also_closed],
        "completed_action": bool(
            was_open
            and CarePlanActivity.objects.filter(pk=activity.pk, status="COMPLETED").exists()
        ),
        "raised_task": str(raised.pk) if raised else None,
    }
    record.save(update_fields=["medical_review", "next_action", "updated_at"])
    _audit(
        patient,
        AuditLogEntry.ACTION_CREATE,
        "MEDICAL_REVIEW_SIGNED",
        record=str(record.pk),
        outcome=values["outcome"],
        closed_tasks=record.medical_review["closed_tasks"],
        raised_task=record.medical_review["raised_task"],
    )
    return record


def corrected(record, user):
    """The review was recorded in error: what it closed is open work again,
    unless a later review in the episode stands or the episode has ended. A
    task or order its plan raised stays, to be settled where it is done."""
    review = record.medical_review or {}
    if not review or record.episode is None:
        return
    if record.episode.status not in EpisodeOfCare.OPEN_STATUSES:
        return
    later = InterventionRecord.objects.filter(
        episode=record.episode,
        module=MODULE,
        voided_at__isnull=True,
        performed_at__gt=record.performed_at,
    )
    if later.exists():
        return
    reopened = []
    for task in CareTask.objects.select_for_update().filter(
        pk__in=review.get("closed_tasks", []), status="COMPLETED"
    ):
        task.status, task.outcome = "PENDING", ""
        task.completed_at = task.completed_by = None
        task.save(update_fields=["status", "outcome", "completed_at", "completed_by", "updated_at"])
        reopened.append(str(task.pk))
    if review.get("completed_action") and record.activity_id:
        CarePlanActivity.objects.filter(pk=record.activity_id, status="COMPLETED").update(
            status="ACTIVE", updated_at=timezone.now()
        )
    _audit(
        record.patient,
        AuditLogEntry.ACTION_UPDATE,
        "MEDICAL_REVIEW_CORRECTED",
        record=str(record.pk),
        reopened_tasks=reopened,
    )


def diagnosis_rows(patient):
    """The episode's diagnoses, primary first then newest; never one ruled out
    or entered in error."""
    from apps.clinical_encounter.models import DiagnosisCode

    rows = (
        episode_scope.in_current_episode(
            DiagnosisCode.objects.filter(encounter__patient=patient),
            patient,
            "encounter__episode",
        )
        .exclude(verification_status__in=DiagnosisCode.NOT_ASSERTED)
        .select_related("icd11_code")
        .order_by("-is_primary", "-noted_at")
    )
    return [
        {
            "id": str(row.pk),
            "noted_at": row.noted_at.isoformat(),
            "primary": row.is_primary,
            "certainty": row.get_verification_status_display(),
            "code": row.shown_code,
            "name": row.shown_label,
            "status": row.get_status_display(),
        }
        for row in rows
    ]
