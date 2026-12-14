"""
Therapy contract and sessions. Sessions live in the existing mhp_program
PsychotherapySession table (one store). Family sessions are written as one row
per participant, each with that participant's own note: no shared note, no list of
the other attendees on any row — a lawful disclosure about one participant must not
reveal the others' therapy (guide.md §4, unfixable after the fact).

Group psychotherapy attendance is recorded only through the Group Programme
workspace (group_programme.py — one GroupSessionEntry per client), so there is
a single store for it.
"""

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.mhp_program.models import PsychotherapySession

from . import episode_scope, instruments, intake, tools
from .models import (
    CarePlanActivity,
    CarePlanGoal,
    OutcomeScore,
    TherapyEpisode,
)

# Who may deliver psychotherapy (2026-11-24): start a course of therapy, write,
# sign and amend individual and family session notes, and record or correct a
# group session. Reading a note stays with its author and the client's care team
# (psychotherapy.can_read); this permission opens no content by itself.
DELIVER = "clinical.psychotherapy.deliver"


def can_deliver(user):
    from apps.accounts.access import has_permission

    return has_permission(user, DELIVER)


def require_deliver(user):
    if not can_deliver(user):
        raise PermissionDenied(
            "Delivering psychotherapy needs the 'Deliver psychotherapy' permission."
        )


def _activity(patient, activity_id):
    """A care-plan action on this client's own plan, or None when not linked."""
    if not activity_id:
        return None
    activity = CarePlanActivity.objects.filter(pk=activity_id, care_plan__patient=patient).first()
    if activity is None:
        raise ValidationError({"activity": "Link an action from this client's care plan."})
    return activity


def link_options(patient):
    """Care-plan actions a session can be linked to (declined ones excluded)."""
    rows = (
        CarePlanActivity.objects.filter(care_plan__patient=patient)
        .exclude(decision="DECLINED")
        .prefetch_related(
            Prefetch(
                "goals",
                queryset=CarePlanGoal.objects.filter(ended_at__isnull=True).order_by("created_at"),
                to_attr="live_goals",
            )
        )
        .order_by("created_at")
    )
    return [
        {
            "id": str(a.pk),
            "title": a.title,
            "goal": a.goal,
            "action_key": a.action_key,
            "status": a.status,
            "planned_sessions": a.planned_sessions,
            # The care plan's open goals for this action: a new session's goals
            # start from these (Prepare session), and stay the session's own.
            "goals": [g.description for g in a.live_goals],
        }
        for a in rows
    ]


# The course type, set by where therapy is delivered (individual or family
# psychotherapy) — never chosen. The therapeutic models used in a session are
# recognised from the notes and confirmed by the clinician.
COURSE_TYPES = {"INDIVIDUAL": "Individual psychotherapy", "FAMILY": "Family therapy"}


def plan_action_for(patient, modality):
    """The client's live care-plan action a new course of therapy belongs to:
    the family-intervention action for family therapy, else psychological
    therapy. None when the plan has no such action (or more than one)."""
    key = "family" if modality == "FAMILY" else "therapy"
    rows = list(
        CarePlanActivity.objects.filter(care_plan__patient=patient, action_key=key)
        .exclude(decision="DECLINED")
        .exclude(status="COMPLETED")[:2]
    )
    return rows[0] if len(rows) == 1 else None


def _clean_planned(value):
    if value in (None, ""):
        return None
    try:
        planned = int(value)
    except (TypeError, ValueError):
        planned = 0
    if not 1 <= planned <= 100:
        raise ValidationError({"planned_sessions": "Sessions planned is a number from 1 to 100."})
    return planned


def sync_planned_from_activity(activity):
    """The care plan's session count is the one number: an open course of therapy
    delivering this action follows it (care_plan_delivery calls this)."""
    TherapyEpisode.objects.filter(activity=activity, ended_at__isnull=True).exclude(
        planned_sessions=activity.planned_sessions
    ).update(planned_sessions=activity.planned_sessions, updated_at=timezone.now())


def _by(user):
    return (user.get_full_name() or str(user)) if user else ""


