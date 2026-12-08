"""Assigned follow-up Tasks raised by a signed intake risk assessment."""

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.accounts.access import users_with_permission

from . import care_plan_delivery, intake_schema, task_assignees, task_notify, triage_care_plan
from .models import CareTask, LocalConcept, TriageEncounter

RISK_ACTIONS_VALUESET = "intake-risk-actions"
FORMULATION_ACTION = intake_schema._code("Structured risk formulation completed")

# These are existing intake-risk-actions concepts mapped to existing
# triage-action concepts; emergency escalation remains immediate narrative.
FOLLOWUPS = {
    intake_schema._code("Safety plan triggered"): {
        "task_code": "safety_plan",
        "detail": "Follow up on the safety plan identified in the intake.",
        "priority": "",
    },
    intake_schema._code("Enhanced observation considered/ordered"): {
        "task_code": "enhanced_observation",
        "detail": "Review whether enhanced observation is indicated; this task does not place an observation order.",
        "priority": "",
    },
    intake_schema._code("Urgent psychiatric review"): {
        "task_code": "urgent_psychiatric_review",
        "detail": "Arrange the urgent psychiatric review documented in the intake.",
        "priority": "urgent",
    },
    intake_schema._code("Safeguarding pathway"): {
        "task_code": "safeguarding_intervention",
        "detail": "Complete the safeguarding follow-up documented in the intake.",
        "priority": "",
    },
}


def _branch_id(assessment):
    return assessment.episode.branch_id if assessment.episode_id else None


def _eligible_people(assessment, task_code):
    people = task_assignees.people_at_branch(assessment.organization_id, _branch_id(assessment))
    action_key = triage_care_plan.TRIAGE_TO_PLAN.get(task_code)
    scope = care_plan_delivery.SCOPE.get(action_key)
    if scope is None:
        return people
    allowed = {
        str(user_id)
        for user_id in users_with_permission([scope[0]], assessment.organization_id).values_list(
            "pk", flat=True
        )
    }
    return [person for person in people if person["id"] in allowed]


def assignment_options(assessment, action_codes=None):
    """Return each task-producing action with only eligible named assignees."""
    codes = list(FOLLOWUPS) if action_codes is None else set(action_codes) & set(FOLLOWUPS)
    labels = {
        concept.code: concept.display
        for concept in LocalConcept.objects.filter(
            valueset_id=RISK_ACTIONS_VALUESET, code__in=codes, active=True
        )
    }
    return [
        {
            "code": code,
            "label": labels[code],
            "people": _eligible_people(assessment, spec["task_code"]),
        }
        for code, spec in FOLLOWUPS.items()
        if code in codes and code in labels
    ]


def validate_assignments(assessment, data):
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValidationError({"task_assignees": "Assign each follow-up to a named clinician."})
    raw_actions = (assessment.sections.get("risk") or {}).get("actions") or []
    if not isinstance(raw_actions, list) or any(not isinstance(code, str) for code in raw_actions):
        raise ValidationError({"risk": {"actions": "Choose risk actions from the served list."}})
    valid_codes = set(
        LocalConcept.objects.filter(valueset_id=RISK_ACTIONS_VALUESET, active=True).values_list(
            "code", flat=True
        )
    )
    if set(raw_actions) - valid_codes:
        raise ValidationError({"risk": {"actions": "Choose risk actions from the served list."}})

    selected = [code for code in dict.fromkeys(raw_actions) if code in FOLLOWUPS]
    chosen = data.get("task_assignees", {})
    if not isinstance(chosen, dict) or set(chosen) != set(selected):
        raise ValidationError(
            {"task_assignees": "Assign every selected follow-up action to a named clinician."}
        )

    options = {row["code"]: row for row in assignment_options(assessment)}
    resolved = []
    for code in selected:
        option = options.get(code)
        if option is None:
            raise ValidationError(
                {"task_assignees": "The selected follow-up action is no longer available."}
            )
        person_id = str(chosen.get(code) or "").strip()
        person = next((p for p in option["people"] if p["id"] == person_id), None)
        if person is None:
            scope = care_plan_delivery.SCOPE.get(
                triage_care_plan.TRIAGE_TO_PLAN.get(FOLLOWUPS[code]["task_code"])
            )
            reason = (
                f"Choose a branch-eligible {scope[1]} for “{option['label']}”."
                if scope
                else f"Choose a branch-eligible clinician for “{option['label']}”."
            )
            raise ValidationError({"task_assignees": reason})
        resolved.append((code, option["label"], FOLLOWUPS[code], person))
    return resolved


@transaction.atomic
def register_signed_intake_tasks(assessment, user, resolved):
    """Create, link and notify the follow-up Tasks in the intake-sign transaction."""
    if not resolved:
        return []
    tasks = []
    for _risk_code, _risk_label, spec, person in resolved:
        task_code = spec["task_code"]
        task_concept = LocalConcept.objects.filter(
            valueset_id="triage-action", code=task_code, active=True
        ).first()
        if task_concept is None:
            raise ValidationError(
                {"task_assignees": "The selected Task action is not currently served."}
            )
        tasks.append(
            CareTask.objects.create(
                organization_id=assessment.organization_id,
                patient=assessment.patient,
                episode=assessment.episode,
                encounter=assessment.encounter,
                intake_assessment=assessment,
                action_code=task_code,
                action_label=task_concept.display,
                action_detail=spec["detail"],
                owner=person["name"][:150],
                assignee_id=person["id"],
                status="INITIATED",
                created_by=user,
                priority=spec["priority"],
            )
        )

    triage_context = (
        TriageEncounter.objects.filter(patient=assessment.patient, episode=assessment.episode)
        .exclude(triage_version=0)
        .order_by("-last_triaged_at")
        .first()
    )
    triage_care_plan.link_tasks_to_episode(
        assessment.episode,
        assessment.patient,
        [(task, []) for task in tasks],
        user,
        source="intake",
        triage_context=triage_context,
    )
    for task in tasks:
        task.refresh_from_db()
        task_notify.intake_task_assigned(task, user)
    return tasks


