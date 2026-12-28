"""
Section N → care plan → Interventions, as one piece of work (guide.md 2026-11-18).

A ticked Section N action, once registered as a named person's task, is added
to the episode's care plan as an accepted action ("Started at triage by …"),
which is what opens its Interventions module. The task *is* that
action's task: the care plan and Interventions show it, its checklist steps go
to the same person (care_plan.sync_tasks), opening it goes to the work, and the
work itself completes it.

- Several ticks for one care-plan action become one action carrying every task.
- A plan that is already signed is not changed: the action is an accepted
  addition that the care-plan clinician signs into the next version.
- An action the plan had declined is accepted again: the triaging clinician
  has just decided it is needed. The earlier decline stays in the signed version.
- Actions with no care-plan home stay named tasks only, and still open the
  screen where the work is done.
- A psychiatric review is never completed here: it needs its coded outcome.

FHIR: the task stays an R4 `Task`, with `basedOn` → the episode's `CarePlan`;
the accepted action is a `CarePlan.activity`. No new code system.
"""

from django.db import transaction
from django.utils import timezone

from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import episode_scope
from .models import CarePlan, CareTask

# Section N `triage-action` code → care-plan catalogue key (care_plan.CATALOGUE).
TRIAGE_TO_PLAN = {
    "safety_plan": "safety",
    "enhanced_observation": "safety",
    # Meeting 2026-12-18: every recommended assessment reaches the care plan.
    "suicide_risk_assessment": "safety",
    "emergency_intervention": "medical_review",
    "psychiatric_review": "psych_review",
    "psychiatric_review_withdrawal": "psych_review",
    "urgent_psychiatric_review": "psych_review",
    "priority_psychiatric_review": "psych_review",
    "routine_psychiatric_review": "psych_review",
    "urgent_medical_review": "medical_review",
    "withdrawal_monitoring": "detox",
    "detox_assessment": "detox",
    "pawss": "detox",
    "ciwa_ar": "detox",
    "cows": "detox",
    "admission_assessment": "admission",
    "outpatient_appointment": "outpatient",
    "emergency_transfer": "referral",
    "external_referral": "referral",
    "safeguarding_intervention": "safeguarding",
}

# Care-plan key → the Interventions module the task opens on.
PLAN_MODULE = {
    "safety": "observation_safety",
    "psych_review": "psychiatry",
    "medical_review": "medical_review",
    "detox": "withdrawal_management",
    "outpatient": "appointments",
    "referral": "emergency_care",
    "safeguarding": "psychosocial_support",
}


def _triage_priority(te):
    from .care_plan import RANK

    if te is None:
        return ""
    assessment = te.assessments.order_by("-version").first()
    priority = assessment.final_priority if assessment else ""
    return priority if priority in RANK else ""


def _accept(plan, te, key, user, source="triage"):
    """The care-plan action for `key`, accepted (or added) by this workflow's clinician."""
    from . import care_plan
    from .services import user_display

    activity = plan.activities.filter(action_key=key).first()
    if activity is not None and activity.decision != "DECLINED":
        return activity
    rec = care_plan.recommend(plan.patient).get(key)
    priority = rec["priority"] if rec else (_triage_priority(te) or "GREEN")
    activity = care_plan.decide_action(
        plan, user, key, "ACCEPTED" if rec else "ADDED", priority=priority
    )
    note = f"Started at {source} by {user_display(user)}"
    activity.why = [*(activity.why or []), note]
    activity.save(update_fields=["why", "updated_at"])
    return activity


def lead_scope(te):
    """{triage action code: [user ids]} for actions whose care-plan action needs
    a particular scope of practice (care_plan_delivery.SCOPE): only these people
    may lead it. Actions not listed can be led by any clinical staff offered."""
    from apps.accounts.access import users_with_permission

    from . import care_plan_delivery, task_assignees

    offered = {p["id"] for p in task_assignees.people(te.organization_id, te)}
    out = {}
    for code, key in TRIAGE_TO_PLAN.items():
        scope = care_plan_delivery.SCOPE.get(key)
        if scope is None:
            continue
        holders = users_with_permission([scope[0]], te.organization_id).values_list("pk", flat=True)
        out[code] = sorted(offered & {str(pk) for pk in holders})
    return out


def lead_error(te, code, person_id, label, scopes=None):
    """Why `person_id` can't lead `code`, or None."""
    from . import care_plan_delivery

    scopes = lead_scope(te) if scopes is None else scopes
    if code in scopes and str(person_id) not in scopes[code]:
        _, words = care_plan_delivery.SCOPE[TRIAGE_TO_PLAN[code]]
        return f"The lead for “{label}” must be {words} who works at this branch."
    return None


@transaction.atomic
def link_registered_tasks(te, groups, user):
    """Put newly registered Section N tasks on the episode's care plan.

    `groups` is [(lead_task, [other tasks])] — one entry per ticked action. The
    lead becomes the action's responsible clinician unless the plan already
    names one (then the lead takes part); everyone else is recorded as taking
    part (CarePlan.activity.detail.performer). Returns the activities."""
    if not te.episode_id:
        return []
    return link_tasks_to_episode(
        te.episode,
        te.patient,
        groups,
        user,
        source="triage",
        triage_context=te,
    )


