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

import contextlib
import contextvars

from django.db.models import Q
from django.db.models.signals import pre_save

# Inside `remembered()`, each client's current and first episode are looked up once
# instead of on every call. A read-only view that gathers many records per client
# (My Tasks) asks the same question dozens of times; nothing is remembered outside it.
_memo = contextvars.ContextVar("episode_scope_memo", default=None)


@contextlib.contextmanager
def remembered():
    """Look up each client's episodes once for the duration of the block (read-only use)."""
    token = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(token)


def _cached(kind, patient, lookup):
    memo = _memo.get()
    if memo is None:
        return lookup()
    key = (kind, getattr(patient, "pk", patient))
    if key not in memo:
        memo[key] = lookup()
    return memo[key]


STAMPED_MODELS = (
    "CareTask",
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
    for relation in ("triage_encounter", "encounter"):
        linked = getattr(instance, relation, None)
        if linked is not None and linked.episode_id:
            instance.episode = linked.episode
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


def current_episode(patient):
    """The client's open episode, else their latest."""
    from .models import EpisodeOfCare

    def lookup():
        episodes = EpisodeOfCare.objects.filter(patient=patient)
        return (
            episodes.filter(status__in=EpisodeOfCare.OPEN_STATUSES)
            .order_by("-period_start")
            .first()
            or episodes.order_by("-period_start").first()
        )

    return _cached("current", patient, lookup)


def in_current_episode(queryset, patient, path="episode", episode=None):
    """`queryset` limited to the client's current episode (the open one, else
    the latest). A row with no episode predates episodes and belongs to the
    client's first one."""
    from .models import EpisodeOfCare

    episode = episode or current_episode(patient)
    if episode is None:
        return queryset
    scope = Q(**{path: episode})
    first = _cached(
        "first",
        patient,
        lambda: EpisodeOfCare.objects.filter(patient=patient).order_by("period_start").first(),
    )
    if first is not None and first.pk == episode.pk:
        scope |= Q(**{f"{path}__isnull": True})
    return queryset.filter(scope)