def session_readable(user, session, full_access=None):
    """Whether ``user`` may read this session's text: the note's own rule
    (psychotherapy.can_read) when it has one, else its therapist or someone with
    full MHP access to the client — as the client report decides."""
    from apps.mhp_program.permissions import has_full_mhp_access

    from . import psychotherapy

    note = getattr(session, "psy_note", None)
    if note is not None:
        return psychotherapy.can_read(user, note)
    if session.therapist_id == user.pk:
        return True
    if full_access is None:
        full_access = has_full_mhp_access(user, session.patient)
    return full_access


def _session_row(session, number, show_process, readable=True):
    extra = session.extra or {}
    if not readable:
        return {
            "id": str(session.pk),
            "n": number,
            "at": session.session_date,
            "session_type": session.session_type,
            "by": _by(session.therapist),
            "notes": "",
            "withheld": True,
            # Only that process notes exist, never their content (as for readable rows).
            "has_process_notes": bool(extra.get("process_notes")),
            "note_id": None,
        }
    row = {
        "id": str(session.pk),
        "n": number,
        "at": session.session_date,
        "session_type": session.session_type,
        "by": _by(session.therapist),
        "notes": session.session_notes,
        "homework": extra.get("homework", ""),
        "activity": extra.get("activity", ""),
        "measure": extra.get("measure"),
        "has_process_notes": bool(extra.get("process_notes")),
        # The structured psychotherapy note (psychotherapy.py), when written through it.
        "note_id": str(session.psy_note.pk) if hasattr(session, "psy_note") else None,
    }
    if show_process:
        row["process_notes"] = extra.get("process_notes", "")
    return row


def overview(patient, user):
    """Therapy episodes with their numbered sessions. Process notes are only
    sent to roles that may see restricted content (intake.can_view_restricted);
    a session's text only to those who may read its note (session_readable)."""
    from apps.mhp_program.permissions import has_full_mhp_access

    show_process = intake.can_view_restricted(user)
    full_access = has_full_mhp_access(user, patient)
    episodes = []
    for e in episode_scope.in_current_episode(
        TherapyEpisode.objects.filter(patient=patient), patient
    ).select_related("activity"):
        sessions = (
            episode_scope.in_current_episode(
                PsychotherapySession.objects.filter(
                    patient=patient, extra__therapy_episode=str(e.pk)
                ),
                patient,
                "psy_note__episode",
            )
            .exclude(psy_note__status="DRAFT")
            .select_related("therapist", "psy_note")
            .order_by("session_date")
        )
        episodes.append(
            {
                "id": str(e.pk),
                "modality": e.modality,
                "planned_sessions": e.planned_sessions,
                "frequency": e.frequency,
                "trauma_phase": e.trauma_phase,
                "confidentiality_agreed": bool(e.confidentiality_agreed_at),
                "consent_to_record": e.consent_to_record,
                "under_supervision": e.under_supervision,
                "activity": str(e.activity_id or ""),
                "activity_title": e.activity.title if e.activity else "",
                "ended": bool(e.ended_at),
                "sessions": [
                    _session_row(s, n, show_process, session_readable(user, s, full_access))
                    for n, s in enumerate(sessions, start=1)
                ],
            }
        )
    return {
        "results": episodes,
        "link_options": link_options(patient),
        "can_view_process_notes": show_process,
    }


@transaction.atomic
def start_therapy(patient, user, data):
    require_deliver(user)
    modality = data.get("modality") or "INDIVIDUAL"
    if modality not in COURSE_TYPES:
        raise ValidationError({"modality": "A course of therapy is individual or family."})
    phase = data.get("trauma_phase")
    if phase not in (None, "", 1, 2, 3):
        raise ValidationError({"trauma_phase": "Trauma-therapy phase is 1, 2 or 3."})
    activity = _activity(patient, data.get("activity")) or plan_action_for(patient, modality)
    if activity is not None and activity.action_key == "family":
        modality = "FAMILY"
    planned = _clean_planned(data.get("planned_sessions"))
    if activity is not None:
        if planned is None:
            planned = activity.planned_sessions
        elif planned != activity.planned_sessions:
            activity.planned_sessions = planned
            activity.save(update_fields=["planned_sessions", "updated_at"])
    return TherapyEpisode.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        modality=modality,
        planned_sessions=planned,
        frequency=str(data.get("frequency", ""))[:60],
        trauma_phase=phase or None,
        consent_to_record=bool(data.get("consent_to_record")),
        under_supervision=bool(data.get("under_supervision")),
        started_by=user,
        activity=activity,
    )


