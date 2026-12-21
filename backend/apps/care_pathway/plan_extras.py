"""Safety plan, MDT review and senior co-signature (mockup v4 stage 4)."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission

from . import episode_scope
from .models import CosignRequest, MdtReview, NursingCarePlanEntry, SafetyPlan

SAFETY_FIELDS = [
    "warning_signs",
    "coping",
    "self_talk",
    "places_people_distract",
    "people_to_ask",
    "professionals",
    "safer_surroundings",
    "reasons_for_living",
    "keepsake",
    "language",
]


# ── safety plan ──


@transaction.atomic
def open_safety_plan(patient, user):
    """The editable plan: the open draft, else a clone of the signed one as the
    next version (a signed plan is never edited), else a blank v1."""
    plans = SafetyPlan.objects.filter(patient=patient)
    current_plans = episode_scope.in_current_episode(plans, patient)
    draft = current_plans.filter(signed_at__isnull=True).first()
    if draft:
        return draft
    latest = current_plans.first()
    values = {f: getattr(latest, f) for f in SAFETY_FIELDS} if latest else {}
    version = (plans.order_by("-version").values_list("version", flat=True).first() or 0) + 1
    return SafetyPlan.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        version=version,
        **values,
    )


def save_safety_plan(plan, data):
    if plan.signed_at:
        raise ValidationError(
            {"detail": "A signed safety plan cannot be edited — start a revision."}
        )
    for field in SAFETY_FIELDS:
        if field in data:
            setattr(plan, field, data[field] or "")
    if plan.language not in ("en", "sw"):
        raise ValidationError({"language": "Use en or sw."})
    plan.save()
    return plan


DEFER_REASON_MIN = 10
DEFER_MAX_DAYS = 7


@transaction.atomic
def defer_safety_plan(plan, user, reason, revisit_by):
    """Meeting 2026-12-18: "unable to establish a safety plan with the client".
    Recorded on the open draft with the reason and when it will be revisited; the
    client's Safety Plan tasks stay open (in progress), due at that time, so the
    plan is not lost. Signing the plan later is what completes them."""
    from apps.sysadmin_audit.audit import write_event
    from apps.sysadmin_audit.models import AuditLogEntry

    from .models import CareTask

    plan = SafetyPlan.objects.select_for_update().get(pk=plan.pk)
    if plan.signed_at:
        raise ValidationError({"detail": "This version is signed — start a revision."})
    reason = (reason or "").strip()
    if len(reason) < DEFER_REASON_MIN:
        raise ValidationError({"reason": "Say why a plan can't be established with the client."})
    now = timezone.now()
    if revisit_by is None or revisit_by <= now:
        raise ValidationError({"revisit_by": "Choose when the plan will be revisited."})
    if revisit_by > now + timedelta(days=DEFER_MAX_DAYS):
        raise ValidationError(
            {"revisit_by": f"Revisit within {DEFER_MAX_DAYS} days — the risk is current."}
        )
    plan.deferred_at = now
    plan.deferred_by = user
    plan.deferred_reason = reason
    plan.revisit_by = revisit_by
    plan.save(
        update_fields=["deferred_at", "deferred_by", "deferred_reason", "revisit_by", "updated_at"]
    )
    tasks = episode_scope.in_current_episode(
        CareTask.objects.filter(
            patient=plan.patient, action_code="safety_plan", status__in=CareTask.OPEN_STATUSES
        ),
        plan.patient,
    )
    tasks.update(status="PENDING", due_at=revisit_by, updated_at=now)
    write_event(
        plan.organization_id,
        AuditLogEntry.ACTION_UPDATE,
        "SafetyPlan",
        plan.id,
        {"deferred": True, "revisit_by": revisit_by.isoformat(), "version": plan.version},
    )
    return plan


def safety_plan_content(plan):
    """What the client's and the witness's signatures on a version attest to:
    that version's own words (owner decisions 2026-11-26)."""
    return {
        "patient": str(plan.patient_id),
        "safety_plan": str(plan.pk),
        "version": plan.version,
        **{field: getattr(plan, field) for field in SAFETY_FIELDS},
    }


def current_signatures(plan):
    """The client's and the witness's signatures on this version as it reads now."""
    from apps.documents.signatures import content_sha256

    current = content_sha256(safety_plan_content(plan))
    return list(
        plan.signatures.filter(content_sha256=current)
        .select_related("captured_by")
        .order_by("captured_at")
    )