@transaction.atomic
def link_tasks_to_episode(episode, patient, groups, user, *, source, triage_context=None):
    """Link assigned tasks from a signed workflow to the episode's shared plan."""
    if episode is None:
        return []
    by_key = {}
    for lead, others in groups:
        key = TRIAGE_TO_PLAN.get(lead.action_code)
        if key and lead.care_plan_activity_id is None:
            entry = by_key.setdefault(key, {"tasks": [], "leads": [], "others": []})
            entry["tasks"] += [lead, *others]
            entry["leads"].append(lead.assignee_id)
            entry["others"] += [t.assignee_id for t in others]
    if not by_key:
        return []
    plan, _ = CarePlan.objects.get_or_create(
        episode=episode,
        defaults={"organization_id": episode.organization_id, "patient": patient},
    )
    activities = []
    for key, entry in by_key.items():
        activity = _accept(plan, triage_context, key, user, source=source)
        tasks = entry["tasks"]
        CareTask.objects.filter(pk__in=[t.pk for t in tasks]).update(care_plan_activity=activity)
        changes = {}
        lead = next((pk for pk in entry["leads"] if pk), None)
        if lead and activity.responsible_id is None:
            activity.responsible_id = lead
            activity.save(update_fields=["responsible", "updated_at"])
            changes["responsible"] = {"from": None, "to": str(lead)}
        taking_part = {pk for pk in entry["leads"] + entry["others"] if pk}
        taking_part.discard(activity.responsible_id)
        taking_part -= set(activity.participants.values_list("pk", flat=True))
        if taking_part:
            activity.participants.add(*taking_part)
            changes["participants_added"] = sorted(str(pk) for pk in taking_part)
        if changes:
            write_event(
                plan.patient.organization_id,
                AuditLogEntry.ACTION_UPDATE,
                "client_registry.patient",
                plan.patient.id,
                {
                    "event": "CARE_PLAN_ACTION_ASSIGNED",
                    "activity": str(activity.pk),
                    "action": key,
                    "source": source,
                    **changes,
                },
            )
        for task in tasks:
            task.care_plan_activity = activity
        activities.append(activity)
    return activities


def task_link(task):
    """Where opening this task takes the clinician: the screen the work is done on."""
    patient = task.patient_id
    key = TRIAGE_TO_PLAN.get(task.action_code)
    if key == "admission":
        return f"/clinical/inpatient?patient={patient}"
    module = PLAN_MODULE.get(key)
    if task.focus_type == "MEDICAL_REVIEW_PLAN" and task.action_code != "medical_repeat_vitals":
        # The signed review: what was asked, and where it is marked done.
        return (
            f"/clinical/clients/{patient}/interventions"
            f"?module=medical_review&record={task.focus_id}"
        )
    if task.action_code == "medical_repeat_vitals":
        module = "observation_safety"
    if task.action_code == "medical_re_review":
        module = "medical_review"
    if module:
        return f"/clinical/clients/{patient}/interventions?module={module}"
    if task.action_code == "allergy_review":
        return f"/clinical/clients/{patient}/allergies"
    if task.action_code == "comprehensive_intake":
        return f"/clinical/clients/{patient}/intake"
    if task.triage_encounter_id:
        return f"/clinical/triage/{task.triage_encounter_id}"
    return f"/clinical/clients/{patient}/snapshot"


# Tasks raised by the triage signature that the care plan may complete: they
# need no coded outcome (meeting 2026-12-18). Every other focus type (the
# psychiatric reviews, legal, allergy review…) is completed only on its own
# screen, with its outcome.
PLAN_COMPLETABLE_FOCUS = frozenset({"", "URGENT_MEDICAL_REVIEW", "EXTERNAL_REFERRAL"})


def _complete(tasks, user):
    now = timezone.now()
    done = 0
    for task in tasks:
        if (
            task.focus_type not in PLAN_COMPLETABLE_FOCUS
            or task.completed_at
            or task.status not in CareTask.OPEN_STATUSES
        ):
            continue
        task.status = "COMPLETED"
        task.completed_at = now
        task.completed_by = user
        task.save(update_fields=["status", "completed_at", "completed_by", "updated_at"])
        done += 1
    return done


def _start(tasks):
    for task in tasks:
        if task.focus_type in PLAN_COMPLETABLE_FOCUS and task.status == "INITIATED":
            task.status = "PENDING"
            task.save(update_fields=["status", "updated_at"])


def _unlinked_tasks(activity):
    """The client's open Section N tasks for this action that were registered
    before tasks were linked to care-plan actions (2026-11-18): matched by
    their triage action code, never a task that needs a coded outcome."""
    codes = [code for code, key in TRIAGE_TO_PLAN.items() if key == activity.action_key]
    if not codes:
        return []
    return list(
        episode_scope.in_current_episode(
            CareTask.objects.filter(
                patient_id=activity.care_plan.patient_id,
                action_code__in=codes,
                care_plan_activity__isnull=True,
                focus_type="",
                status__in=CareTask.OPEN_STATUSES,
            ),
            activity.care_plan.patient,
            episode=activity.care_plan.episode,
        )
    )


def close_unlinked_for_completed(patient, user):
    """One-off for actions completed before unlinked tasks were closed with them."""
    from .models import CarePlanActivity

    done = 0
    for activity in CarePlanActivity.objects.filter(
        care_plan__patient=patient, status="COMPLETED"
    ).select_related("care_plan"):
        done += _complete(_unlinked_tasks(activity), user)
    return done


def work_recorded(activity, user, completes):
    """A delivery was recorded against a care-plan action: its triage tasks are
    in progress, or done when the delivery completes the action."""
    if activity is None:
        return
    tasks = list(activity.triage_tasks.all()) + _unlinked_tasks(activity)
    if completes:
        _complete(tasks, user)
    else:
        _start(tasks)


def safety_plan_signed(patient, user):
    """Signing the client's safety plan is the work a Safety Plan task asks for."""
    tasks = episode_scope.in_current_episode(
        CareTask.objects.filter(
            patient=patient, action_code="safety_plan", status__in=CareTask.OPEN_STATUSES
        ),
        patient,
    )
    return _complete(list(tasks), user)
