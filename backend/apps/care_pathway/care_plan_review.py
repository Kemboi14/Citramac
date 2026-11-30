"""
Care plan review cycle and progress against goals (owner decision 2026-11-27,
phase 3 of the care-plan / interventions / assignment review).

- **Next review date.** A plan is signed with a next review date in the future
  (`CarePlan.review_date`). When it is due, the episode's care coordinator (else
  whoever signed the plan) sees "Care plan review due" in My Tasks.
- **Review.** A clinician records what the team decided (served
  `care-plan-review-decision`: continue, change, further assessment, prepare to
  close), why, and the next review date. Append-only (`CarePlanReview`). A
  decision to change the plan is carried out by changing it and signing the next
  version; the review never edits a signed version.
- **Progress.** Any clinician records progress against a signed goal (served
  `care-plan-goal-progress`) with a note. Append-only (`CarePlanGoalProgress`);
  the latest entry is the goal's current progress. Ending a goal stays
  `care_plan_delivery.end_goal`.

FHIR R4 (not emitted yet): a review is a `CarePlan` revision note
(`CarePlan.note`) plus a `Provenance`; progress is `Goal.achievementStatus` over
time. VERIFY: the mapping of the local progress codes to HL7's
goal-achievement codes before any are emitted.
"""

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.accounts.practitioner_profile import require_current_licence

from . import facility_time
from .care_plan_delivery import _audit, _coded, _date
from .models import CarePlan, CarePlanGoalProgress, CarePlanReview, EpisodeOfCare
from .services import user_display

PROGRESS = "care-plan-goal-progress"
DECISION = "care-plan-review-decision"


def _today():
    return facility_time.local_date()


def check_review_date(value, field="review_date"):
    """A next review date must be a real date after today."""
    parsed = _date(value, field)
    if parsed is not None and parsed <= _today():
        raise ValidationError({field: "Choose a review date after today."})
    return parsed


def outstanding(plan):
    if plan.review_date is None or plan.review_date <= _today():
        return ["Next review date (after today)"]
    return []


# ── Progress ──────────────────────────────────────────────────────────────────


def progress_row(entry):
    return {
        "id": str(entry.id),
        "status": entry.status,
        "note": entry.note,
        "recorded_by": user_display(entry.recorded_by),
        "recorded_at": entry.recorded_at,
    }


@transaction.atomic
def record_progress(plan, user, goal_id, status, note, source_note_id=None):
    require_current_licence(user)
    goal = plan.goal_rows.filter(pk=goal_id).first()
    if goal is None:
        raise ValidationError({"goal": "This goal is not on the client's care plan."})
    if goal.ended_at or goal.signed_in_version is None:
        raise ValidationError({"goal": "Progress is recorded against a signed, open goal."})
    status = _coded(PROGRESS, status, "status")
    note = str(note or "").strip()
    if len(note) > 2000:
        raise ValidationError({"note": "Keep the note under 2,000 characters."})
    if status != "NOT_ASSESSED" and len(note) < 5:
        raise ValidationError({"note": "Say what the progress is based on."})
    source = None
    if source_note_id:
        from .models import ProgressNote

        source = ProgressNote.objects.filter(
            pk=source_note_id, patient=plan.patient, status="SIGNED"
        ).first()
        if source is None:
            raise ValidationError({"source_note": "Choose a signed note of this client."})
    entry = CarePlanGoalProgress.objects.create(
        source_note=source,
        organization_id=plan.organization_id,
        goal=goal,
        status=status,
        note=note,
        recorded_by=user,
    )
    _audit(
        plan.patient,
        "CARE_PLAN_GOAL_PROGRESS",
        {"goal": str(goal.id), "progress": str(entry.id), "status": status},
    )
    return entry


# ── Review ────────────────────────────────────────────────────────────────────


def review_row(review):
    return {
        "id": str(review.id),
        "plan_version": review.plan_version,
        "decision": review.decision,
        "summary": review.summary,
        "next_review_date": review.next_review_date,
        "reviewed_by": user_display(review.reviewed_by),
        "reviewed_at": review.reviewed_at,
    }


@transaction.atomic
def record_review(plan, user, data):
    require_current_licence(user)
    if not plan.version:
        raise ValidationError({"review": "Sign the care plan before reviewing it."})
    decision = _coded(DECISION, data.get("decision"), "decision")
    summary = str(data.get("summary") or "").strip()
    if len(summary) < 10:
        raise ValidationError({"summary": "Summarise the review (at least 10 characters)."})
    if len(summary) > 4000:
        raise ValidationError({"summary": "Keep the summary under 4,000 characters."})
    next_date = check_review_date(data.get("next_review_date"), "next_review_date")
    if next_date is None and decision != "CLOSE":
        raise ValidationError({"next_review_date": "Choose when the plan is next reviewed."})
    review = CarePlanReview.objects.create(
        organization_id=plan.organization_id,
        care_plan=plan,
        patient=plan.patient,
        plan_version=plan.version,
        decision=decision,
        summary=summary,
        next_review_date=next_date,
        reviewed_by=user,
    )
    plan.review_date = next_date
    plan.updated_by = user
    plan.save(update_fields=["review_date", "updated_by", "updated_at"])
    _audit(
        plan.patient,
        "CARE_PLAN_REVIEWED",
        {"review": str(review.id), "decision": decision, "version": plan.version},
    )
    return review


def reviews_due(user, now):
    """My Tasks items: signed plans in open episodes whose review date has come,
    for the episode's care coordinator, else whoever last signed the plan."""
    today = _today()
    plans = CarePlan.objects.filter(
        version__gt=0,
        review_date__isnull=False,
        review_date__lte=today,
        episode__status__in=EpisodeOfCare.OPEN_STATUSES,
    ).select_related("episode", "patient")
    out = []
    for plan in plans:
        owner = plan.episode.care_manager_id or plan.confirmed_by_id
        if owner != user.pk:
            continue
        due = facility_time.combine_local(plan.review_date)
        out.append(
            {
                "key": f"plan-review:{plan.pk}",
                "category": "Care plan",
                "text": f"Care plan review due (v{plan.version})",
                "link": f"/clinical/clients/{plan.patient_id}/care-plan",
                "due_at": due,
                "overdue": plan.review_date < today,
                "patient_id": str(plan.patient_id),
                "patient": plan.patient.get_full_name(),
                "why": (
                    "You coordinate this client's care"
                    if plan.episode.care_manager_id == user.pk
                    else "You signed this plan"
                ),
            }
        )
    return out