@transaction.atomic
def sign_safety_plan(plan, user, signatures=None):
    """The clinician signs the version; the client signs it with them — drawn on
    screen, or recorded as unable to sign with the reason — and the clinician
    witnesses (owner decisions 2026-11-26). The client's signature is required,
    with "unable to sign" as the alternative, so signing is never blocked."""
    from apps.accounts.practitioner_profile import require_current_licence
    from apps.documents import signatures as party_signatures
    from apps.documents.models import PartySignature

    require_current_licence(user)
    plan = SafetyPlan.objects.select_for_update().get(pk=plan.pk)
    if plan.signed_at:
        raise ValidationError({"detail": "Already signed."})
    if not (plan.warning_signs.strip() or plan.people_to_ask.strip()):
        raise ValidationError(
            {"detail": "Add warning signs or the people to ask for help before signing."}
        )
    if not isinstance(signatures, dict) or not isinstance(signatures.get("client"), dict):
        raise ValidationError(
            {
                "signatures": "The client signs their safety plan with you (or record why "
                "they cannot), and you sign as witness."
            }
        )
    client = {**signatures["client"], "name": plan.patient.get_full_name()}
    party_signatures.sign_target(
        {"safety_plan": plan},
        plan.patient,
        user,
        PartySignature.ROLE_CLIENT,
        client,
        signatures.get("witness"),
        party_signatures.content_sha256(safety_plan_content(plan)),
        allow_unable=True,
    )
    plan.signed_at = timezone.now()
    plan.signed_by = user
    plan.save(update_fields=["signed_at", "signed_by", "updated_at"])
    from .triage_care_plan import safety_plan_signed

    safety_plan_signed(plan.patient, user)
    return plan


def give_copy(plan):
    if not plan.signed_at:
        raise ValidationError({"detail": "Sign the safety plan before giving the client a copy."})
    plan.copy_given_at = timezone.now()
    plan.save(update_fields=["copy_given_at", "updated_at"])
    return plan


# ── MDT review ──


def schedule_mdt(plan, user, scheduled_for):
    if not scheduled_for:
        raise ValidationError({"scheduled_for": "Choose a date."})
    return MdtReview.objects.create(
        organization_id=plan.organization_id,
        care_plan=plan,
        patient=plan.patient,
        scheduled_for=scheduled_for,
        recorded_by=user,
    )


def record_mdt(review, user, data):
    if review.held_at:
        raise ValidationError({"detail": "This review has already been recorded."})
    if not str(data.get("notes", "")).strip():
        raise ValidationError({"notes": "Record what was discussed."})
    review.held_at = timezone.now()
    review.attendees = data.get("attendees", "")
    review.notes = data["notes"]
    review.outcome = data.get("outcome", "")
    review.dissent = str(data.get("dissent", "") or "").strip()
    review.next_review = data.get("next_review") or None
    review.recorded_by = user
    review.save()
    if review.next_review:
        schedule_mdt(review.care_plan, user, review.next_review)
    return review


# ── nursing care plan ──


def add_nursing_problem(plan, user, data):
    problem = str(data.get("problem", "")).strip()
    goal = str(data.get("goal", "")).strip()
    if not problem or not goal:
        raise ValidationError({"problem": "Problem and goal are required."})
    activity = None
    if data.get("action_key"):
        activity = (
            plan.activities.exclude(decision="DECLINED")
            .filter(action_key=data["action_key"])
            .first()
        )
        if activity is None:
            raise ValidationError({"action_key": "Link to an action that is in the plan."})
    entry = NursingCarePlanEntry.objects.create(
        organization_id=plan.organization_id,
        care_plan=plan,
        patient=plan.patient,
        activity=activity,
        problem=problem[:300],
        goal=goal[:300],
        interventions=str(data.get("interventions", "")).strip(),
        recorded_by=user,
    )
    if str(data.get("evaluation", "")).strip():
        evaluate_nursing_problem(entry, user, data)
    return entry


def evaluate_nursing_problem(entry, user, data):
    """Append an evaluation — earlier ones stay, with who wrote them and when."""
    text = str(data.get("evaluation", "")).strip()
    if not text:
        raise ValidationError({"evaluation": "Write the evaluation."})
    entry.evaluations = [
        *entry.evaluations,
        {
            "text": text,
            "by": user.get_full_name() or str(user),
            "by_id": str(user.pk),
            "at": timezone.now().isoformat(),
        },
    ]
    entry.save(update_fields=["evaluations", "updated_at"])
    return entry


# ── co-signature ──


def can_cosign(user):
    return has_permission(user, "clinical.cosign")


def request_cosign(patient, user, kind, what, subject_type="", subject_id=""):
    # One open request per subject: two identical orders are two requests.
    match = (
        {"subject_type": subject_type, "subject_id": str(subject_id)}
        if subject_id
        else {"what": what}
    )
    existing = CosignRequest.objects.filter(
        patient=patient, kind=kind, status="REQUESTED", **match
    ).first()
    if existing:
        return existing
    return CosignRequest.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        kind=kind,
        what=what,
        subject_type=subject_type,
        subject_id=str(subject_id),
        requested_by=user,
    )


