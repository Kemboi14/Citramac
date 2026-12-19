"""
FHIR R4 4.0.1 resources built from our models.

Constructed with `fhir.resources.R4B` classes — the documented construction-only
exception (guide.md, 2026-09-18). R4B is not R4: conformance is checked against
HL7's R4 4.0.1 schema (fhir_validation), never against the library.
"""

import json
import logging

from django.conf import settings
from fhir.resources.R4B.annotation import Annotation
from fhir.resources.R4B.bundle import Bundle, BundleEntry
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.composition import Composition, CompositionSection
from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.dosage import Dosage, DosageDoseAndRate
from fhir.resources.R4B.encounter import Encounter
from fhir.resources.R4B.identifier import Identifier
from fhir.resources.R4B.medicationrequest import MedicationRequest
from fhir.resources.R4B.meta import Meta
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.provenance import Provenance, ProvenanceAgent
from fhir.resources.R4B.reference import Reference
from fhir.resources.R4B.riskassessment import RiskAssessment
from fhir.resources.R4B.task import Task, TaskOutput

from .fhir_patient import build_patient_resource as _build_patient

logger = logging.getLogger(__name__)

_GENDER_MAP = {"MALE": "male", "FEMALE": "female", "OTHER": "other"}
KENYA_CORE_TASK_PROFILE = "https://fhir.dha.go.ke/core/StructureDefinition/kenya-core-task"


def _urn(resource_type, internal_id):
    """Bundle-local reference urn — resolved to real HIE identifiers on ingest."""
    return f"urn:citramac:{resource_type.lower()}:{internal_id}"


def build_patient_resource(patient):
    """Patient with sliced identifiers — see fhir_patient. Identifiers with no
    configured `system` are withheld and logged, never sent under an invented URI."""
    resource, omitted = _build_patient(patient)
    for reason in omitted:
        logger.warning("Patient %s: identifier withheld from FHIR — %s", patient.id, reason)
    return resource


CONDITION_CLINICAL_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-clinical"
CONDITION_VER_STATUS_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
_CLINICAL_STATUS = {"ACTIVE": "active", "HISTORICAL": "inactive", "RESOLVED": "resolved"}


def build_condition_resource(diagnosis, patient_ref):
    """Both statuses are modifier elements in R4: without verificationStatus a
    ruled-out diagnosis reads as an asserted one. A row whose certainty was
    never stated carries none rather than a guessed one, and a refuted
    diagnosis carries no clinical status (it is not active, it never was)."""
    verification = diagnosis.FHIR_VERIFICATION.get(diagnosis.verification_status)
    # R4 con-3/con-5: no clinicalStatus on a refuted or entered-in-error Condition.
    clinical = (
        None
        if verification in ("refuted", "entered-in-error")
        else _CLINICAL_STATUS.get(diagnosis.status)
    )
    return Condition(
        id=str(diagnosis.id),
        subject=Reference(reference=patient_ref),
        clinicalStatus=(
            CodeableConcept(coding=[Coding(system=CONDITION_CLINICAL_SYSTEM, code=clinical)])
            if clinical
            else None
        ),
        verificationStatus=(
            CodeableConcept(coding=[Coding(system=CONDITION_VER_STATUS_SYSTEM, code=verification)])
            if verification
            else None
        ),
        # A code flagged for re-coding means something other than what the
        # clinician recorded, so only the recorded text is carried, uncoded.
        code=(
            CodeableConcept(text=diagnosis.icd11_display)
            if diagnosis.needs_recoding
            else CodeableConcept(
                coding=[
                    Coding(
                        system="http://id.who.int/icd/release/11/mms",
                        code=diagnosis.icd11_code_id,
                        display=diagnosis.icd11_display,
                    )
                ]
            )
        ),
    )


LOCAL_DRUG_SYSTEM = "urn:citramac:national-drug-index"


