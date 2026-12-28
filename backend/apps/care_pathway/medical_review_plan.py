"""
The plan of a medical review, as actions the signature carries out (owner
decision 2026-12-28): the prescriber chooses what happens next, and signing
raises each one where it is done. Nothing is entered a second time, and one
action that fails signs nothing (medical_review.sign is one transaction).

FHIR R4: no new store. Laboratory tests are ServiceRequests (lims.LabOrder);
repeat vital signs, nursing instructions, other actions and the transfer are
Tasks (CareTask); the observation level is its own record. The review keeps
only references to them. Medicines are never ordered from here: the
prescribing screen makes the allergy and duplicate checks.

A task names one person, never a team: nursing work goes to a nurse, any other
action to any clinical staff, all with access to the episode's branch.
"""

from datetime import datetime

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.access import users_with_permission
from apps.lims.models import LabOrder

from . import facility_time, task_assignees
from .models import CareTask, ObservationLevelChange

LAB_TESTS = "LAB_TESTS"
REPEAT_VITALS = "REPEAT_VITALS"
OBSERVATION_LEVEL = "OBSERVATION_LEVEL"
PSYCHIATRIC_REVIEW = "PSYCHIATRIC_REVIEW"
NURSING_INSTRUCTION = "NURSING_INSTRUCTION"
OTHER = "OTHER"
# Once per review; an instruction or a written action may be given several times.
SINGLE = (LAB_TESTS, REPEAT_VITALS, OBSERVATION_LEVEL, PSYCHIATRIC_REVIEW)
KINDS = (*SINGLE, NURSING_INSTRUCTION, OTHER)

# Tasks raised by a plan point back to the review they came from.
FOCUS = "MEDICAL_REVIEW_PLAN"
VITALS_TASK = "medical_repeat_vitals"
TASK_CODES = {
    REPEAT_VITALS: VITALS_TASK,
    NURSING_INSTRUCTION: "medical_nursing_instruction",
    OTHER: "medical_other_action",
}
NURSE_ROLE_KEYS = ("nurse", "ward_nurse")

# Bounds on one request, not clinical rules.
MAX_ACTIONS = 15
MAX_TESTS = 30
MAX_NOTE = 2000
MAX_TEXT = 250

URGENCY = {"asap": "Emergency", "urgent": "Urgent"}


def staff(patient, episode):
    """[{"id", "name", "nurse"}] — who a plan's task can be given to."""
    people = task_assignees.people_at_branch(
        patient.organization_id, episode.branch_id if episode else None
    )
    nurses = {
        str(pk)
        for pk in users_with_permission([task_assignees.CODENAME], patient.organization_id)
        .filter(roles__system_key__in=NURSE_ROLE_KEYS, roles__is_active=True)
        .values_list("pk", flat=True)
    }
    return [{**person, "nurse": person["id"] in nurses} for person in people]


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _short(row, field, words, least=3):
    text = _text(row.get(field))
    if len(text) < least:
        raise ValueError(f"write {words}")
    if len(text) > MAX_TEXT:
        raise ValueError(f"keep {words} under {MAX_TEXT} characters")
    return text


def _when(row):
    try:
        due = facility_time.make_local_aware(datetime.fromisoformat(str(row.get("due_at") or "")))
    except ValueError as exc:
        raise ValueError("choose when it is due") from exc
    if due <= timezone.now():
        raise ValueError("the time must be in the future")
    return due


def _clean_action(row, people):
    """One action, checked. Raises ValueError with what is missing."""
    kind = row["kind"]
    if kind == LAB_TESTS:
        codes = row.get("codes")
        if not isinstance(codes, list) or not codes:
            raise ValueError("choose at least one test")
        if len(codes) > MAX_TESTS or not all(isinstance(c, str) for c in codes):
            raise ValueError("choose the tests from the list")
        return {
            "kind": kind,
            "codes": list(dict.fromkeys(codes)),
            "priority": _text(row.get("priority")) or "routine",
        }
    if kind == OBSERVATION_LEVEL:
        return {
            "kind": kind,
            "level": _text(row.get("level")),
            "reason": _short(row, "reason", "the reason"),
        }
    if kind == PSYCHIATRIC_REVIEW:
        return {"kind": kind, "urgent": row.get("urgent") is True}
    person = people.get(str(row.get("assignee") or ""))
    if person is None or (kind != OTHER and not person["nurse"]):
        raise ValueError("choose who does it" if kind == OTHER else "choose the nurse")
    return {
        "kind": kind,
        "text": (
            "Repeat vital signs"
            if kind == REPEAT_VITALS
            else _short(row, "text", "what is to be done")
        ),
        "assignee": person,
        "due_at": _when(row),
    }


