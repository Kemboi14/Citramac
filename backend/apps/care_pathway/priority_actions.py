"""Priority Clinical Actions (meeting 2026-12-18).

The assessments triage recommends for an immediate risk (suicide risk and safety
plan, withdrawal scales, urgent medical review, safeguarding, enhanced
observation) are done between triage and intake, not lost behind a long intake.

Two rules, both views over the shared Task store (CareTask, FHIR R4 Task) — no
new clinical record:

- **Triage sign-off.** Each recommended priority assessment must be completed
  or assigned to a named person (a Section N task, or a task the signature
  raises) before triage is signed. A clinician who judges one is not needed
  records why (`n_not_needed_reason`), which is kept on the signed triage.
- **The Priority Clinical Actions stop.** The client's open tasks raised by
  triage, in the current episode, each with the screen it is done on. Shown on
  the journey line between Triage and Intake, on the client banner and on the
  caseload.
"""

from .models import CareTask, EpisodeOfCare

# The recommended actions that are assessments of an immediate risk. Others —
# psychiatric review (recommended for everyone), comprehensive intake (the next
# stage itself), emergency intervention (done at once, not assigned) — are not
# held at sign-off.
PRIORITY_ACTIONS = (
    "suicide_risk_assessment",
    "safety_plan",
    "urgent_medical_review",
    "withdrawal_monitoring",
    "pawss",
    "ciwa_ar",
    "cows",
    "detox_assessment",
    "safeguarding_intervention",
    "enhanced_observation",
)

# A task the signature raises itself (triage_sign_v4._plan), by focus, that
# covers a recommended action: its assignee is chosen in "Tasks raised when you
# sign", so it counts as assigned.
SIGNING_FOCUS_COVERS = {"URGENT_MEDICAL_REVIEW": "urgent_medical_review"}

NOT_NEEDED_KEY = "n_not_needed_reason"
NOT_NEEDED_MIN = 10


def _covered(te):
    """Action codes already assigned (open) or completed on this triage."""
    if te is None:
        return set()
    rows = CareTask.objects.filter(triage_encounter=te).exclude(status="CANCELLED")
    codes = set(rows.values_list("action_code", flat=True))
    for focus, code in SIGNING_FOCUS_COVERS.items():
        if focus.lower() in codes:
            codes.add(code)
    return codes


def pending_recommendations(te, recommended, labels, plan=()):
    """[{"code", "label"}]: recommended priority assessments neither completed nor
    assigned. `plan` is the signature's own task plan, whose assignees are
    required separately, so a planned focus counts as assigned."""
    covered = _covered(te)
    covered |= {
        SIGNING_FOCUS_COVERS[p["focus"]] for p in plan if p["focus"] in SIGNING_FOCUS_COVERS
    }
    out = []
    for code in recommended:
        if (
            code in PRIORITY_ACTIONS
            and code not in covered
            and code not in {o["code"] for o in out}
        ):
            out.append({"code": code, "label": labels.get(("triage-action", code), code)})
    return out


def sign_problems(te, answers, recommended, labels, plan):
    """The sign-off problem, or none: pending assessments without a recorded reason."""
    pending = pending_recommendations(te, recommended, labels, plan)
    if not pending:
        return []
    if len((answers.get(NOT_NEEDED_KEY) or "").strip()) >= NOT_NEEDED_MIN:
        return []
    names = ", ".join(p["label"] for p in pending)
    return [
        (
            f"Recommended assessments still pending — complete or assign them, or say why "
            f"they are not needed: {names}",
            NOT_NEEDED_KEY,
        )
    ]


def _open_tasks_for(patient_ids):
    """Open tasks raised by a triage of the client's open episode."""
    return CareTask.objects.filter(
        patient_id__in=patient_ids,
        triage_encounter__isnull=False,
        triage_encounter__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
        status__in=CareTask.OPEN_STATUSES,
    )


def _open_tasks(patient):
    return _open_tasks_for([patient.pk]).select_related("assignee").order_by("due_at", "created_at")


def open_counts(patient_ids):
    """{patient_id: number of open Priority Clinical Actions} for the caseload."""
    from django.db.models import Count

    return dict(
        _open_tasks_for(patient_ids)
        .values("patient_id")
        .annotate(n=Count("id"))
        .values_list("patient_id", "n")
    )


def open_count(patient):
    return _open_tasks(patient).count()


def items(patient):
    """The client's open Priority Clinical Actions, most urgent first."""
    from .services import user_display
    from .triage_care_plan import task_link

    rank = {"asap": 0, "urgent": 1, "routine": 2, "": 3}
    rows = sorted(
        _open_tasks(patient),
        key=lambda t: (
            0 if t.action_code in PRIORITY_ACTIONS else 1,
            rank.get(t.priority, 3),
            t.due_at.isoformat() if t.due_at else "~",
        ),
    )
    return [
        {
            "id": str(t.id),
            "action_code": t.action_code,
            "label": t.action_label,
            "detail": t.action_detail,
            "status": t.status,
            "priority": t.priority,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "assignee": user_display(t.assignee) if t.assignee_id else t.owner,
            "assignee_id": str(t.assignee_id) if t.assignee_id else None,
            "triage_encounter_id": str(t.triage_encounter_id),
            "link": task_link(t),
        }
        for t in rows
    ]
