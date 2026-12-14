"""
Care plan goals and who delivers each action (owner decision 2026-11-27).

The care plan states *what the client should achieve* (goals) and *what will be
done towards it* (actions). Each action names the goals it serves, the one
clinician responsible for delivering it, anyone else taking part, and how often.
Responsibility is held per action: being on the care team does not make anyone
responsible for an action.

FHIR R4 (not emitted yet):
- a goal is a ``Goal`` (subject = the patient, ``category`` = the served
  ``care-plan-goal-category`` code, ``description.text``, ``target.dueDate``,
  ``lifecycleStatus``), referenced from ``CarePlan.goal``;
- an action is a ``CarePlan.activity``: ``detail.goal`` → its Goals,
  ``detail.performer`` → the responsible clinician then the participants,
  ``detail.scheduledTiming`` from the ``care-plan-frequency`` code.
VERIFY: SNOMED CT codes for the goal categories before any are emitted.

Scope of practice: an action can only be given to clinical staff who can open
the episode's branch *and* hold the permission that action's work needs
(``SCOPE``). The server refuses anyone else; the picker only offers them.

Who may change an assignment: while the action is unsigned, whoever may write
the plan. Once it is signed, the episode's care coordinator, a holder of
``clinical.care_team.assign`` or the Org Admin, with a reason. Every change is
an audit event and the new clinician is told in-app.
"""

from datetime import date

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission, is_org_admin, users_with_permission
from apps.notifications.dispatch import notify
from apps.notifications.models import Notification
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import task_assignees
from .models import CarePlanGoal
from .services import _valid_codes, user_display

CARE = "clinical.care.record"
PRESCRIBE = "clinical.medication.prescribe"
DELIVER_THERAPY = "clinical.psychotherapy.deliver"
ASSIGN = "clinical.care_team.assign"

GOAL_CATEGORY = "care-plan-goal-category"
GOAL_OUTCOME = "care-plan-goal-outcome"
FREQUENCY = "care-plan-frequency"

# Catalogue action → the permission its responsible clinician must hold, with
# the words the picker shows. Anything not listed needs clinical.care.record.
SCOPE = {
    "psych_review": (PRESCRIBE, "a prescriber"),
    "medical_review": (PRESCRIBE, "a prescriber"),
    "therapy": (DELIVER_THERAPY, "someone who delivers psychotherapy"),
    "family": (DELIVER_THERAPY, "someone who delivers psychotherapy"),
    "sud_counselling": (DELIVER_THERAPY, "a counsellor or therapist"),
}


def _audit(patient, event, detail):
    write_event(
        patient.organization_id,
        AuditLogEntry.ACTION_UPDATE,
        "client_registry.patient",
        patient.id,
        {"event": event, **detail},
    )


def _coded(valueset_id, value, field):
    value = str(value or "").strip()
    if value not in _valid_codes(valueset_id):
        raise ValidationError({field: "Choose an option from the list."})
    return value


def _date(value, field):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError({field: "Enter a date."}) from exc


# ── Goals ─────────────────────────────────────────────────────────────────────


def live_goals(plan):
    return plan.goal_rows.filter(ended_at__isnull=True)


def goal_row(goal):
    return {
        "id": str(goal.id),
        "category": goal.category,
        "description": goal.description,
        "expected_outcome": goal.expected_outcome,
        "target_date": goal.target_date,
        "signed": goal.signed_in_version is not None,
        "signed_in_version": goal.signed_in_version,
        "created_by": user_display(goal.created_by),
        "created_at": goal.created_at,
        "ended_at": goal.ended_at,
        "ended_by": user_display(goal.ended_by),
        "outcome": goal.outcome,
        "end_reason": goal.end_reason,
        "action_keys": sorted(a.action_key for a in goal.activities.all() if a.action_key),
        # Newest first (care_plan_review): the first entry is the goal's current progress.
        "progress": [
            {
                "id": str(p.id),
                "status": p.status,
                "note": p.note,
                "recorded_by": user_display(p.recorded_by),
                "recorded_at": p.recorded_at,
                "source_note": str(p.source_note_id) if p.source_note_id else None,
            }
            for p in goal.progress.all()
        ],
    }