@transaction.atomic
def decide_cosign(req, user, action, note=""):
    req.refresh_from_db(from_queryset=type(req).objects.select_for_update())
    if req.status != "REQUESTED":
        raise ValidationError({"detail": "This request has already been decided."})
    order_confirmation = req.subject_type == "PrescriptionItem" and req.kind in (
        "TELEPHONE_ORDER",
        "PRN_ORDER",
    )
    if order_confirmation:
        # Who may decide is the order's own rule (interventions.may_confirm): a
        # telephone order only by the prescriber who gave it.
        from apps.clinical_encounter.models import PrescriptionItem

        from . import interventions

        item = PrescriptionItem.objects.filter(pk=req.subject_id).first()
        if item is None or not interventions.may_confirm(item, user):
            raise PermissionDenied(
                "Only the prescriber who gave this telephone order can decide it."
                if req.kind == "TELEPHONE_ORDER"
                else "Only a senior clinician can co-sign."
            )
    elif not can_cosign(user):
        raise PermissionDenied("Only a senior clinician can co-sign.")
    if req.requested_by_id == user.pk:
        raise PermissionDenied("You cannot co-sign your own request.")
    note = (note or "").strip()
    now = timezone.now()
    if action == "SIGN":
        from apps.accounts.practitioner_profile import require_current_licence

        require_current_licence(user)
        if req.subject_type == "LegalForm":
            from . import legal_forms

            legal_forms.complete_cosigned(req, user)
        if req.subject_type == "PrescriptionItem" and req.kind in (
            "TELEPHONE_ORDER",
            "PRN_ORDER",
        ):
            from . import interventions

            interventions.apply_confirmation(req, user, "SIGN")
        req.status = "SIGNED"
        req.decided_by, req.decided_at = user, now
    elif action == "DECLINE":
        if len(note) < 5:
            raise ValidationError(
                {"note": "Give a reason for declining (returned to the requester)."}
            )
        if req.subject_type == "PrescriptionItem" and req.kind in (
            "TELEPHONE_ORDER",
            "PRN_ORDER",
        ):
            from . import interventions

            # A declined order is never confirmed, so it is never administered.
            interventions.apply_confirmation(req, user, "DECLINE", note)
        req.status = "DECLINED"
        req.decline_reason = note
        req.decided_by, req.decided_at = user, now
    elif action == "DISCUSS":
        if len(note) < 5:
            raise ValidationError({"note": "Write what you want to discuss."})
        req.thread = [
            *req.thread,
            {"by": user.get_full_name() or str(user), "at": now.isoformat(), "note": note},
        ]
    else:
        raise ValidationError({"action": "Use SIGN, DECLINE or DISCUSS."})
    req.save()
    return req


def acknowledge_declined(req, user):
    if req.status != "DECLINED":
        raise ValidationError({"detail": "Only a declined request can be acknowledged."})
    if req.requested_by_id != user.pk:
        raise PermissionDenied("Only the requester can acknowledge a returned request.")
    req.status = "ACKNOWLEDGED"
    req.save(update_fields=["status", "updated_at"])
    return req


def inbox(user):
    """Needs-my-decision: requests waiting for a senior (not mine), and my own
    declined requests that came back, and discussions awaiting my reply."""
    from apps.clinical_encounter.models import PrescriptionItem

    items = []
    open_requests = CosignRequest.objects.filter(status="REQUESTED").exclude(requested_by=user)
    named = {
        str(pk)
        for pk in PrescriptionItem.objects.filter(authorised_by__isnull=False).values_list(
            "pk", flat=True
        )
    }
    if can_cosign(user):
        # A telephone order goes to the prescriber who gave it, not every senior
        # (one placed before prescribers were named still goes to the seniors).
        for r in open_requests:
            if r.kind == "TELEPHONE_ORDER" and r.subject_id in named:
                continue
            items.append((r, "cosign"))
    mine_to_confirm = [
        str(pk)
        for pk in PrescriptionItem.objects.filter(
            authorised_by=user, cosigned_at__isnull=True
        ).values_list("pk", flat=True)
    ]
    for r in open_requests.filter(kind="TELEPHONE_ORDER", subject_id__in=mine_to_confirm):
        items.append((r, "cosign"))
    mine = CosignRequest.objects.filter(requested_by=user)
    for r in mine.filter(status="DECLINED"):
        items.append((r, "returned"))
    for r in mine.filter(status="REQUESTED").exclude(thread=[]):
        items.append((r, "discuss"))
    return items