def drug_coding(drug):
    """The Coding for a drug-index entry: a Kenya Core product or ingredient under
    the CodeSystem it was loaded from (with its version), a local entry under our
    own `urn:citramac:` system — never a national system for a local code."""
    if drug.is_national:
        return Coding(
            system=drug.code_system,
            version=drug.code_system_version or None,
            code=drug.code,
            display=drug.generic_name,
        )
    return Coding(system=LOCAL_DRUG_SYSTEM, code=drug.code, display=str(drug))


def _dosage_route(text):
    from .terminology.kenya_core_maps import dosage_route

    route = dosage_route(text)
    return CodeableConcept(**route) if route else None


MEDICATIONREQUEST_STATUS_REASON_SYSTEM = (
    "http://terminology.hl7.org/CodeSystem/medicationrequest-status-reason"
)


def medication_request_status(item):
    """R4 MedicationRequest.status. A stopped order nothing was given or
    dispensed against is `cancelled` ("withdrawn before any administrations
    have occurred", hl7.fhir.r4.core 4.0.1). An active telephone or PRN order
    not yet confirmed is `draft` ("not yet actionable"): it can't be given or
    dispensed until it is (care_pathway.interventions.require_confirmed).
    Otherwise our status is R4's."""
    if (
        item.status == "active"
        and getattr(item, "order_type", "PRESCRIPTION") != "PRESCRIPTION"
        and not getattr(item, "cosigned_at", None)
    ):
        return "draft"
    if item.status != "stopped":
        return item.status
    from apps.ipd_ward.models import MedicationAdministration

    given = MedicationAdministration.objects.filter(
        prescription_item=item, status="ADMINISTERED"
    ).exists()
    dispensed = item.dispense_records.filter(reversed_at__isnull=True).exists()
    return "stopped" if given or dispensed else "cancelled"


def _medication_status_reason(item):
    if item.status_reason_code:
        return CodeableConcept(
            coding=[
                Coding(
                    system=MEDICATIONREQUEST_STATUS_REASON_SYSTEM,
                    code=item.status_reason_code,
                    display=item.status_reason_text or None,
                )
            ],
            text=item.status_reason_text or None,
        )
    if item.status_reason_text:
        return CodeableConcept(text=item.status_reason_text)
    return None


UCUM = "http://unitsofmeasure.org"


def _dose_and_rate(item):
    """Structured dose: an amount and a UCUM code from the served
    `medication-dose-unit` set (hl7.fhir.r4.core 4.0.1 ucum-common)."""
    value, code = getattr(item, "dose_value", None), getattr(item, "dose_unit", "")
    if value is None or not code:
        return None
    from fhir.resources.R4B.quantity import Quantity

    from apps.care_pathway.models import LocalConcept

    unit = LocalConcept.objects.filter(valueset_id="medication-dose-unit", code=code).first()
    return [
        DosageDoseAndRate(
            doseQuantity=Quantity(
                value=value,
                unit=unit.display if unit else code,
                system="http://unitsofmeasure.org",
                code=code,
            )
        )
    ]


def _dosage_timing(item):
    """R4 Dosage.timing for a course length and / or a depot interval: a depot
    repeats once per `period` days from its first due date (boundsPeriod), and a
    course runs `duration_days` (boundsDuration, or boundsPeriod.end when the
    depot's start is also known). None when the order has neither."""
    from fhir.resources.R4B.duration import Duration
    from fhir.resources.R4B.period import Period
    from fhir.resources.R4B.timing import Timing, TimingRepeat

    from apps.care_pathway.interventions import interval_days

    days = getattr(item, "duration_days", None)
    first_due = getattr(item, "first_due_on", None)
    interval = interval_days(item) if hasattr(item, "first_due_on") else None
    if not days and not interval:
        return None
    repeat = {}
    if interval:
        repeat.update(frequency=1, period=interval, periodUnit="d")
    if first_due:
        ends = getattr(item, "ends_at", None)
        repeat["boundsPeriod"] = Period(
            start=first_due.isoformat(), end=ends.isoformat() if ends else None
        )
    elif days:
        repeat["boundsDuration"] = Duration(value=days, unit="d", system=UCUM, code="d")
    return Timing(repeat=TimingRepeat(**repeat))