def _goal_values(data, partial=False):
    values = {}
    if not partial or "category" in data:
        values["category"] = _coded(GOAL_CATEGORY, data.get("category"), "category")
    if not partial or "description" in data:
        text = str(data.get("description") or "").strip()
        if len(text) < 5:
            raise ValidationError({"description": "Describe the goal (at least 5 characters)."})
        if len(text) > 500:
            raise ValidationError({"description": "Keep the goal under 500 characters."})
        values["description"] = text
    if not partial or "expected_outcome" in data:
        text = str(data.get("expected_outcome") or "").strip()
        if len(text) > 500:
            raise ValidationError({"expected_outcome": "Keep it under 500 characters."})
        values["expected_outcome"] = text
    if not partial or "target_date" in data:
        values["target_date"] = _date(data.get("target_date"), "target_date")
    return values


@transaction.atomic
def add_goal(plan, user, data):
    goal = CarePlanGoal.objects.create(
        organization_id=plan.organization_id,
        care_plan=plan,
        patient=plan.patient,
        created_by=user,
        **_goal_values(data),
    )
    _audit(plan.patient, "CARE_PLAN_GOAL_ADDED", {"goal": str(goal.id), "plan": str(plan.id)})
    return goal


def _goal(plan, goal_id):
    goal = plan.goal_rows.filter(pk=goal_id).first()
    if goal is None:
        raise ValidationError({"goal": "This goal is not on the client's care plan."})
    return goal


@transaction.atomic
def edit_goal(plan, user, goal_id, data):
    """Only a draft goal is edited. A signed one is ended and replaced, so the
    signed version always reads as it was signed."""
    goal = _goal(plan, goal_id)
    if goal.signed_in_version is not None or goal.ended_at:
        raise ValidationError(
            {
                "goal": "This goal is part of a signed plan. End it with its outcome and add a new one."
            }
        )
    for field, value in _goal_values(data, partial=True).items():
        setattr(goal, field, value)
    goal.save()
    _audit(plan.patient, "CARE_PLAN_GOAL_EDITED", {"goal": str(goal.id)})
    return goal


@transaction.atomic
def remove_goal(plan, user, goal_id):
    """Delete a draft goal; a signed one can only be ended."""
    goal = _goal(plan, goal_id)
    if goal.signed_in_version is not None:
        raise ValidationError(
            {"goal": "This goal is part of a signed plan. End it with its outcome instead."}
        )
    goal.activities.clear()
    goal.delete()
    _audit(plan.patient, "CARE_PLAN_GOAL_REMOVED", {"goal": str(goal_id)})


@transaction.atomic
def end_goal(plan, user, goal_id, outcome, reason):
    from apps.accounts.practitioner_profile import require_current_licence

    require_current_licence(user)
    goal = _goal(plan, goal_id)
    if goal.ended_at:
        raise ValidationError({"goal": "This goal has already been ended."})
    if goal.signed_in_version is None:
        raise ValidationError({"goal": "A draft goal is removed, not ended."})
    goal.outcome = _coded(GOAL_OUTCOME, outcome, "outcome")
    reason = str(reason or "").strip()
    if len(reason) < 5:
        raise ValidationError({"reason": "Say why the goal is being ended."})
    goal.end_reason = reason[:500]
    goal.ended_at = timezone.now()
    goal.ended_by = user
    goal.save()
    _audit(
        plan.patient,
        "CARE_PLAN_GOAL_ENDED",
        {"goal": str(goal.id), "outcome": goal.outcome},
    )
    return goal


# ── Who delivers each action ─────────────────────────────────────────────────


def scope_for(activity):
    return SCOPE.get(activity.action_key, (CARE, "clinical staff"))


def eligible_people(plan, activity):
    """[{"id", "name"}] — clinical staff at the episode's branch whose role
    covers this action."""
    permission, _ = scope_for(activity)
    staff = task_assignees.people_at_branch(plan.organization_id, plan.episode.branch_id)
    if permission == CARE:
        return staff
    allowed = {
        str(pk)
        for pk in users_with_permission([permission], plan.organization_id).values_list(
            "pk", flat=True
        )
    }
    return [p for p in staff if p["id"] in allowed]


def is_eligible(plan, activity, user_id):
    return any(p["id"] == str(user_id) for p in eligible_people(plan, activity))