@transaction.atomic
def set_planned_sessions(episode, value):
    """The number of sessions planned for a course of therapy; blank clears it."""
    planned = _clean_planned(value)
    if episode.ended_at:
        raise ValidationError({"detail": "This course of therapy has ended."})
    episode.planned_sessions = planned
    episode.save(update_fields=["planned_sessions", "updated_at"])
    # One number: the care-plan action this course delivers changes with it.
    activity = episode.activity
    if activity is not None and activity.planned_sessions != planned:
        activity.planned_sessions = planned
        activity.save(update_fields=["planned_sessions", "updated_at"])
        sync_planned_from_activity(activity)
    return episode


def agree_confidentiality(episode):
    episode.confidentiality_agreed_at = timezone.now()
    episode.save(update_fields=["confidentiality_agreed_at", "updated_at"])
    return episode


def _open_episode(patient, episode_id):
    ep = TherapyEpisode.objects.filter(
        pk=episode_id, patient=patient, ended_at__isnull=True
    ).first()
    if ep is None:
        raise ValidationError({"episode": "Start a therapy episode for this client first."})
    if not ep.confidentiality_agreed_at:
        raise ValidationError(
            {
                "detail": "Record that the limits of confidentiality were explained and agreed before writing session notes."
            }
        )
    return ep


def _session(patient, user, ep, data, extra):
    activity = _activity(patient, data.get("activity")) if data.get("activity") else ep.activity
    return PsychotherapySession.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        session_type=data.get("session_type", "INDIVIDUAL"),
        therapist=user,
        modality=ep.modality,
        goals=str(data.get("goals", "")),
        session_notes=str(data.get("session_notes", "")),
        trauma_processing_stage=str(ep.trauma_phase or ""),
        progress_rating=data.get("progress_rating"),
        extra={
            "therapy_episode": str(ep.pk),
            "activity": str(activity.pk if activity else ""),
            **extra,
        },
    )


def _measure(score):
    return {
        "score_id": str(score.pk),
        "instrument": score.instrument,
        "name": instruments.INSTRUMENTS[score.instrument]["name"],
        "total": score.score,
    }


@transaction.atomic
def record_session(patient, user, episode_id, data):
    require_deliver(user)
    ep = _open_episode(patient, episode_id)
    if not str(data.get("session_notes", "")).strip():
        raise ValidationError({"session_notes": "Write the session note."})
    extra = {}
    if str(data.get("process_notes", "")).strip():
        if not intake.can_view_restricted(user):
            raise PermissionDenied("Process notes are restricted to treating clinicians.")
        extra["process_notes"] = data["process_notes"]  # restricted: see visible_extra
    if str(data.get("homework", "")).strip():
        extra["homework"] = str(data["homework"]).strip()
    # Measurement-based care lives in the shared outcome store: either a score
    # already recorded through the instruments form, or one recorded here.
    score = None
    if data.get("score_id"):
        score = OutcomeScore.objects.filter(pk=data["score_id"], patient=patient).first()
        if score is None:
            raise ValidationError({"score_id": "That score is not on this client's record."})
    elif data.get("score"):
        given = data["score"]
        score = tools.record_assessment(
            patient,
            user,
            given.get("instrument"),
            answers=given.get("answers"),
            total=given.get("total"),
            context="THERAPY",
        )
    if score:
        extra["measure"] = _measure(score)
    return _session(patient, user, ep, data, extra)


def visible_extra(extra, user):
    """Process notes are for treating clinicians only — never in a shared view."""
    if intake.can_view_restricted(user):
        return extra
    return {k: v for k, v in (extra or {}).items() if k != "process_notes"}