def build_medication_request_resource(item, patient_ref, prior_ref=None):
    # Kenya Core has no MedicationRequest profile: base R4, coded from its code
    # systems. A medicine with no national product is prescribed by ingredient;
    # its strength and form are in the dosage text the prescriber wrote.
    # `prior_ref`: the reference to the order this one replaced, when the caller
    # carries it in the same bundle (R4 priorPrescription).
    from fhir.resources.R4B.medicationrequest import MedicationRequestDispenseRequest
    from fhir.resources.R4B.quantity import Quantity

    # A PrescriptionItem carries its order (status, reason, when, quantity). A
    # discharge medication line (care_pathway.fhir._discharge_med_request) has
    # none: its caller sets the status and authoredOn from the discharge.
    rx = getattr(item, "prescription", None)
    quantity = getattr(item, "dispense_quantity", None)
    return MedicationRequest(
        id=str(item.id),
        status=medication_request_status(item) if rx is not None else "active",
        statusReason=_medication_status_reason(item) if rx is not None else None,
        intent="order",
        subject=Reference(reference=patient_ref),
        authoredOn=rx.prescribed_at.isoformat() if rx is not None and rx.prescribed_at else None,
        medicationCodeableConcept=CodeableConcept(
            coding=[drug_coding(item.drug)], text=str(item.drug)
        ),
        dosageInstruction=[
            Dosage(
                text=" ".join(filter(None, [item.dose, item.route, item.frequency, item.duration]))
                or None,
                # Kenya Core route-of-administration-cs beside the local code, when the
                # stored route text is a known route (terminology/kenya_core_maps.py).
                route=_dosage_route(item.route),
                timing=_dosage_timing(item),
                doseAndRate=_dose_and_rate(item),
            )
        ],
        dispenseRequest=(
            MedicationRequestDispenseRequest(quantity=Quantity(value=quantity))
            if quantity
            else None
        ),
        priorPrescription=Reference(reference=prior_ref) if prior_ref else None,
    )


MEDICATION_STATUS_WORDS = {
    "active": "resumed",
    "on-hold": "held",
    "stopped": "stopped",
    "entered-in-error": "marked entered in error",
    "completed": "course completed",
}


def build_medication_status_provenance(change, target_ref):
    """One Provenance per change of a medication order's status: who changed it,
    when, and what (activity as text — VERIFY a coded Provenance.activity, as for
    merges). The agent is named, not linked: the bundle carries no Practitioner."""
    from fhir.resources.R4B.provenance import Provenance, ProvenanceAgent

    who = change.changed_by
    if who is None and change.to_status == "completed":
        # The system ended the course on the prescriber's authority: the length they set.
        who = change.item.prescription.prescribed_by
    return Provenance(
        id=str(change.id),
        target=[Reference(reference=target_ref)],
        recorded=change.changed_at.isoformat(),
        activity=CodeableConcept(
            text=f"Medication order {MEDICATION_STATUS_WORDS.get(change.to_status, change.to_status)}"
        ),
        reason=(
            [CodeableConcept(text=change.reason_text or change.note)]
            if (change.reason_text or change.note)
            else None
        ),
        agent=[
            ProvenanceAgent(
                who=Reference(display=(who.get_full_name() or who.email) if who else "Unknown")
            )
        ],
    )