def can_reassign_signed(user, plan):
    return (
        is_org_admin(user)
        or has_permission(user, ASSIGN)
        or (plan.episode.care_manager_id is not None and plan.episode.care_manager_id == user.pk)
    )


def is_signed(activity):
    return activity.due_at is not None


def _notify(activity, user, by):
    if user is None or user.pk == by.pk:
        return
    patient = activity.care_plan.patient
    notify(
        [user],
        category=Notification.CATEGORY_CARE_TASK,
        # The intervention's name stays out of the preview (it can reveal
        # substance-use or psychiatric care); the action page shows it.
        title="Intervention assigned",
        body=f"An intervention on the care plan was assigned to you by {user_display(by)}.",
        subject_label=patient.get_full_name(),
        module="Care plan",
        dedupe_key=f"care-plan-action:{activity.pk}:{user.pk}",
        organization_id=patient.organization_id,
        link=(
            f"/clinical/clients/{patient.pk}/actions/{activity.action_key}"
            if activity.action_key
            else f"/clinical/clients/{patient.pk}/care-plan"
        ),
    )


@transaction.atomic
def assign(plan, user, activity, data):
    """Set an action's goals, responsible clinician, participants and frequency.

    Only the keys present in `data` change. Changing a *signed* action's
    responsible clinician needs a coordinator / assigner and a reason."""
    from apps.accounts.models import User

    if activity.decision == "DECLINED":
        raise ValidationError({"action": "A declined action has no one delivering it."})
    signed = is_signed(activity)
    changes = {}

    if "goals" in data:
        wanted = {str(g) for g in (data.get("goals") or [])}
        goals = list(live_goals(plan).filter(pk__in=wanted))
        if len(goals) != len(wanted):
            raise ValidationError({"goals": "Choose goals that are on this care plan."})
        before = {str(g.pk) for g in activity.goals.all()}
        if before != wanted:
            activity.goals.set(goals)
            changes["goals"] = sorted(wanted)

    if "responsible" in data:
        wanted = str(data.get("responsible") or "").strip()
        current = str(activity.responsible_id) if activity.responsible_id else ""
        if wanted != current:
            if signed:
                if not can_reassign_signed(user, plan):
                    raise PermissionDenied(
                        "Only the care coordinator, staff allowed to assign care teams or the "
                        "Org Admin can reassign an action in a signed plan."
                    )
                reason = str(data.get("reason") or "").strip()
                if len(reason) < 5:
                    raise ValidationError({"reason": "Say why the action is being reassigned."})
                changes["reason"] = reason[:500]
            if not wanted:
                if signed:
                    raise ValidationError(
                        {"responsible": "A signed action always has someone responsible."}
                    )
                activity.responsible = None
            else:
                if not is_eligible(plan, activity, wanted):
                    _, words = scope_for(activity)
                    raise ValidationError(
                        {"responsible": f"{activity.title} needs {words} who works at this branch."}
                    )
                activity.responsible = User.objects.get(pk=wanted)
            changes["responsible"] = {"from": current or None, "to": wanted or None}
            if signed and activity.responsible_id:
                # Open checklist steps follow the action to its new clinician.
                activity.tasks.filter(done_at__isnull=True).update(
                    assignee_id=activity.responsible_id
                )

    if "participants" in data:
        wanted = {str(p) for p in (data.get("participants") or []) if p}
        staff = {
            p["id"]
            for p in task_assignees.people_at_branch(plan.organization_id, plan.episode.branch_id)
        }
        if not wanted <= staff:
            raise ValidationError(
                {"participants": "Choose clinical staff who work at this branch."}
            )
        before = {str(p) for p in activity.participants.values_list("pk", flat=True)}
        if wanted != before:
            activity.participants.set(list(wanted))
            changes["participants"] = sorted(wanted)

    if "frequency" in data:
        value = str(data.get("frequency") or "")
        activity.frequency = _coded(FREQUENCY, value, "frequency") if value else ""
        changes["frequency"] = activity.frequency

    if "planned_sessions" in data:
        raw = data.get("planned_sessions")
        if raw in (None, ""):
            activity.planned_sessions = None
        else:
            try:
                count = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValidationError({"planned_sessions": "Enter a whole number."}) from exc
            if not 1 <= count <= 100:
                raise ValidationError({"planned_sessions": "Enter between 1 and 100 sessions."})
            activity.planned_sessions = count
        changes["planned_sessions"] = activity.planned_sessions

    if changes:
        activity.save()
        if "planned_sessions" in changes:
            from . import therapy

            therapy.sync_planned_from_activity(activity)
        _audit(
            plan.patient,
            "CARE_PLAN_ACTION_ASSIGNED",
            {"activity": str(activity.pk), "action": activity.action_key, **changes},
        )
        if "responsible" in changes:
            _notify(activity, activity.responsible, user)
    return activity