def task_rows(assessment):
    return [
        {
            "id": str(task.pk),
            "action_code": task.action_code,
            "action_label": task.action_label,
            "action_detail": task.action_detail,
            "owner": task.owner,
            "status": task.status,
            "assignee": str(task.assignee_id) if task.assignee_id else None,
        }
        for task in assessment.risk_action_tasks.select_related("assignee").order_by("created_at")
    ]


def fhir_task_resource(task):
    """Read-time R4 Task using the published Kenya Core Task profile."""
    from django.conf import settings
    from fhir.resources.R4B.codeableconcept import CodeableConcept
    from fhir.resources.R4B.coding import Coding
    from fhir.resources.R4B.identifier import Identifier
    from fhir.resources.R4B.meta import Meta
    from fhir.resources.R4B.reference import Reference
    from fhir.resources.R4B.task import Task

    from apps.dha_interop.fhir_validation import kenya_core

    from .services import user_display

    encounter_id = task.encounter_id
    if encounter_id is None and task.triage_encounter_id:
        encounter_id = task.triage_encounter.encounter_id
    activity = task.care_plan_activity
    return Task(
        id=str(task.pk),
        meta=Meta(
            profile=[kenya_core.profile_url("kenya-core-task")],
            security=[
                Coding(
                    system="http://terminology.hl7.org/CodeSystem/v3-Confidentiality",
                    code=settings.FHIR_PSYCH_CONFIDENTIALITY_CODE,
                )
            ],
        ),
        identifier=[
            Identifier(
                type=CodeableConcept(text="Task identifier"),
                system="urn:ietf:rfc:3986",
                value=f"urn:uuid:{task.pk}",
            )
        ],
        status={
            "INITIATED": "requested",
            "PENDING": "in-progress",
            "COMPLETED": "completed",
            "CANCELLED": "cancelled",
        }[task.status],
        intent="order",
        code=CodeableConcept(
            coding=[
                Coding(
                    system="http://hl7.org/fhir/CodeSystem/task-code",
                    code="fulfill",
                    display="Fulfill the focal request",
                ),
                # What the task is: the served local action code (as the triage
                # bundle codes its Tasks), not a reason — Task.reasonCode is why.
                Coding(
                    system="urn:citramac:codesystem:triage-action",
                    code=task.action_code,
                    display=task.action_label,
                ),
            ],
            text=task.action_label,
        ),
        description=task.action_detail or None,
        for_fhir=Reference(reference=f"Patient/{task.patient_id}"),
        encounter=Reference(reference=f"Encounter/{encounter_id}") if encounter_id else None,
        requester=(
            Reference(display=user_display(task.created_by)) if task.created_by_id else None
        ),
        owner=Reference(display=task.owner) if task.owner else None,
        authoredOn=task.created_at.isoformat(),
        lastModified=task.updated_at.isoformat(),
        priority=task.priority or None,
        basedOn=[Reference(display=activity.title)] if activity else None,
    )


def fhir_task_bundle(task):
    """Task plus its signing Provenance, with the Task target resolved in-bundle."""
    import json
    import uuid

    from fhir.resources.R4B.bundle import Bundle, BundleEntry
    from fhir.resources.R4B.codeableconcept import CodeableConcept
    from fhir.resources.R4B.meta import Meta
    from fhir.resources.R4B.provenance import Provenance, ProvenanceAgent
    from fhir.resources.R4B.reference import Reference

    from apps.dha_interop.fhir_validation.kenya_core import check as kenya_core_check
    from apps.dha_interop.fhir_validation.kenya_core import profile_url
    from apps.dha_interop.fhir_validation.validator import assert_conformant

    from .services import user_display

    if task.created_by_id is None:
        raise ValueError("An intake follow-up Task must retain its signing clinician.")
    task_resource = fhir_task_resource(task)
    task_ref = f"urn:uuid:{task.pk}"
    provenance_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"urn:citramac:intake-risk-task:{task.pk}"))
    # Only the Task claims the Kenya Core Task profile; the Provenance and the
    # Bundle carry the same confidentiality label and no profile.
    label_only = Meta(security=task_resource.meta.security)
    provenance = Provenance(
        id=provenance_id,
        meta=label_only,
        target=[Reference(reference=task_ref)],
        recorded=task.created_at.isoformat(),
        activity=CodeableConcept(text="Intake follow-up Task created at signature"),
        agent=[ProvenanceAgent(who=Reference(display=user_display(task.created_by)))],
    )
    bundle = Bundle(
        id=f"intake-task-{task.pk}",
        meta=label_only,
        type="collection",
        entry=[
            BundleEntry(fullUrl=task_ref, resource=task_resource),
            BundleEntry(fullUrl=f"urn:uuid:{provenance_id}", resource=provenance),
        ],
    )
    payload = json.loads(bundle.model_dump_json(exclude_none=True, by_alias=True))
    assert_conformant(payload)
    profile = profile_url("kenya-core-task")
    profile_errors = kenya_core_check(
        task_resource.model_dump(exclude_none=True, by_alias=True), profile
    )
    if profile_errors:
        raise ValueError("Kenya Core Task profile conformance failed: " + "; ".join(profile_errors))
    return payload