def build_observation_resource(substance_use_entry, patient_ref):
    """
    Substance-use finding from a Client History intake's `SubstanceUseEntry`.
    `code` is text only: no LOINC code for it has been verified (guide.md §6 —
    VERIFY: the LOINC code for substance use, from loinc.org), and a plausible
    wrong code is worse than none.
    """
    effective_date = substance_use_entry.last_use or substance_use_entry.first_use
    note_text = " · ".join(filter(None, [substance_use_entry.frequency, substance_use_entry.route]))
    return Observation(
        id=str(substance_use_entry.id),
        status="final",
        category=[
            CodeableConcept(
                coding=[
                    Coding(
                        # hl7.terminology.r4 7.4.0 (a Kenya Core dependency).
                        system="http://terminology.hl7.org/CodeSystem/observation-category",
                        code="social-history",
                        display="Social History",
                    )
                ]
            )
        ],
        code=CodeableConcept(text="Substance use"),
        subject=Reference(reference=patient_ref),
        effectiveDateTime=effective_date.isoformat() if effective_date else None,
        valueCodeableConcept=CodeableConcept(text=substance_use_entry.substance),
        note=[Annotation(text=note_text)] if note_text else None,
    )


_ENCOUNTER_STATUS_MAP = {
    "ADMITTED": "in-progress",
    "TRANSFERRED": "in-progress",
    "DISCHARGED": "finished",
}


def build_encounter_resource(admission, patient_ref, episode_ref=None):
    """The inpatient stay: R4 Encounter class IMP, inside its EpisodeOfCare
    (guide.md §4). Its id is the clinical Encounter the admission opened, the
    same id the SHR uses, so one stay is one Encounter everywhere."""
    from fhir.resources.R4B.period import Period

    period_kwargs = {"start": admission.admitted_at.isoformat()}
    if admission.discharged_at:
        period_kwargs["end"] = admission.discharged_at.isoformat()

    return Encounter(
        id=str(admission.encounter_id or admission.id),
        status=_ENCOUNTER_STATUS_MAP.get(admission.status, "unknown"),
        class_fhir=Coding(
            system="http://terminology.hl7.org/CodeSystem/v3-ActCode",
            code="IMP",
            display="inpatient encounter",
        ),
        subject=Reference(reference=patient_ref),
        episodeOfCare=[Reference(reference=episode_ref)] if episode_ref else None,
        period=Period(**period_kwargs),
        reasonCode=(
            [CodeableConcept(text=admission.reason_for_admission)]
            if admission.reason_for_admission
            else None
        ),
    )


_RISK_LABELS = {
    "risk_self_harm": "Self-harm / suicide risk",
    "risk_to_others": "Risk to others",
    "risk_absconding": "Absconding / wandering risk",
    "risk_medical": "Medical / physical risk",
}


def _has_admission_risk(admission):
    # ROUTINE is the default level every admission starts with — not a recorded risk.
    return bool(
        any(getattr(admission, field) for field in _RISK_LABELS)
        or admission.observation_level not in ("", "ROUTINE")
        or admission.risk_summary
    )


def build_risk_assessment_resource(admission, patient_ref, encounter_ref=None):
    """The risk recorded at admission. Built from what was recorded, whatever the
    admission's legal basis — which resource is present must not reveal it."""
    active_risks = [label for field, label in _RISK_LABELS.items() if getattr(admission, field)]
    note_lines = []
    if active_risks:
        note_lines.append("Identified risks: " + ", ".join(active_risks))
    if admission.observation_level:
        note_lines.append(f"Observation level: {admission.get_observation_level_display()}")
    if admission.risk_summary:
        note_lines.append(admission.risk_summary)

    return RiskAssessment(
        id=str(admission.id),
        status="final",
        subject=Reference(reference=patient_ref),
        encounter=Reference(reference=encounter_ref) if encounter_ref else None,
        occurrenceDateTime=admission.admitted_at.isoformat(),
        note=[Annotation(text="\n".join(note_lines))] if note_lines else None,
    )