def assignment_row(plan, activity, user):
    """What the plan screen shows and offers for one action."""
    _, words = scope_for(activity)
    signed = is_signed(activity)
    may_change = not signed or can_reassign_signed(user, plan)
    return {
        "goal_ids": [str(g.pk) for g in activity.goals.all()],
        "responsible": (
            {"id": str(activity.responsible_id), "name": user_display(activity.responsible)}
            if activity.responsible_id
            else None
        ),
        "participants": [
            {"id": str(u.pk), "name": user_display(u)} for u in activity.participants.all()
        ],
        "frequency": activity.frequency,
        "planned_sessions": activity.planned_sessions,
        "scope": words,
        "can_reassign": may_change,
        "reassign_needs_reason": signed,
        "eligible": eligible_people(plan, activity) if may_change else [],
    }


def outstanding(plan, live):
    """Items the plan cannot be signed without: at least one goal, and each
    catalogue action linked to a goal with an eligible clinician responsible."""
    items = []
    if not live_goals(plan).exists():
        items.append("At least one treatment goal")
    for activity in live:
        # A completed action needs nothing more; its goals may since have ended.
        if not activity.action_key or activity.status == "COMPLETED":
            continue
        if not activity.goals.filter(ended_at__isnull=True).exists():
            items.append(f"Link {activity.title} to a goal")
        if not activity.responsible_id:
            items.append(f"Name who is responsible for {activity.title}")
        elif not is_eligible(plan, activity, activity.responsible_id):
            _, words = scope_for(activity)
            items.append(
                f"{user_display(activity.responsible)} can't be responsible for "
                f"{activity.title} — it needs {words}"
            )
    return items


def snapshot(plan, live):
    """What a signed version records about goals and delivery."""
    return {
        "goal_rows": [
            {
                "id": str(g.id),
                "category": g.category,
                "description": g.description,
                "expected_outcome": g.expected_outcome,
                "target_date": g.target_date.isoformat() if g.target_date else "",
            }
            for g in live_goals(plan)
        ],
        "delivery": {
            a.action_key: {
                "goals": [str(g.pk) for g in a.goals.all()],
                "responsible": user_display(a.responsible),
                "responsible_id": str(a.responsible_id) if a.responsible_id else "",
                "participants": [user_display(u) for u in a.participants.all()],
                "frequency": a.frequency,
                "planned_sessions": a.planned_sessions,
            }
            for a in live
            if a.action_key
        },
    }


def mark_signed(plan, live, by):
    """At signing: stamp new goals with the version and give unassigned open
    checklist steps to the action's responsible clinician."""
    plan.goal_rows.filter(ended_at__isnull=True, signed_in_version__isnull=True).update(
        signed_in_version=plan.version
    )
    for activity in live:
        if activity.responsible_id:
            activity.tasks.filter(done_at__isnull=True, assignee__isnull=True).update(
                assignee_id=activity.responsible_id
            )


# ── My work: the interventions a clinician is responsible for ───────────────


def _my_activities(user):
    from .models import CarePlanActivity, EpisodeOfCare

    return (
        CarePlanActivity.objects.filter(
            responsible=user,
            due_at__isnull=False,
            care_plan__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
        )
        .exclude(decision="DECLINED")
        .select_related("care_plan__patient")
    )


def _state(activity, delivered):
    if activity.status == "COMPLETED":
        return "completed"
    return "in_progress" if delivered else "assigned"


def _delivered_ids(activities):
    from .models import InterventionRecord

    return set(
        InterventionRecord.objects.filter(
            activity__in=activities, voided_at__isnull=True
        ).values_list("activity_id", flat=True)
    )