LABELS = {
    LAB_TESTS: "Laboratory tests",
    REPEAT_VITALS: "Repeat vital signs",
    OBSERVATION_LEVEL: "Observation level",
    PSYCHIATRIC_REVIEW: "Psychiatric review",
    NURSING_INSTRUCTION: "Nursing instruction",
    OTHER: "Other action",
}


def clean(data, patient, episode, *, required, transfer):
    """The submitted plan, checked. `required`: a treat-and-re-review says what
    is done meanwhile. `transfer`: where to, why and how urgently."""
    data = data if isinstance(data, dict) else {}
    rows = data.get("actions") or []
    if (
        not isinstance(rows, list)
        or len(rows) > MAX_ACTIONS
        or not all(isinstance(r, dict) and r.get("kind") in KINDS for r in rows)
    ):
        raise ValidationError({"plan": "Choose the actions from the list."})
    kinds = [r["kind"] for r in rows]
    if any(kinds.count(kind) > 1 for kind in SINGLE):
        raise ValidationError({"plan": "An action is listed twice."})
    people = {p["id"]: p for p in staff(patient, episode)} if rows else {}
    problems, actions = [], []
    for row in rows:
        try:
            actions.append(_clean_action(row, people))
        except ValueError as exc:
            problems.append(f"{LABELS[row['kind']]}: {exc}.")
    note = _text(data.get("note"))
    if len(note) > MAX_NOTE:
        problems.append(f"Keep the note under {MAX_NOTE} characters.")
    if required and not actions and not note:
        problems.append("Say what is done before the re-review: add an action or a note.")
    details = None
    if transfer:
        given = data.get("transfer") if isinstance(data.get("transfer"), dict) else {}
        try:
            details = {
                "destination": _short(given, "destination", "where the client is going"),
                "reason": _short(given, "reason", "why the client is being transferred"),
                "urgency": given.get("urgency"),
            }
            if details["urgency"] not in URGENCY:
                raise ValueError("choose how urgent it is")
        except ValueError as exc:
            problems.append(f"Transfer: {exc}.")
    if problems:
        raise ValidationError({"plan": problems})
    return {"actions": actions, "note": note, "transfer": details}


def _task(record, action, user):
    from . import task_notify

    person = action["assignee"]
    task = CareTask.objects.create(
        organization_id=record.organization_id,
        patient=record.patient,
        episode=record.episode,
        action_code=TASK_CODES[action["kind"]],
        action_label=action["text"],
        action_detail="From the medical review",
        owner=person["name"][:150],
        assignee_id=person["id"],
        created_by=user,
        priority="routine",
        due_at=action["due_at"],
        focus_type=FOCUS,
        focus_id=str(record.pk),
    )
    task_notify.quiet_task_assigned(task, user, title="Task assigned", module="Medical review")
    return task


def _carry_out(record, action, user, reason):
    """Do one action. Returns (its line in the plan, references to what was raised)."""
    from . import interventions, labs, psychiatric_review_request

    kind = action["kind"]
    if kind == LAB_TESTS:
        orders = labs.place_orders(
            record.patient,
            user,
            action["codes"],
            action["priority"],
            f"Medical review — {reason}",
        )
        names = ", ".join(o.loinc_code.description for o in orders)
        return (
            f"Laboratory tests ({orders[0].get_priority_display().lower()}): {names}",
            {"lab_orders": [str(o.pk) for o in orders]},
        )
    if kind == OBSERVATION_LEVEL:
        change = interventions.set_observation_level(
            record.patient, user, action["level"], action["reason"]
        )
        level = interventions.OBS_LEVELS[change.level][0]
        return f"Observation level: {level} — {change.reason}", {"level_change": str(change.pk)}
    if kind == PSYCHIATRIC_REVIEW:
        task = psychiatric_review_request.request_from_review(record, user, action["urgent"])
        urgency = "urgent" if task.priority == "urgent" else "routine"
        return f"Psychiatric review requested ({urgency})", {"tasks": [str(task.pk)]}
    task = _task(record, action, user)
    due = facility_time.local_format(task.due_at, "%d %b %Y %H:%M")
    return f"{task.action_label} — {task.owner}, by {due}", {"tasks": [str(task.pk)]}