def _build_psychiatric_review_task(task, patient_ref, encounter_ref):
    from apps.care_pathway.psychiatric_review import OUTCOMES

    task_ref = _urn("Task", task.id)
    requester = task.created_by
    reviewer = task.completed_by
    assignee = task.assignee
    status = {
        "INITIATED": "requested",
        "PENDING": "in-progress",
        "COMPLETED": "completed",
        "CANCELLED": "cancelled",
    }[task.status]
    fhir_task = Task(
        id=str(task.id),
        meta=Meta(
            profile=[KENYA_CORE_TASK_PROFILE],
            security=[
                Coding(
                    system="http://terminology.hl7.org/CodeSystem/v3-Confidentiality",
                    code=settings.FHIR_PSYCH_CONFIDENTIALITY_CODE,
                )
            ],
        ),
        status=status,
        intent="order",
        code=CodeableConcept(
            coding=[
                Coding(
                    system="http://hl7.org/fhir/CodeSystem/task-code",
                    code="fulfill",
                    display="Fulfill the focal request",
                )
            ],
            text=task.action_label,
        ),
        description=task.sbar,
        for_fhir=Reference(reference=patient_ref),
        encounter=Reference(reference=encounter_ref),
        requester=(
            Reference(
                reference=f"Practitioner/{requester.id}",
                display=requester.get_full_name() or str(requester),
            )
            if requester
            else None
        ),
        owner=(
            Reference(
                reference=f"Practitioner/{assignee.id}",
                display=assignee.get_full_name() or str(assignee),
            )
            if assignee
            else None
        ),
        authoredOn=task.created_at.isoformat(),
        priority=task.priority or None,
        lastModified=(task.completed_at or task.updated_at).isoformat(),
        output=(
            [
                TaskOutput(
                    type=CodeableConcept(
                        coding=[
                            Coding(
                                system="urn:citramac:codesystem:task-output",
                                code="psychiatric-review-outcome",
                            )
                        ]
                    ),
                    valueCodeableConcept=CodeableConcept(
                        coding=[
                            Coding(
                                system="urn:citramac:codesystem:psychiatric-review-outcome",
                                code=task.outcome,
                                display=OUTCOMES.get(task.outcome),
                            )
                        ]
                    ),
                )
            ]
            if task.outcome
            else None
        ),
        note=[Annotation(text=task.outcome_note)] if task.outcome_note else None,
    )
    entries = [BundleEntry(fullUrl=task_ref, resource=fhir_task)]
    if requester:
        entries.append(
            BundleEntry(
                fullUrl=_urn("Provenance", f"request-{task.id}"),
                resource=Provenance(
                    id=f"request-{task.id}",
                    target=[Reference(reference=task_ref)],
                    recorded=task.created_at.isoformat(),
                    agent=[
                        ProvenanceAgent(
                            who=Reference(
                                reference=f"Practitioner/{requester.id}",
                                display=requester.get_full_name() or str(requester),
                            )
                        )
                    ],
                ),
            )
        )
    if task.outcome and task.completed_at and reviewer:
        entries.append(
            BundleEntry(
                fullUrl=_urn("Provenance", f"outcome-{task.id}"),
                resource=Provenance(
                    id=f"outcome-{task.id}",
                    target=[Reference(reference=task_ref)],
                    recorded=task.completed_at.isoformat(),
                    agent=[
                        ProvenanceAgent(
                            who=Reference(
                                reference=f"Practitioner/{reviewer.id}",
                                display=reviewer.get_full_name() or str(reviewer),
                            )
                        )
                    ],
                ),
            )
        )
    return entries