def my_interventions(user, now):
    """My Tasks items: each open action of a signed plan in an open episode
    that this clinician is responsible for."""
    from .intervention_catalogue import modules_for_activity

    activities = list(_my_activities(user).exclude(status="COMPLETED").prefetch_related("goals"))
    delivered = _delivered_ids(activities)
    out = []
    for a in activities:
        patient = a.care_plan.patient
        modules = modules_for_activity(a)
        link = (
            f"/clinical/clients/{patient.pk}/actions/{a.action_key}"
            if a.action_key
            else f"/clinical/clients/{patient.pk}/interventions"
            + (f"?module={modules[0]}" if modules else "")
        )
        goals = "; ".join(g.description for g in a.goals.all() if g.ended_at is None)
        state = _state(a, a.pk in delivered)
        out.append(
            {
                "key": f"plan-action:{a.pk}",
                "category": "Intervention",
                "text": a.title + (f" — {goals}" if goals else ""),
                "link": link,
                "due_at": a.due_at,
                "overdue": bool(a.due_at < now and a.priority != "GREEN"),
                "patient_id": str(patient.pk),
                "patient": patient.get_full_name(),
                "why": "You are responsible",
                "state": state,
            }
        )
    return out


def my_intervention_counts(user):
    """{"assigned", "in_progress", "completed"} over the open episodes."""
    activities = list(_my_activities(user))
    delivered = _delivered_ids(activities)
    counts = {"assigned": 0, "in_progress": 0, "completed": 0}
    for a in activities:
        counts[_state(a, a.pk in delivered)] += 1
    return counts


# ── Booking an action's sessions ─────────────────────────────────────────────


@transaction.atomic
def book_session(plan, user, activity, data):
    """Book a session of a signed action with its responsible clinician
    (R4 Appointment, basedOn the CarePlan activity). Idempotent on
    `client_request_id` (services.book_follow_up)."""
    from .services import book_follow_up

    if not is_signed(activity):
        raise ValidationError(
            {"action": "Sign the care plan before booking this action's sessions."}
        )
    if activity.status == "COMPLETED":
        raise ValidationError({"action": "This action is completed."})
    if not activity.responsible_id:
        raise ValidationError({"action": "Name who is responsible for this action first."})
    appointment = book_follow_up(
        user,
        plan.patient,
        {
            "reason": "CARE_PLAN_SESSION",
            "scheduled_for": data.get("scheduled_for"),
            "duration_minutes": data.get("duration_minutes") or 30,
            "mode": data.get("mode") or "IN_PERSON",
            "notes": str(data.get("notes") or "")[:500],
            "provider": str(activity.responsible_id),
            "client_request_id": data.get("client_request_id") or "",
        },
        episode=plan.episode,
    )
    if appointment.care_plan_activity_id is None:
        appointment.care_plan_activity = activity
        appointment.appointment_type = activity.title
        appointment.save(update_fields=["care_plan_activity", "appointment_type", "updated_at"])
    _audit(
        plan.patient,
        "CARE_PLAN_SESSION_BOOKED",
        {"activity": str(activity.pk), "appointment": str(appointment.pk)},
    )
    return appointment


# ── Primary clinician and formulation (2026-11-27, items 1b and 2) ───────────


def primary_candidates(plan):
    """Prescribers who can open the episode's branch."""
    staff = task_assignees.people_at_branch(plan.organization_id, plan.episode.branch_id)
    allowed = {
        str(pk)
        for pk in users_with_permission([PRESCRIBE], plan.organization_id).values_list(
            "pk", flat=True
        )
    }
    return [p for p in staff if p["id"] in allowed]


def set_primary_clinician(plan, user, user_id):
    wanted = str(user_id or "").strip()
    if wanted and not any(p["id"] == wanted for p in primary_candidates(plan)):
        raise ValidationError(
            {"primary_clinician": "Choose a prescriber who works at this branch."}
        )
    old = str(plan.primary_clinician_id) if plan.primary_clinician_id else None
    plan.primary_clinician_id = wanted or None
    if old != (wanted or None):
        _audit(
            plan.patient,
            "CARE_PLAN_PRIMARY_CLINICIAN_SET",
            {"plan": str(plan.pk), "from": old, "to": wanted or None},
        )