def carry_out(record, plan, user, reason):
    """Raise every action of a cleaned plan, inside the signature's transaction."""
    done = []
    for action in plan["actions"]:
        try:
            line, refs = _carry_out(record, action, user, reason)
        except ValidationError as exc:
            detail = exc.detail
            while isinstance(detail, (dict, list)):
                detail = next(iter(detail.values() if isinstance(detail, dict) else detail))
            raise ValidationError({"plan": f"{LABELS[action['kind']]}: {detail}"}) from exc
        done.append({"kind": action["kind"], "text": line, **refs})
    return done


def as_text(done, plan):
    """The plan in words, for the record, the printed report and the export."""
    lines = [entry["text"] for entry in done]
    if plan["transfer"]:
        t = plan["transfer"]
        lines.append(f"Transfer to {t['destination']} ({URGENCY[t['urgency']]}): {t['reason']}")
    if plan["note"]:
        lines.append(plan["note"])
    return "\n".join(lines)


def vitals_recorded(vital):
    """New vital signs do the repeat that was due by the time they were taken
    (modules communicate). Taken early, the nurse marks the task done."""
    CareTask.objects.filter(
        patient_id=vital.encounter.patient_id,
        action_code=VITALS_TASK,
        focus_type=FOCUS,
        status__in=CareTask.OPEN_STATUSES,
        due_at__lte=vital.recorded_at,
    ).update(
        status="COMPLETED",
        completed_at=timezone.now(),
        completed_by=vital.recorded_by_id,
        updated_at=timezone.now(),
    )


def progress(record):
    """How each action of a signed review's plan stands now."""
    review = record.medical_review or {}
    plan = review.get("plan") or {}
    entries = plan.get("actions") or []
    tasks = {
        str(t.pk): t
        for t in CareTask.objects.filter(
            pk__in=[pk for e in entries for pk in e.get("tasks", [])]
        ).select_related("completed_by")
    }
    orders = {
        str(o.pk): o
        for o in LabOrder.objects.filter(
            pk__in=[pk for e in entries for pk in e.get("lab_orders", [])]
        ).select_related("loinc_code")
    }
    latest_level = (
        ObservationLevelChange.objects.filter(patient_id=record.patient_id)
        .order_by("-created_at")
        .values_list("pk", flat=True)
        .first()
    )
    rows = []
    for entry in entries:
        for pk in entry.get("lab_orders", []):
            order = orders.get(pk)
            if order:
                rows.append(
                    {
                        "id": pk,
                        "text": order.loinc_code.description,
                        "status": order.get_status_display(),
                        "done": order.status == "RESULT_VALIDATED",
                        "due_at": None,
                        "task": None,
                    }
                )
        for pk in entry.get("tasks", []):
            task = tasks.get(pk)
            if task:
                is_open = task.status in CareTask.OPEN_STATUSES
                rows.append(
                    {
                        "id": pk,
                        "text": entry["text"],
                        "status": "To do" if is_open else task.get_status_display(),
                        "done": task.status == "COMPLETED",
                        "due_at": task.due_at.isoformat() if is_open and task.due_at else None,
                        # Marked done here; the others are done in their own workflow.
                        "task": (
                            pk
                            if is_open and (task.focus_type == FOCUS or entry["kind"] == "TRANSFER")
                            else None
                        ),
                    }
                )
        if entry.get("level_change"):
            current = str(latest_level) == entry["level_change"]
            rows.append(
                {
                    "id": entry["level_change"],
                    "text": entry["text"],
                    "status": "In effect" if current else "Changed since",
                    "done": True,
                    "due_at": None,
                    "task": None,
                }
            )
    return {"actions": rows, "note": plan.get("note", "")}
