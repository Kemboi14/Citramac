"""Care plan, safety plan, MDT and co-signature endpoints (mockup v4 stage 4)."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.access import users_with_permission
from apps.accounts.models import User
from apps.accounts.practitioner_profile import require_current_licence

from . import (
    care_plan,
    care_plan_delivery,
    care_plan_review,
    episode_scope,
    plan_extras,
    services,
    task_assignees,
)
from .access import clinical_only
from .models import (
    CarePlanTask,
    CosignRequest,
    EpisodeOfCare,
    MdtReview,
    NursingCarePlanEntry,
    ProgressNote,
    SafetyPlan,
)
from .views import _patient


def _user_name(user):
    return (user.get_full_name() or str(user)) if user else ""


def _note_row(note):
    if note is None:
        return None
    return {
        "id": str(note.pk),
        "text": note.text,
        "author": _user_name(note.author),
        "at": note.signed_at or note.created_at,
    }


def _record_care_plan_note(patient, plan, activity, user, note):
    """A confirmation note is part of the record: signed, authored, timestamped."""
    require_current_licence(user)
    return ProgressNote.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        episode=plan.episode,
        encounter=services.clinical_encounter_for(patient, plan.episode, user),
        note_type="CARE_PLAN",
        text=note,
        status="SIGNED",
        author=user,
        signed_at=timezone.now(),
        care_plan_activity=activity,
    )


def _activity_row(a, note=None, plan=None, user=None):
    return {
        **(care_plan_delivery.assignment_row(plan, a, user) if plan is not None else {}),
        "id": str(a.id),
        "key": a.action_key,
        "name": a.title,
        "decision": a.decision,
        "priority": a.priority,
        "recommended_priority": a.recommended_priority,
        "instructions": a.instructions,
        "reason": a.reason,
        "why": a.why,
        "status": a.status,
        "due_at": a.due_at,
        "bulk_accepted": a.bulk_accepted,
        "note": _note_row(note),
        "tasks": [
            {
                "id": str(t.id),
                "label": t.label,
                "owner_role": t.owner_role,
                "assignee": _user_name(t.assignee),
                "due_at": t.due_at,
                "done_at": t.done_at,
                "done_by": _user_name(t.done_by),
            }
            for t in a.tasks.all()
        ],
        # Section N tasks this action carries out (triage_care_plan.py).
        "triage_tasks": [
            {
                "id": str(t.id),
                "label": t.action_label,
                "assignee": t.owner,
                "status": t.status,
                "completed_at": t.completed_at,
            }
            for t in a.triage_tasks.all()
        ],
    }


def _workspace(patient, plan, user):
    recs = care_plan.recommend(patient)
    by_key = {a.action_key: a for a in plan.activities.all() if a.action_key}
    activities = list(plan.activities.all())
    notes = {}
    for note in (
        ProgressNote.objects.filter(
            care_plan_activity_id__in=[a.pk for a in activities], note_type="CARE_PLAN"
        )
        .select_related("author")
        .order_by("created_at")
    ):
        notes[note.care_plan_activity_id] = note
    items, found = care_plan.outstanding(plan)
    episode = plan.episode
    return {
        # A plan whose episode has ended is read-only (services.writable_care_plan).
        "episode_open": episode.status in EpisodeOfCare.OPEN_STATUSES,
        "episode_ended_at": episode.period_end,
        "version": plan.version,
        "confirmed_at": plan.confirmed_at,
        "confirmed_by": _user_name(plan.confirmed_by),
        "rules_version": care_plan.RULES_VERSION,
        "rules_approval": "illustrative",  # VERIFY: clinical approval of the trigger rules
        "suggested_priority": care_plan.suggested_priority(patient),
        "recommendations": [
            {
                "key": key,
                "name": care_plan.BY_KEY[key]["name"],
                "priority": rec["priority"],
                "why": rec["why"],
                "decided": key in by_key,
            }
            for key, rec in sorted(recs.items(), key=lambda kv: care_plan.RANK[kv[1]["priority"]])
        ],
        "actions": [
            _activity_row(a, notes.get(a.pk), plan, user)
            for a in plan.activities.exclude(action_key="")
            .select_related("responsible")
            .prefetch_related("goals", "participants", "tasks", "triage_tasks")
        ],
        # Clinical staff at the episode's branch: the participants picker.
        "staff": task_assignees.people_at_branch(plan.organization_id, episode.branch_id),
        "goals": [
            care_plan_delivery.goal_row(g)
            for g in plan.goal_rows.select_related("created_by", "ended_by").prefetch_related(
                "activities"
            )
        ],
        "review_date": plan.review_date,
        "formulation": care_plan_delivery.formulation(plan),
        "primary_clinician": (
            {
                "id": str(plan.primary_clinician_id),
                "name": services.user_display(plan.primary_clinician),
            }
            if plan.primary_clinician_id
            else None
        ),
        "primary_candidates": care_plan_delivery.primary_candidates(plan),
        "reviews": [
            care_plan_review.review_row(r) for r in plan.reviews.select_related("reviewed_by")
        ],
        "details": {
            "rationale": plan.rationale,
            "senior_reviewer": str(plan.senior_reviewer_id) if plan.senior_reviewer_id else "",
            "contact_72h_at": plan.contact_72h_at,
            "means_counselling_done": plan.means_counselling_done,
            "goal_items": plan.goal_items,
            "crisis_plan": plan.crisis_plan,
            "family_involvement": plan.family_involvement,
            "advance_statement": plan.advance_statement,
            "naloxone_teaching": plan.naloxone_teaching,
            "oat_offer": plan.oat_offer,
        },
        "other_actions": [
            {"key": a["key"], "name": a["name"]}
            for a in care_plan.CATALOGUE
            if a["key"] not in recs
        ],
        "carried_scores": care_plan.carried_scores(patient),
        "intake": care_plan.intake_context(patient),
        "is_opioid": care_plan.is_opioid(patient),
        "family_consent": care_plan.family_consent(patient),
        "outstanding": items,
        "conflicts": found,
        "needs_safety_plan": care_plan.needs_safety_plan(plan),
        "priority_meaning": care_plan.MEANING,
    }


class CarePlanCatalogueView(APIView):
    def get(self, request):
        return Response({"results": care_plan.served_catalogue()})


class CarePlanWorkspaceView(APIView):
    @clinical_only()
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.get_or_create_care_plan(patient, request.user)
        return Response(_workspace(patient, plan, request.user))


class CarePlanActionDecisionView(APIView):
    @transaction.atomic
    @clinical_only()
    def post(self, request, patient_id, key):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        d = request.data
        note = str(d.get("note") or "").strip()
        if len(note) > 4000:
            raise ValidationError({"note": "Keep the note under 4,000 characters."})
        activity = care_plan.decide_action(
            plan,
            request.user,
            key,
            d.get("decision"),
            priority=d.get("priority", ""),
            instructions=d.get("instructions", ""),
            reason=d.get("reason", ""),
        )
        if note:
            _record_care_plan_note(patient, plan, activity, request.user, note)
        return Response(_workspace(patient, plan, request.user))

    @clinical_only()
    def delete(self, request, patient_id, key):
        """Take back an action from the plan, before it is signed."""
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan.remove_added(plan, key)
        return Response(_workspace(patient, plan, request.user))


def _action(plan, key):
    activity = plan.activities.filter(action_key=key).first()
    if activity is None:
        raise ValidationError({"action_key": "This action is not in the plan."})
    return activity


class CarePlanGoalsView(APIView):
    """POST care/clients/<id>/care-plan/goals/ — add a treatment goal."""

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.add_goal(plan, request.user, request.data)
        return Response(_workspace(patient, plan, request.user), status=status.HTTP_201_CREATED)


class CarePlanGoalView(APIView):
    """PATCH / DELETE a draft goal."""

    @clinical_only()
    def patch(self, request, patient_id, goal_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.edit_goal(plan, request.user, goal_id, request.data)
        return Response(_workspace(patient, plan, request.user))

    @clinical_only()
    def delete(self, request, patient_id, goal_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.remove_goal(plan, request.user, goal_id)
        return Response(_workspace(patient, plan, request.user))


class CarePlanGoalEndView(APIView):
    """POST …/goals/<id>/end/ — end a signed goal with its coded outcome."""

    @clinical_only()
    def post(self, request, patient_id, goal_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.end_goal(
            plan, request.user, goal_id, request.data.get("outcome"), request.data.get("reason")
        )
        return Response(_workspace(patient, plan, request.user))


class CarePlanActionDeliveryView(APIView):
    """PATCH …/actions/<key>/delivery/ — goals, responsible clinician,
    participants and frequency of one action."""

    @clinical_only()
    def patch(self, request, patient_id, key):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.assign(plan, request.user, _action(plan, key), request.data)
        return Response(_workspace(patient, plan, request.user))


class CarePlanActionSessionView(APIView):
    """POST …/actions/<key>/sessions/ — book a session of a signed action with
    its responsible clinician."""

    @clinical_only()
    def post(self, request, patient_id, key):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        appointment = care_plan_delivery.book_session(
            plan, request.user, _action(plan, key), request.data
        )
        return Response(
            {"id": str(appointment.pk), "scheduled_for": appointment.scheduled_for},
            status=status.HTTP_201_CREATED,
        )


class CarePlanGoalProgressView(APIView):
    """POST …/goals/<id>/progress/ — record progress against a signed goal."""

    @clinical_only()
    def post(self, request, patient_id, goal_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_review.record_progress(
            plan,
            request.user,
            goal_id,
            request.data.get("status"),
            request.data.get("note"),
            request.data.get("source_note") or None,
        )
        return Response(_workspace(patient, plan, request.user), status=status.HTTP_201_CREATED)


class CarePlanReviewView(APIView):
    """POST …/care-plan/reviews/ — record a review decision and the next review date."""

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_review.record_review(plan, request.user, request.data)
        return Response(_workspace(patient, plan, request.user), status=status.HTTP_201_CREATED)


class CarePlanActionView(APIView):
    """GET …/actions/<key>/ — one intervention: client, plan, goals, what is
    expected, deliveries, sessions and recent notes (read-time)."""

    def get(self, request, patient_id, key):
        patient = _patient(patient_id)
        plan = services.get_or_create_care_plan(patient, request.user)
        return Response(
            care_plan_delivery.intervention_view(plan, _action(plan, key), request.user)
        )


class CarePlanActionCompleteView(APIView):
    """POST …/actions/<key>/complete/ {summary} — close an action whose work is done."""

    @clinical_only()
    def post(self, request, patient_id, key):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan_delivery.complete_action(
            plan,
            request.user,
            _action(plan, key),
            request.data.get("summary"),
            request.data.get("goal_outcomes"),
        )
        return Response(_workspace(patient, plan, request.user))


class CarePlanAcceptRemainingView(APIView):
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        care_plan.accept_remaining(plan, request.user)
        return Response(_workspace(patient, plan, request.user))


def _coded(valueset_id, value, field, message):
    if value and value not in services._valid_codes(valueset_id):
        raise ValidationError({field: message})
    return value or ""


def _clean_goals(rows):
    from datetime import date

    if not isinstance(rows, list):
        raise ValidationError({"goal_items": "Send a list of goals."})
    goals = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        key = str(r.get("action_key") or "")
        if key and key not in care_plan.BY_KEY:
            raise ValidationError({"goal_items": "A goal is linked to an unknown action."})
        review = str(r.get("review_date") or "")
        if review:
            try:
                date.fromisoformat(review)
            except ValueError as exc:
                raise ValidationError({"goal_items": "Enter the review date as a date."}) from exc
        goals.append(
            {
                "goal": str(r.get("goal") or "")[:500],
                "action_key": key,
                "formulation": _coded(
                    "formulation-5p",
                    str(r.get("formulation") or ""),
                    "goal_items",
                    "Choose a formulation heading from the list.",
                ),
                "owner": str(r.get("owner") or "")[:150],
                "review_date": review,
                "source": str(r.get("source") or "")[:80],
            }
        )
    return goals


class CarePlanDetailsView(APIView):
    FIELDS = [
        "rationale",
        "contact_72h_at",
        "means_counselling_done",
        "crisis_plan",
        "family_involvement",
        "advance_statement",
        "naloxone_teaching",
    ]

    @clinical_only()
    def patch(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        data = request.data
        if "goal_items" in data:
            plan.goal_items = _clean_goals(data["goal_items"])
        if "primary_clinician" in data:
            care_plan_delivery.set_primary_clinician(plan, request.user, data["primary_clinician"])
        if "formulation" in data:
            text = str(data["formulation"] or "").strip()
            if len(text) > 4000:
                raise ValidationError(
                    {"formulation": "Keep the formulation under 4,000 characters."}
                )
            plan.formulation = text
        if "review_date" in data:
            plan.review_date = care_plan_review.check_review_date(data["review_date"])
        if "oat_offer" in data:
            plan.oat_offer = _coded(
                "oat-offer", data["oat_offer"], "oat_offer", "Choose an option from the list."
            )
        for field in self.FIELDS:
            if field in data:
                setattr(
                    plan,
                    field,
                    data[field] if data[field] != "" or field != "contact_72h_at" else None,
                )
        if "senior_reviewer" in data:
            if data["senior_reviewer"]:
                senior = get_object_or_404(User, pk=data["senior_reviewer"])
                if not plan_extras.can_cosign(senior):
                    raise ValidationError({"senior_reviewer": "That person cannot co-sign."})
                if senior.pk == request.user.pk:
                    raise ValidationError(
                        {"senior_reviewer": "Choose someone other than yourself to co-sign."}
                    )
                plan.senior_reviewer = senior
            else:
                plan.senior_reviewer = None
        plan.updated_by = request.user
        plan.save()
        if "contact_72h_at" in data:
            # The field was set from the request text; read it back as a datetime.
            plan.refresh_from_db(fields=["contact_72h_at"])
        if "contact_72h_at" in data and plan.contact_72h_at:
            # Booked as soon as it is agreed, so the contact is on the follow-up
            # worklist whether or not the care plan has been signed yet.
            care_plan.book_72h_contact(plan, request.user)
        return Response(_workspace(patient, plan, request.user))


class CarePlanConfirmView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        had_conflict = bool(care_plan.outstanding(plan, signer=request.user)[1])
        care_plan.confirm_plan(
            plan, request.user, bulk_reviewed=request.data.get("bulk_reviewed") is True
        )
        if had_conflict and plan.senior_reviewer_id:
            what = (
                f"Care plan v{plan.version} for a client whose plan conflicts with their priority"
            )
            req = plan_extras.request_cosign(
                patient, request.user, "CARE_PLAN_CONFLICT", what, "CarePlan", plan.pk
            )
            # One open request per plan: a later signed version is what the senior
            # now reviews, so the open request names it rather than an older one.
            if req.what != what:
                req.what = what
                req.save(update_fields=["what"])
        return Response(_workspace(patient, plan, request.user))


class SeniorsView(APIView):
    """Users who may co-sign, for the 'senior review' picker."""

    def get(self, request):
        users = users_with_permission(["clinical.cosign"], request.user.organization_id)
        # Nobody co-signs their own decision.
        return Response(
            {
                "results": [
                    {"id": str(u.pk), "name": _user_name(u)}
                    for u in users
                    if u.pk != request.user.pk
                ]
            }
        )


class PlanTaskView(APIView):
    @clinical_only()
    def patch(self, request, pk):
        task = get_object_or_404(CarePlanTask, pk=pk)
        done = request.data.get("done")
        if done is True:
            task.done_at, task.done_by = timezone.now(), request.user
        elif done is False:
            task.done_at, task.done_by = None, None
        else:
            raise ValidationError({"done": "Send true or false."})
        task.save()
        return Response(_activity_row(task.activity))


# ── safety plan ──


def _safety_row(plan):
    from apps.documents.signatures import signature_row

    return {
        "id": str(plan.id),
        "version": plan.version,
        "signed_at": plan.signed_at,
        "signed_by": _user_name(plan.signed_by),
        "copy_given_at": plan.copy_given_at,
        # The client's and the witness's signatures on this version (2026-11-26).
        "signatures": [signature_row(r) for r in plan_extras.current_signatures(plan)],
        **{f: getattr(plan, f) for f in plan_extras.SAFETY_FIELDS},
        # Meeting 2026-12-18: a plan that could not yet be established with the client.
        "deferred_at": plan.deferred_at,
        "deferred_by": _user_name(plan.deferred_by),
        "deferred_reason": plan.deferred_reason,
        "revisit_by": plan.revisit_by,
    }


class SafetyPlanView(APIView):
    def get(self, request, patient_id):
        """Opens the editable plan (creating a draft or a revision). With
        ?peek=1 it only reads the latest version and creates nothing — null when
        the client has none — so viewing never starts a revision."""
        patient = _patient(patient_id)
        if request.query_params.get("peek") == "1":
            latest = episode_scope.in_current_episode(
                SafetyPlan.objects.filter(patient=patient), patient
            ).first()
            return Response(_safety_row(latest) if latest else None)
        plan = plan_extras.open_safety_plan(patient, request.user)
        return Response(_safety_row(plan))

    @clinical_only()
    def put(self, request, patient_id):
        patient = _patient(patient_id)
        plan = episode_scope.in_current_episode(
            SafetyPlan.objects.filter(patient=patient, signed_at__isnull=True), patient
        ).first()
        if plan is None:
            raise ValidationError({"detail": "Open the safety plan first."})
        return Response(_safety_row(plan_extras.save_safety_plan(plan, request.data)))


class SafetyPlanSignView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = episode_scope.in_current_episode(
            SafetyPlan.objects.filter(patient=patient, signed_at__isnull=True), patient
        ).first()
        if plan is None:
            raise ValidationError({"detail": "There is no draft safety plan to sign."})
        return Response(
            _safety_row(
                plan_extras.sign_safety_plan(plan, request.user, request.data.get("signatures"))
            )
        )


class SafetyPlanDeferView(APIView):
    """Unable to establish a safety plan with the client yet: why, and when it
    will be revisited (plan_extras.defer_safety_plan)."""

    @clinical_only()
    def post(self, request, patient_id):
        from django.utils.dateparse import parse_datetime

        patient = _patient(patient_id)
        plan = plan_extras.open_safety_plan(patient, request.user)
        raw = request.data.get("revisit_by")
        revisit_by = parse_datetime(raw) if isinstance(raw, str) else None
        if revisit_by is not None and timezone.is_naive(revisit_by):
            revisit_by = timezone.make_aware(revisit_by)
        return Response(
            _safety_row(
                plan_extras.defer_safety_plan(
                    plan, request.user, request.data.get("reason"), revisit_by
                )
            )
        )


class SafetyPlanCopyView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        plan = episode_scope.in_current_episode(
            SafetyPlan.objects.filter(patient=patient, signed_at__isnull=False), patient
        ).first()
        if plan is None:
            raise ValidationError({"detail": "There is no signed safety plan."})
        return Response(_safety_row(plan_extras.give_copy(plan)))


# ── MDT ──


def _mdt_row(r):
    return {
        "id": str(r.id),
        "scheduled_for": r.scheduled_for,
        "held_at": r.held_at,
        "attendees": r.attendees,
        "notes": r.notes,
        "outcome": r.outcome,
        "dissent": r.dissent,
        "next_review": r.next_review,
    }


# ── nursing care plan ──


def _nursing_row(n):
    return {
        "id": str(n.id),
        "problem": n.problem,
        "goal": n.goal,
        "interventions": n.interventions,
        "evaluations": n.evaluations,
        "action_key": n.activity.action_key if n.activity_id else "",
        "action_name": n.activity.title if n.activity_id else "",
        "recorded_by": _user_name(n.recorded_by),
        "recorded_at": n.recorded_at,
    }


class NursingCarePlanView(APIView):
    def get(self, request, patient_id):
        plan = services.get_or_create_care_plan(_patient(patient_id), request.user)
        rows = plan.nursing_entries.select_related("activity", "recorded_by")
        return Response({"results": [_nursing_row(n) for n in rows]})

    @clinical_only()
    def post(self, request, patient_id):
        plan = services.writable_care_plan(_patient(patient_id), request.user)
        entry = plan_extras.add_nursing_problem(plan, request.user, request.data)
        return Response(_nursing_row(entry), status=status.HTTP_201_CREATED)


class NursingEvaluationView(APIView):
    @clinical_only()
    def post(self, request, pk):
        entry = get_object_or_404(NursingCarePlanEntry, pk=pk)
        return Response(
            _nursing_row(plan_extras.evaluate_nursing_problem(entry, request.user, request.data))
        )


class MdtView(APIView):
    def get(self, request, patient_id):
        plan = services.get_or_create_care_plan(_patient(patient_id), request.user)
        return Response({"results": [_mdt_row(r) for r in plan.mdt_reviews.all()]})

    @clinical_only()
    def post(self, request, patient_id):
        plan = services.writable_care_plan(_patient(patient_id), request.user)
        review = plan_extras.schedule_mdt(plan, request.user, request.data.get("scheduled_for"))
        return Response(_mdt_row(review), status=status.HTTP_201_CREATED)


class MdtRecordView(APIView):
    @clinical_only()
    def post(self, request, pk):
        review = get_object_or_404(MdtReview, pk=pk)
        return Response(_mdt_row(plan_extras.record_mdt(review, request.user, request.data)))


# ── co-sign ──


def _cosign_row(r, kind=""):
    return {
        "id": str(r.id),
        "patient_id": str(r.patient_id),
        "patient_name": r.patient.get_full_name(),
        "kind": r.kind,
        "what": r.what,
        "status": r.status,
        "requested_by": _user_name(r.requested_by),
        "requested_at": r.requested_at,
        "decided_by": _user_name(r.decided_by),
        "decided_at": r.decided_at,
        "decline_reason": r.decline_reason,
        "thread": r.thread,
        "inbox_kind": kind,
    }


class ClientCosignView(APIView):
    def get(self, request, patient_id):
        rows = episode_scope.in_current_episode(
            CosignRequest.objects.filter(patient_id=patient_id), patient_id
        ).select_related("patient", "requested_by", "decided_by")
        return Response({"results": [_cosign_row(r) for r in rows]})

    def post(self, request, patient_id):
        patient = _patient(patient_id)
        what = str(request.data.get("what", "")).strip()
        if len(what) < 5:
            raise ValidationError({"what": "Say what needs a senior signature."})
        req = plan_extras.request_cosign(
            patient, request.user, request.data.get("kind") or "GENERAL", what
        )
        return Response(_cosign_row(req), status=status.HTTP_201_CREATED)


class CosignDecideView(APIView):
    def post(self, request, pk):
        req = get_object_or_404(CosignRequest.objects.select_related("patient"), pk=pk)
        plan_extras.decide_cosign(
            req, request.user, request.data.get("action"), request.data.get("note", "")
        )
        return Response(_cosign_row(req))


class CosignAcknowledgeView(APIView):
    def post(self, request, pk):
        req = get_object_or_404(CosignRequest.objects.select_related("patient"), pk=pk)
        return Response(_cosign_row(plan_extras.acknowledge_declined(req, request.user)))


class DecisionInboxView(APIView):
    def get(self, request):
        items = plan_extras.inbox(request.user)
        results = [_cosign_row(r, kind) for r, kind in items]
        from apps.sysadmin_audit.audit import log_view

        from . import psychiatric_review_request

        for task in psychiatric_review_request.inbox(request.user):
            log_view(task)
            results.append(psychiatric_review_request.row(task, include_sbar=True))
        return Response({"results": results})