def formulation(plan):
    """The formulation shown on the plan: the latest signed psychiatric
    assessment's (one store, read-time), else the plan's own short text."""
    from . import psychiatry_module
    from .models import ProgressNote

    note = (
        ProgressNote.objects.filter(
            patient=plan.patient, note_type=psychiatry_module.NOTE_TYPE, status="SIGNED"
        )
        .select_related("author")
        .order_by("-signed_at")
        .first()
    )
    if note is not None:
        structured = (note.data or {}).get("structured") or {}
        text = psychiatry_module._formulation_diagnosis_to_text(structured.get("form"))
        legacy = structured.get("formulation")
        if not text and isinstance(legacy, str):
            text = legacy.strip()
        if text:
            return {
                "source": "psychiatric_assessment",
                "text": text,
                "author": user_display(note.author),
                "at": note.signed_at,
            }
    return {"source": "plan", "text": plan.formulation, "author": "", "at": None}


# ── One intervention, everything about it (2026-11-27, item 3) ───────────────


def intervention_view(plan, activity, user):
    """Read-time: what the clinician delivering this action needs on one page —
    the client, the approved plan, the goals it serves (with progress), what is
    expected, previous deliveries, booked sessions and recent signed notes."""
    from django.utils import timezone

    from apps.client_registry.models import Appointment

    from .intervention_catalogue import modules_for_activity
    from .models import InterventionRecord, ProgressNote
    from .services import concept_labels

    labels = concept_labels()
    patient = plan.patient
    modules = modules_for_activity(activity)
    deliveries = (
        InterventionRecord.objects.filter(activity=activity, voided_at__isnull=True)
        .select_related("provider")
        .order_by("-performed_at")[:50]
    )
    sessions = (
        Appointment.objects.filter(care_plan_activity=activity)
        .exclude(status="CANCELLED")
        .select_related("provider")
        .order_by("-scheduled_for")[:20]
    )
    notes = (
        ProgressNote.objects.filter(patient=patient, status="SIGNED")
        .exclude(note_type="CARE_PLAN")
        .select_related("author")
        .order_by("-signed_at")[:10]
    )
    return {
        "client": {
            "id": str(patient.pk),
            "name": patient.get_full_name(),
            "citramac_number": patient.citramac_number,
            "date_of_birth": patient.date_of_birth,
            "gender": patient.gender,
        },
        "plan": {
            "version": plan.version,
            "signed_at": plan.confirmed_at,
            "signed_by": user_display(plan.confirmed_by),
            "primary_clinician": user_display(plan.primary_clinician),
            "coordinator": user_display(plan.episode.care_manager),
            "review_date": plan.review_date,
            "formulation": formulation(plan),
        },
        "action": {
            "key": activity.action_key,
            "title": activity.title,
            "status": activity.status,
            "status_display": activity.get_status_display(),
            "priority": activity.priority,
            "instructions": activity.instructions,
            "frequency": activity.frequency,
            "planned_sessions": activity.planned_sessions,
            "due_at": activity.due_at,
            "you_are_responsible": activity.responsible_id == user.pk,
            "closing_goals": [
                {"id": str(g.pk), "description": g.description} for g in closing_goals(activity)
            ],
            "can_complete": activity.status != "COMPLETED"
            and is_signed(activity)
            and can_complete(user, plan, activity),
            **assignment_row(plan, activity, user),
            "tasks": [
                {"label": t.label, "assignee": user_display(t.assignee), "done_at": t.done_at}
                for t in activity.tasks.select_related("assignee")
            ],
        },
        "modules": [
            {"code": code, "name": labels.get(("intervention-module", code), code)}
            for code in modules
        ],
        "goals": [goal_row(g) for g in activity.goals.filter(ended_at__isnull=True)],
        "deliveries": [
            {
                "id": str(r.pk),
                "at": r.performed_at,
                "by": user_display(r.provider),
                "what": r.intervention,
                "note": r.note,
                "response": r.response,
                "outcome": r.outcome,
                "next_action": r.next_action,
                "completes": r.completes_activity,
            }
            for r in deliveries
        ],
        "sessions": [
            {
                "id": str(a.pk),
                "at": a.scheduled_for,
                "with": user_display(a.provider),
                "status": a.status,
                "upcoming": a.scheduled_for >= timezone.now() and a.status == "SCHEDULED",
            }
            for a in sessions
        ],
        "recent_notes": [
            {
                "id": str(n.pk),
                "type": n.note_type,
                "at": n.signed_at,
                "author": user_display(n.author),
                "you_wrote": n.author_id == user.pk,
            }
            for n in notes
        ],
    }


