"""
An episode stands alone (owner, 2026-12-03). Every clinical record belongs to
one episode of care, so a new episode starts afresh and an ended one can be read
as a record of its own.

Records that have no episode of their own in the workflow that creates them are
stamped here on save with the client's episode at that moment: the open one,
else the latest one that had started. A record already carrying an episode is
never changed. `episode_at(patient_id, when)` is the same rule for a past time,
used by the backfill migration.
"""

from django.db.models.signals import pre_save

STAMPED_MODELS = (
    "OutcomeScore",
    "AssessmentAttempt",
    "AssessmentToolDecision",
    "SafetyPlan",
    "CosignRequest",
    "InterventionRecord",
    "ObservationLevelChange",
    "ObserverHandover",
    "ObservationEntry",
    "RestrictivePracticeEpisode",
    "RiskProposal",
    "CapacityAssessment",
    "VisitConsent",
    "TherapyEpisode",
    "OatEnrolment",
    "NaloxoneSupply",
    "LegalForm",
)


def episode_at(episodes, patient_id, when):
    """The client's episode at `when`: the one running then (latest start
    first); else the latest that had started; else the first one after."""
    mine = [e for e in episodes if e.patient_id == patient_id]
    if not mine:
        return None
    started = [e for e in mine if e.period_start <= when]
    running = [e for e in started if e.period_end is None or e.period_end >= when]
    if running:
        return max(running, key=lambda e: e.period_start)
    if started:
        return max(started, key=lambda e: e.period_start)
    return min(mine, key=lambda e: e.period_start)


def _stamp(sender, instance, **kwargs):
    if instance.episode_id or not getattr(instance, "patient_id", None):
        return
    from .models import EpisodeOfCare

    episode = (
        EpisodeOfCare.objects.filter(
            patient_id=instance.patient_id, status__in=EpisodeOfCare.OPEN_STATUSES
        )
        .order_by("-period_start")
        .first()
        or EpisodeOfCare.objects.filter(patient_id=instance.patient_id)
        .order_by("-period_start")
        .first()
    )
    if episode is not None:
        instance.episode = episode


def connect():
    from . import models

    for name in STAMPED_MODELS:
        pre_save.connect(_stamp, sender=getattr(models, name), dispatch_uid=f"episode-scope-{name}")
