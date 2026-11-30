"""
Inpatient admission is decided at the care plan (owner decision 2026-11-27,
rule 8 of the care-plan / interventions / assignment review).

A planned admission needs the episode's care plan to be signed with an accepted
"Inpatient admission / residential care" action. Care is never delayed for
paperwork (rule 7):

- an **emergency** admission (priority EMERGENCY, or clinical priority RED) and
  an **involuntary** one (admission type, or the episode's active legal status)
  go ahead without it;
- otherwise an **admitting officer** (`clinical.admitting_officer`) may admit
  with a written reason.

In every case that goes ahead without a signed decision, the admission action is
added to the draft plan, so the clinician signs it into the next version, and
an audit event records why the plan was bypassed.

FHIR R4: the admission Encounter (class IMP) is `basedOn` the CarePlan activity
that decided it. Nothing new is emitted.
"""

from rest_framework.exceptions import ValidationError

from apps.accounts.access import has_permission
from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from .models import CarePlan

ACTION = "admission"
OFFICER = "clinical.admitting_officer"


def _decided(plan):
    if plan is None or not plan.version:
        return False
    return (
        plan.activities.filter(action_key=ACTION, due_at__isnull=False)
        .exclude(decision="DECLINED")
        .exists()
    )


def _involuntary(episode, admission_type):
    if admission_type == "INVOLUNTARY":
        return True
    from .legal_models import LegalStatus

    return LegalStatus.objects.filter(
        episode=episode, status="ACTIVE", category="INVOLUNTARY"
    ).exists()


def check(
    user, patient, episode, admission_type, priority, override_reason="", clinical_priority=""
):
    """Raise unless the admission may go ahead. Returns the reason the signed
    plan was not needed ("" when it was there)."""
    plan = CarePlan.objects.filter(episode=episode).first()
    if _decided(plan):
        return ""
    if priority == "EMERGENCY" or clinical_priority == "RED":
        why = "emergency"
    elif _involuntary(episode, admission_type):
        why = "involuntary"
    else:
        reason = str(override_reason or "").strip()
        if not has_permission(user, OFFICER):
            raise ValidationError(
                {
                    "care_plan": "Admission is decided on the care plan. Sign the client's care "
                    "plan with “Inpatient admission / residential care” accepted, or ask an "
                    "admitting officer to admit with a reason."
                }
            )
        if len(reason) < 10:
            raise ValidationError(
                {
                    "plan_override_reason": "The care plan has no signed admission decision. "
                    "Give the reason for admitting now (at least 10 characters)."
                }
            )
        why = "admitting officer"
    write_event(
        patient.organization_id,
        AuditLogEntry.ACTION_UPDATE,
        "client_registry.patient",
        patient.id,
        {
            "event": "ADMISSION_WITHOUT_SIGNED_PLAN",
            "basis": why,
            "reason": str(override_reason or "").strip()[:500],
        },
    )
    return why


def add_to_plan(user, patient, episode):
    """Put the admission action on the draft plan for the next signature."""
    from . import care_plan

    plan, _ = CarePlan.objects.get_or_create(
        episode=episode, defaults={"organization_id": patient.organization_id, "patient": patient}
    )
    existing = plan.activities.filter(action_key=ACTION).exclude(decision="DECLINED").first()
    if existing is None:
        care_plan.decide_action(plan, user, ACTION, "ADDED", priority="ORANGE")