# ── Completing an action (2026-11-27) ────────────────────────────────────────


def can_complete(user, plan, activity):
    return (
        activity.responsible_id == user.pk
        or plan.primary_clinician_id == user.pk
        or plan.episode.care_manager_id == user.pk
        or can_reassign_signed(user, plan)
    )


def closing_goals(activity):
    """The live, signed goals this action is the last open work for."""
    out = []
    for goal in activity.goals.filter(ended_at__isnull=True, signed_in_version__isnull=False):
        others = (
            goal.activities.exclude(pk=activity.pk)
            .exclude(decision="DECLINED")
            .exclude(status="COMPLETED")
        )
        if not others.exists():
            out.append(goal)
    return out


KEEP_OPEN = "KEEP_OPEN"


@transaction.atomic
def complete_action(plan, user, activity, summary, goal_outcomes=None):
    """Close an action whose work is done — for any module, including those
    whose deliveries are signed session notes (psychotherapy, family therapy),
    which never complete an action themselves. The closing summary is a signed
    care-plan note on the action (the existing store); the open checklist steps
    and triage tasks close with it. R4: CarePlan.activity.detail.status
    `completed`."""
    from apps.accounts.practitioner_profile import require_current_licence

    from .models import ProgressNote
    from .services import clinical_encounter_for
    from .triage_care_plan import work_recorded

    activity.refresh_from_db(from_queryset=type(activity).objects.select_for_update())
    if not is_signed(activity):
        raise ValidationError({"action": "Sign the care plan before completing its actions."})
    if activity.status == "COMPLETED":
        raise ValidationError({"action": "This action is already completed."})
    if not can_complete(user, plan, activity):
        raise PermissionDenied(
            "The responsible clinician, the primary clinician or the care coordinator "
            "completes an action."
        )
    summary = str(summary or "").strip()
    if len(summary) < 10:
        raise ValidationError({"summary": "Summarise what was achieved (at least 10 characters)."})
    if len(summary) > 4000:
        raise ValidationError({"summary": "Keep the summary under 4,000 characters."})
    require_current_licence(user)
    # A goal whose last open action this is gets an outcome now (or is kept open
    # on purpose), so a finished plan never leaves goals silently open.
    goal_outcomes = goal_outcomes if isinstance(goal_outcomes, dict) else {}
    valid = _valid_codes(GOAL_OUTCOME) | {KEEP_OPEN}
    to_end = []
    for goal in closing_goals(activity):
        choice = str(goal_outcomes.get(str(goal.pk)) or "")
        if choice not in valid:
            raise ValidationError(
                {
                    "goal_outcomes": f"This is the last open action for the goal "
                    f"“{goal.description}”. Choose its outcome, or keep it open."
                }
            )
        if choice != KEEP_OPEN:
            to_end.append((goal, choice))
    now = timezone.now()
    ProgressNote.objects.create(
        organization_id=plan.organization_id,
        patient=plan.patient,
        episode=plan.episode,
        encounter=clinical_encounter_for(plan.patient, plan.episode, user),
        note_type="CARE_PLAN",
        text=f"Action completed — {activity.title}\n\n{summary}",
        status="SIGNED",
        author=user,
        signed_at=now,
        care_plan_activity=activity,
    )
    activity.status = "COMPLETED"
    activity.save(update_fields=["status", "updated_at"])
    activity.tasks.filter(done_at__isnull=True).update(done_at=now, done_by=user)
    work_recorded(activity, user, True)
    for goal, outcome in to_end:
        end_goal(
            plan, user, goal.pk, outcome, f"Last action completed: {activity.title}. {summary}"
        )
    _audit(
        plan.patient,
        "CARE_PLAN_ACTION_COMPLETED",
        {"activity": str(activity.pk), "action": activity.action_key},
    )
    return activity


# ── Modules communicate (2026-11-27) ─────────────────────────────────────────

# Deliveries from these modules are never linked to an action automatically:
# a group-session entry counts through history_modules, not a link.
NEVER_LINKED = {"group_psychotherapy"}