def build_admission_bundle(admission, include_psychiatric_review=False):
    """Encounter (class IMP, in its episode) + the admission RiskAssessment when
    any risk was recorded. Served by AdmissionViewSet.fhir for review; never
    transmitted. Legal status has no R4 home and is not in it (legal_models.py);
    treatment consent is the admission's VisitConsent, not a field here."""
    patient = admission.patient
    patient_ref = _urn("Patient", patient.id)
    encounter_ref = _urn("Encounter", admission.encounter_id or admission.id)
    episode_ref = _urn("EpisodeOfCare", admission.episode_id) if admission.episode_id else None

    entries = [
        BundleEntry(fullUrl=patient_ref, resource=build_patient_resource(patient)),
        BundleEntry(
            fullUrl=encounter_ref,
            resource=build_encounter_resource(admission, patient_ref, episode_ref),
        ),
    ]
    if _has_admission_risk(admission):
        entries.append(
            BundleEntry(
                fullUrl=_urn("RiskAssessment", admission.id),
                resource=build_risk_assessment_resource(admission, patient_ref, encounter_ref),
            )
        )
    if include_psychiatric_review and admission.encounter_id:
        from apps.care_pathway.models import CareTask
        from apps.care_pathway.psychiatric_review_request import FOCUS

        for task in CareTask.objects.filter(
            focus_type=FOCUS, encounter_id=admission.encounter_id
        ).select_related("created_by", "completed_by"):
            entries.extend(_build_psychiatric_review_task(task, patient_ref, encounter_ref))

    bundle = Bundle(type="collection", entry=entries)
    return json.loads(bundle.model_dump_json(exclude_none=True))


def build_client_history_bundle(assessment):
    """
    Composition + Patient + Condition (presenting problem) +
    Observation(s) (substance-use screening), for a Client History intake
    (`BiopsychosocialAssessment`) — docs/07-CLINICAL-MODULES-SPEC.md
    §7.14.1. No FHIR representation of a Client History submission existed
    before this. Deliberately does not construct `CarePlan` or
    `FamilyMemberHistory` — neither is named anywhere in
    docs/08-DHA-SHA-INTEGRATION.md's target resource list, unlike
    `Observation`, which this closes a real gap for. Mirrors
    `build_admission_bundle`'s pattern: surfaced for review, not
    auto-transmitted (no submission pipeline exists for this bundle type
    yet).
    """
    patient = assessment.patient
    patient_ref = _urn("Patient", patient.id)

    entries = [BundleEntry(fullUrl=patient_ref, resource=build_patient_resource(patient))]
    section_references = []

    if assessment.presenting_problem:
        condition_ref = _urn("Condition", assessment.id)
        entries.append(
            BundleEntry(
                fullUrl=condition_ref,
                resource=Condition(
                    id=str(assessment.id),
                    subject=Reference(reference=patient_ref),
                    code=CodeableConcept(text=assessment.presenting_problem),
                    onsetDateTime=(
                        assessment.hpi_onset_date.isoformat() if assessment.hpi_onset_date else None
                    ),
                ),
            )
        )
        section_references.append(Reference(reference=condition_ref))

    for entry in assessment.substance_use_entries.all():
        obs_ref = _urn("Observation", entry.id)
        entries.append(
            BundleEntry(fullUrl=obs_ref, resource=build_observation_resource(entry, patient_ref))
        )
        section_references.append(Reference(reference=obs_ref))

    author_name = "CITRAMAC System"
    if assessment.author_id:
        full_name = f"{assessment.author.first_name} {assessment.author.last_name}".strip()
        if full_name:
            author_name = full_name

    composition = Composition(
        id=str(assessment.id),
        status="final" if assessment.status == "SUBMITTED" else "preliminary",
        type=CodeableConcept(text="Client Intake History Form"),
        subject=Reference(reference=patient_ref),
        date=assessment.created_at.isoformat(),
        author=[Reference(display=author_name)],
        title="Client Intake History Form",
        section=(
            [
                CompositionSection(
                    title="Presenting Problem & Substance Use", entry=section_references
                )
            ]
            if section_references
            else None
        ),
    )
    composition_ref = _urn("Composition", assessment.id)
    entries.insert(0, BundleEntry(fullUrl=composition_ref, resource=composition))

    # bdl-9 / bdl-10: a document carries its own identity and assembly time.
    # urn:ietf:rfc:3986 is the base-spec system for a value that is itself a URI.
    bundle = Bundle(
        type="document",
        identifier=Identifier(system="urn:ietf:rfc:3986", value=f"urn:uuid:{assessment.id}"),
        timestamp=assessment.updated_at.isoformat(),
        entry=entries,
    )
    return json.loads(bundle.model_dump_json(exclude_none=True))
