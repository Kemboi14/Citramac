"""What an episode's closing does to the work still open inside it.

Owner's decision of 2026-11-23: when an EpisodeOfCare ends, its open work ends
with it, so a client who has left is no longer listed as waiting for triage,
for care-plan decisions or for tasks.

- Open tasks (initiated / in progress) become CANCELLED (R4 Task.status
  `cancelled`) with the reason. A task that needs a coded outcome (the
  psychiatric review) is cancelled too, never given an outcome nobody recorded.
- An unsigned triage becomes ENDED_UNSIGNED: its draft answers are kept and it
  can no longer be signed.
- A draft care plan stays an unsigned draft. Its episode is finished, so its
  screens are read-only (care_plan.ensure_episode_open).

Signed records are never changed. Every row change is audited by the model
signals; one summary entry names the episode and the counts.
"""

from django.db import transaction
from django.utils import timezone

from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from .models import CarePlan, CareTask, TriageEncounter

OPEN_TRIAGE = (TriageEncounter.STATUS_AWAITING, TriageEncounter.STATUS_IN_TRIAGE)


def _tasks(episode):
    # A task belongs to the episode directly, through its triage, or through its
    # care-plan action.
    from django.db.models import Q

    return CareTask.objects.filter(
        Q(episode=episode)
        | Q(triage_encounter__episode=episode)
        | Q(care_plan_activity__care_plan__episode=episode),
        status__in=CareTask.OPEN_STATUSES,
    ).distinct()


def _triages(episode):
    return TriageEncounter.objects.filter(episode=episode, status__in=OPEN_TRIAGE)


def _draft_plan(episode):
    plan = CarePlan.objects.filter(episode=episode).first()
    return plan if plan is not None and not plan.confirmed_at else None


def open_work(episode):
    """What closing this episode would end — shown to the clinician first."""
    return {
        "open_tasks": _tasks(episode).count(),
        "unsigned_triages": _triages(episode).count(),
        "draft_care_plan": _draft_plan(episode) is not None,
    }


@transaction.atomic
def end_open_work(episode, user, reason):
    """End the episode's open work. Idempotent: only open rows are touched."""
    now = timezone.now()
    reason = (reason or "")[:300]
    ids = list(_tasks(episode).values_list("pk", flat=True))
    tasks = list(
        CareTask.objects.select_for_update()
        .filter(pk__in=ids, status__in=CareTask.OPEN_STATUSES)
        .order_by("pk")
    )
    for task in tasks:
        task.status = "CANCELLED"
        task.cancelled_at, task.cancelled_by, task.cancel_reason = now, user, reason
        task.save(
            update_fields=["status", "cancelled_at", "cancelled_by", "cancel_reason", "updated_at"]
        )
    triages = list(_triages(episode).select_for_update())
    for te in triages:
        te.status = TriageEncounter.STATUS_ENDED_UNSIGNED
        te.ended_at, te.ended_reason = now, reason
        te.save(update_fields=["status", "ended_at", "ended_reason", "updated_at"])
    plan = _draft_plan(episode)
    summary = {
        "event": "EPISODE_OPEN_WORK_ENDED",
        "episode": str(episode.pk),
        "reason": reason,
        "tasks_cancelled": len(tasks),
        "triages_ended_unsigned": len(triages),
        "care_plan_left_unsigned": bool(plan),
    }
    if tasks or triages or plan:
        write_event(
            episode.organization_id,
            AuditLogEntry.ACTION_UPDATE,
            "care_pathway.episodeofcare",
            episode.pk,
            summary,
        )
    return summary


def reason_for(outcome_record):
    from .models import EpisodeOutcome

    shown = dict(EpisodeOutcome.OUTCOME_CHOICES).get(outcome_record.outcome, outcome_record.outcome)
    return f"Episode ended: {shown}"