def action_for_module(patient, module):
    """The one open action of the client's signed, open plan that `module`
    delivers, or None when there is none or more than one (then it stays
    unlinked rather than being guessed)."""
    from .intervention_catalogue import modules_for_activity
    from .models import CarePlanActivity, EpisodeOfCare

    if not module or module in NEVER_LINKED:
        return None
    candidates = [
        a
        for a in CarePlanActivity.objects.filter(
            care_plan__patient=patient,
            care_plan__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
            due_at__isnull=False,
        )
        .exclude(decision="DECLINED")
        .exclude(status="COMPLETED")
        if module in modules_for_activity(a)
    ]
    return candidates[0] if len(candidates) == 1 else None


def complete_when_sessions_delivered(activity, user):
    """An action with a planned number of sessions completes itself when that
    many deliveries are recorded against it. The goal outcomes it leads to are
    left to the clinician (My Tasks: goals_to_close)."""
    from .models import InterventionRecord
    from .triage_care_plan import work_recorded

    if not activity.planned_sessions or activity.status == "COMPLETED":
        return False
    delivered = InterventionRecord.objects.filter(activity=activity, voided_at__isnull=True).count()
    if delivered < activity.planned_sessions:
        return False
    activity.status = "COMPLETED"
    activity.save(update_fields=["status", "updated_at"])
    activity.tasks.filter(done_at__isnull=True).update(done_at=timezone.now(), done_by=user)
    work_recorded(activity, user, True)
    _audit(
        activity.care_plan.patient,
        "CARE_PLAN_ACTION_COMPLETED",
        {
            "activity": str(activity.pk),
            "action": activity.action_key,
            "basis": f"all {activity.planned_sessions} planned sessions delivered",
        },
    )
    return True


def goals_to_close(user, now):
    """My Tasks items: signed, open goals whose every linked action is
    completed, for the plan's primary clinician (else the care coordinator).
    The outcome is a clinical judgement, so it is asked, never set."""
    from .models import CarePlanGoal, EpisodeOfCare

    out = []
    goals = (
        CarePlanGoal.objects.filter(
            ended_at__isnull=True,
            signed_in_version__isnull=False,
            care_plan__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
        )
        .select_related("care_plan__episode", "patient")
        .prefetch_related("activities")
    )
    for goal in goals:
        plan = goal.care_plan
        owner = plan.primary_clinician_id or plan.episode.care_manager_id
        if owner != user.pk:
            continue
        live = [a for a in goal.activities.all() if a.decision != "DECLINED"]
        if not live or any(a.status != "COMPLETED" for a in live):
            continue
        out.append(
            {
                "key": f"goal-outcome:{goal.pk}",
                "category": "Care plan",
                "text": f"Record the outcome of goal: {goal.description}",
                "link": f"/clinical/clients/{goal.patient_id}/care-plan",
                "due_at": now,
                "overdue": False,
                "patient_id": str(goal.patient_id),
                "patient": goal.patient.get_full_name(),
                "why": "Its actions are all completed",
            }
        )
    return out


def ready_for_discharge(user, now):
    """My Tasks items: open episodes whose signed plan is finished — every
    action completed and every goal given an outcome — for the primary
    clinician (else the coordinator). Recording the episode outcome is theirs."""
    from .models import CarePlan, EpisodeOfCare

    out = []
    plans = CarePlan.objects.filter(
        version__gt=0, episode__status__in=EpisodeOfCare.OPEN_STATUSES
    ).select_related("episode", "patient")
    for plan in plans:
        owner = plan.primary_clinician_id or plan.episode.care_manager_id
        if owner != user.pk:
            continue
        actions = plan.activities.exclude(decision="DECLINED")
        if not actions.exists() or actions.exclude(status="COMPLETED").exists():
            continue
        if not plan.goal_rows.exists() or plan.goal_rows.filter(ended_at__isnull=True).exists():
            continue
        out.append(
            {
                "key": f"ready-for-discharge:{plan.pk}",
                "category": "Care plan",
                "text": "Ready for discharge — record the episode outcome",
                "link": f"/clinical/clients/{plan.patient_id}/outcomes",
                "due_at": now,
                "overdue": False,
                "patient_id": str(plan.patient_id),
                "patient": plan.patient.get_full_name(),
                "why": "Every action and goal in the plan is done",
            }
        )
    return out
