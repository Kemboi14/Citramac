"""
FHIR R4 bundle for one triage encounter — docs/15-CLINICAL-WORKSPACE-V3.md §3
(M1–M3). Built with the fhir.resources R4B models, as everywhere else
(guide.md 2026-09-18 amendment), and validated against the vendored R4 4.0.1
schema in tests.

Local code systems use `urn:citramac:codesystem:<value set id>`.
VERIFY: our canonical base URL for local CodeSystems once the national IG
publishes one. VERIFY: Encounter.class code for an outpatient triage
encounter (v3 ActCode) — carried as display text only until confirmed.
No LOINC codes are emitted for vital signs or instruments until verified.
VERIFY: the LOINC document type for a received referral note — carried as
DocumentReference.type text only until confirmed.
"""

import base64
import json
import uuid
from html import escape

from fhir.resources.R4B.annotation import Annotation
from fhir.resources.R4B.attachment import Attachment
from fhir.resources.R4B.bundle import Bundle, BundleEntry
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.composition import (
    Composition,
    CompositionAttester,
    CompositionRelatesTo,
    CompositionSection,
)
from fhir.resources.R4B.documentreference import (
    DocumentReference,
    DocumentReferenceContent,
    DocumentReferenceContext,
)
from fhir.resources.R4B.encounter import Encounter, EncounterHospitalization
from fhir.resources.R4B.episodeofcare import EpisodeOfCare, EpisodeOfCareStatusHistory
from fhir.resources.R4B.flag import Flag
from fhir.resources.R4B.identifier import Identifier
from fhir.resources.R4B.narrative import Narrative
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.period import Period
from fhir.resources.R4B.provenance import Provenance, ProvenanceAgent
from fhir.resources.R4B.questionnaireresponse import (
    QuestionnaireResponse,
    QuestionnaireResponseItem,
    QuestionnaireResponseItemAnswer,
)
from fhir.resources.R4B.reference import Reference
from fhir.resources.R4B.riskassessment import RiskAssessment
from fhir.resources.R4B.servicerequest import ServiceRequest
from fhir.resources.R4B.task import Task, TaskOutput

from apps.dha_interop.fhir_mapper import (
    _urn,
    build_condition_resource,
    build_encounter_resource,
    build_medication_request_resource,
    build_patient_resource,
)

from . import psychiatric_review
from .models import ClinicalFinding

_ENCOUNTER_STATUS = {
    "AWAITING": "arrived",
    "IN_TRIAGE": "triaged",
    "COMPLETED": "finished",
    "RECHECK_COMPLETED": "finished",
    # The episode closed before the triage was signed: the encounter is over.
    "ENDED_UNSIGNED": "finished",
}


# PENDING is "in progress" (psychiatric_review.py: the review has been opened);
# R4 `ready` would say it has not started.
def _episode_period(episode):
    """EpisodeOfCare.period — with its end once the episode is finished or cancelled."""
    return Period(
        start=episode.period_start.isoformat(),
        end=episode.period_end.isoformat() if episode.period_end else None,
    )


_TASK_STATUS = {
    "INITIATED": "requested",
    "PENDING": "in-progress",
    "COMPLETED": "completed",
    "CANCELLED": "cancelled",
}


def _local(valueset, code, display=None):
    return CodeableConcept(
        coding=[Coding(system=f"urn:citramac:codesystem:{valueset}", code=code, display=display)]
    )


def _answers(answers):
    items = []
    for link_id, value in sorted((answers or {}).items()):
        values = value if isinstance(value, list) else [value]
        values = [str(v) for v in values if v not in (None, "")]
        if not values:
            continue
        items.append(
            QuestionnaireResponseItem(
                linkId=link_id,
                answer=[QuestionnaireResponseItemAnswer(valueString=v) for v in values],
            )
        )
    return items or None


def _actor(user):
    name = f"{user.first_name} {user.last_name}".strip() or user.email
    return Reference(reference=_urn("Practitioner", user.id), display=name)


def build_triage_bundle(triage_encounter):
    te = triage_encounter
    patient = te.patient
    patient_ref = _urn("Patient", patient.id)
    episode_ref = _urn("EpisodeOfCare", te.episode_id)
    encounter_ref = _urn("Encounter", te.encounter_id)
    resources = [(patient_ref, build_patient_resource(patient))]

    history = [
        EpisodeOfCareStatusHistory(
            status=h.status,
            period=Period(
                start=h.period_start.isoformat(),
                end=h.period_end.isoformat() if h.period_end else None,
            ),
        )
        for h in te.episode.status_history.all()
    ]
    resources.append(
        (
            episode_ref,
            EpisodeOfCare(
                id=str(te.episode_id),
                status=te.episode.status,
                statusHistory=history or None,
                patient=Reference(reference=patient_ref),
                period=_episode_period(te.episode),
            ),
        )
    )
    latest = te.assessments.filter(status="COMPLETED").order_by("-version").first()
    resources.append(
        (
            encounter_ref,
            Encounter(
                id=str(te.encounter_id),
                status=_ENCOUNTER_STATUS.get(te.status, "unknown"),
                class_fhir=Coding(display="triage"),
                type=_encounter_type(latest.answers if latest else {}),
                priority=_local("triage-priority", te.priority) if te.priority else None,
                subject=Reference(reference=patient_ref),
                episodeOfCare=[Reference(reference=episode_ref)],
                period=Period(start=te.arrival_at.isoformat()),
                reasonCode=(
                    [CodeableConcept(text=te.presenting_concern)] if te.presenting_concern else None
                ),
            ),
        )
    )

    for assessment in te.assessments.filter(status="COMPLETED"):
        qr_ref = _urn("QuestionnaireResponse", assessment.id)
        resources.append(
            (
                qr_ref,
                QuestionnaireResponse(
                    id=str(assessment.id),
                    status="completed",
                    subject=Reference(reference=patient_ref),
                    encounter=Reference(reference=encounter_ref),
                    authored=assessment.signed_at.isoformat(),
                    item=_answers(assessment.answers),
                ),
            )
        )
        notes = [assessment.recommendation_reasons]
        if assessment.decision == "OVERRIDE":
            notes.append(f"Override reason: {assessment.override_reason}")
        resources.append(
            (
                _urn("RiskAssessment", assessment.id),
                RiskAssessment(
                    id=str(assessment.id),
                    status="final",
                    subject=Reference(reference=patient_ref),
                    encounter=Reference(reference=encounter_ref),
                    occurrenceDateTime=assessment.signed_at.isoformat(),
                    basis=[Reference(reference=qr_ref)],
                    note=[Annotation(text=n) for n in notes if n],
                ),
            )
        )
        observation_refs = []
        for finding in ClinicalFinding.objects.filter(
            source_type="TriageAssessment", source_id=assessment.id
        ).select_related("recorded_by"):
            ref = _urn("Observation", finding.id)
            observation_refs.append(Reference(reference=ref))
            resources.append(
                (ref, _finding_observation(finding, patient_ref, encounter_ref, qr_ref))
            )
        referrals = _referrals(assessment, patient_ref, encounter_ref)
        resources += referrals
        observation_refs += [Reference(reference=url) for url, _r in referrals]
        if assessment.signed_by:
            resources.append(
                (
                    _urn("Provenance", assessment.id),
                    Provenance(
                        id=f"prov-{assessment.id}",
                        target=[Reference(reference=qr_ref), *observation_refs],
                        recorded=assessment.signed_at.isoformat(),
                        agent=[ProvenanceAgent(who=_actor(assessment.signed_by))],
                    ),
                )
            )

    for alert in patient.clinical_alerts.filter(source_assessment__triage_encounter=te):
        resources.append(
            (
                _urn("Flag", alert.id),
                Flag(
                    id=str(alert.id),
                    status="active" if alert.status == "ACTIVE" else "inactive",
                    code=_local("clinical-alert", alert.alert_code, alert.label),
                    subject=Reference(reference=patient_ref),
                    encounter=Reference(reference=encounter_ref),
                    period=Period(start=alert.raised_at.isoformat()),
                ),
            )
        )
    for task in te.tasks.all():
        resources.append(
            (
                _urn("Task", task.id),
                Task(
                    id=str(task.id),
                    status=_TASK_STATUS[task.status],
                    intent="order",
                    code=_local("triage-action", task.action_code, task.action_label),
                    description=task.action_detail or None,
                    for_fhir=Reference(reference=patient_ref),
                    encounter=Reference(reference=encounter_ref),
                    authoredOn=task.created_at.isoformat(),
                    owner=Reference(display=task.owner),
                    # The care-plan action it carries out (triage_care_plan.py). The
                    # CarePlan is not in this bundle, so it is named, not referenced.
                    basedOn=(
                        [Reference(display=f"Care plan: {task.care_plan_activity.title}")]
                        if task.care_plan_activity_id
                        else None
                    ),
                    priority=task.priority or None,
                    lastModified=(task.completed_at or task.updated_at).isoformat(),
                    # A psychiatric review's outcome (psychiatric_review.py).
                    output=(
                        [
                            TaskOutput(
                                type=_local("task-output", "psychiatric-review-outcome"),
                                valueCodeableConcept=_local(
                                    "psychiatric-review-outcome",
                                    task.outcome,
                                    psychiatric_review.OUTCOMES.get(task.outcome),
                                ),
                            )
                        ]
                        if task.outcome
                        else None
                    ),
                    note=[Annotation(text=task.outcome_note)] if task.outcome_note else None,
                ),
            )
        )
        if task.outcome and task.completed_by:
            # Whose review the outcome is (guide.md §4 provenance on every assertion).
            resources.append(
                (
                    _urn("Provenance", f"task-{task.id}"),
                    Provenance(
                        id=f"prov-task-{task.id}",
                        target=[Reference(reference=_urn("Task", task.id))],
                        recorded=task.completed_at.isoformat(),
                        agent=[ProvenanceAgent(who=_actor(task.completed_by))],
                    ),
                )
            )

    bundle = Bundle(
        type="collection",
        entry=[BundleEntry(fullUrl=url, resource=resource) for url, resource in resources],
    )
    return json.loads(bundle.json())


def _encounter_type(answers):
    """Encounter type from the triage answers; "Other" keeps the clinician's own
    words as CodeableConcept.text beside the local code (no repurposed element)."""
    code = answers.get("b_encounter_type")
    if not code:
        return None
    concept = _local("triage-encounter-type", code)
    if code == "other" and answers.get("b_encounter_type_other"):
        concept.text = answers["b_encounter_type_other"]
    return [concept]


def _finding_performer(finding, patient_ref):
    """Who the finding is from (spec §18 SHOW SOURCE): the client for a client
    report, the named third party for a third-party report, else the clinician
    who observed or measured it. Who *recorded* it is the Provenance agent."""
    if finding.source_code == "CLIENT_REPORT":
        return [Reference(reference=patient_ref)]
    if finding.source_code == "THIRD_PARTY_REPORT":
        display = finding.source_label + (
            f" — {finding.source_detail}" if finding.source_detail else ""
        )
        return [Reference(display=display)]
    return [_actor(finding.recorded_by)] if finding.recorded_by else None


def _finding_observation(finding, patient_ref, encounter_ref, qr_ref):
    """One shared clinical finding (findings.py) as an Observation. Local codes
    only: VERIFY LOINC / SNOMED CT equivalents before any are emitted."""
    notes = [finding.summary, finding.note]
    return Observation(
        id=str(finding.id),
        status="final",
        category=[_local("clinical-finding-domain", finding.domain)],
        code=CodeableConcept(
            coding=[Coding(system="urn:citramac:codesystem:clinical-finding", code=finding.key)],
            text=finding.title,
        ),
        subject=Reference(reference=patient_ref),
        encounter=Reference(reference=encounter_ref),
        effectiveDateTime=finding.recorded_at.isoformat(),
        performer=_finding_performer(finding, patient_ref),
        valueCodeableConcept=_local(
            "clinical-finding-status", finding.status, finding.get_status_display()
        ),
        note=[Annotation(text=n) for n in notes if n] or None,
        derivedFrom=[Reference(reference=qr_ref)],
    )


def _facility(answers, prefix):
    name = answers.get(f"{prefix}_facility") or "Unnamed facility"
    fr = answers.get(f"{prefix}_fr")
    # VERIFY: the FR code identifier system URI — carried in the display until
    # the Kenya Core / Facility Registry system is confirmed.
    return Reference(display=f"{name} (FR code {fr})" if fr else name)


def _referrals(assessment, patient_ref, encounter_ref):
    """Triage v5 H: the referral the client arrived with (a ServiceRequest from
    the referring facility, its note a DocumentReference) and a referral out
    (a ServiceRequest from the signing clinician). Ids are derived from the
    signed assessment so a rebuilt bundle names the same resources."""
    answers = assessment.answers or {}
    subject = Reference(reference=patient_ref)
    encounter = Reference(reference=encounter_ref)
    signed_at = assessment.signed_at.isoformat()
    out = []
    if answers.get("h_referred_in") == "yes":
        doc_id = uuid.uuid5(assessment.id, "referral-in-note")
        request_id = uuid.uuid5(assessment.id, "referral-in")
        doc_ref = _urn("DocumentReference", doc_id)
        note = answers.get("h_ref_note") or ""
        out.append(
            (
                doc_ref,
                DocumentReference(
                    id=str(doc_id),
                    status="current",
                    type=CodeableConcept(text="Referral note from the referring facility"),
                    subject=subject,
                    date=signed_at,
                    author=[_facility(answers, "h_ref")],
                    content=[
                        DocumentReferenceContent(
                            attachment=Attachment(
                                contentType="text/plain; charset=utf-8",
                                data=base64.b64encode(note.encode()).decode(),
                            )
                        )
                    ],
                    context=DocumentReferenceContext(encounter=[encounter]),
                ),
            )
        )
        out.append(
            (
                _urn("ServiceRequest", request_id),
                ServiceRequest(
                    id=str(request_id),
                    status="active",
                    intent="order",
                    subject=subject,
                    encounter=encounter,
                    requester=_facility(answers, "h_ref"),
                    supportingInfo=[Reference(reference=doc_ref)],
                ),
            )
        )
    if answers.get("h_next") == "refer_out":
        request_id = uuid.uuid5(assessment.id, "referral-out")
        reason = answers.get("h_refer_reason") or ""
        out.append(
            (
                _urn("ServiceRequest", request_id),
                ServiceRequest(
                    id=str(request_id),
                    status="active",
                    intent="order",
                    code=_local(
                        "triage-medical-escalation", "refer_out", "Refer to another facility"
                    ),
                    subject=subject,
                    encounter=encounter,
                    authoredOn=signed_at,
                    requester=_actor(assessment.signed_by) if assessment.signed_by else None,
                    performer=[_facility(answers, "h_refer")],
                    reasonCode=[CodeableConcept(text=reason)] if reason else None,
                ),
            )
        )
    return out


def _narrative(text):
    return Narrative(
        status="additional", div=f'<div xmlns="http://www.w3.org/1999/xhtml">{escape(text)}</div>'
    )


def _discharge_med_request(line, patient_ref, summary):
    from .services import concept_labels

    resource = build_medication_request_resource(line, patient_ref)
    # CONTINUE / CHANGE / NEW are live orders after discharge; STOP is not.
    resource.status = "stopped" if line.action == "STOP" else "active"
    resource.category = [
        _local(
            "discharge-medication-action",
            line.action,
            concept_labels().get(("discharge-medication-action", line.action)),
        )
    ]
    resource.authoredOn = summary.signed_at.isoformat()
    if line.note:
        resource.note = [Annotation(text=line.note)]
    return resource


def _against_advice_provenances(admission, patient_ref, encounter_ref):
    """(fullUrl, Provenance) for each signed against-advice acknowledgement."""
    from apps.documents.consent_fhir import signature_parts

    from . import against_advice

    out = []
    for ack in against_advice.acknowledgements(admission):
        rows = against_advice.signatures_for(ack)
        if not rows:
            continue
        agents, signatures = signature_parts(rows, patient_ref)
        out.append(
            (
                _urn("Provenance", ack.id),
                Provenance(
                    id=f"ama-{ack.id}",
                    target=[Reference(reference=encounter_ref)],
                    recorded=max(r.captured_at for r in rows).isoformat(),
                    activity=CodeableConcept(
                        text="Acknowledgement of leaving against medical advice "
                        f"(facility wording, version {ack.wording_version})"
                    ),
                    agent=agents,
                    signature=signatures or None,
                ),
            )
        )
    return out


def build_discharge_bundle(summary):
    """FHIR document Bundle for one SIGNED discharge summary (docs/17).

    Composition (discharge summary) + Patient + EpisodeOfCare + the IMP Encounter
    (`hospitalization.dischargeDisposition`, `period.end`) + coded Conditions +
    discharge MedicationRequests + Provenance. An amendment's Composition
    `relatesTo` (replaces) the version it supersedes; the original is untouched.

    A client leaving against medical advice (disposition AMA) who acknowledged it
    adds one Provenance per acknowledgement, targeting the Encounter: one
    `signature` per drawn signature (sigFormat image/png, typed by the local
    signer-role code), and a client unable or refusing to sign as an agent whose
    role states the reason — never a signature (owner decisions 2026-11-26).

    VERIFY: Composition.type needs the LOINC discharge-summary document code
    (loinc.org) — carried as text only until confirmed; 57133-1 is the *referral
    note* code and must not be reused. VERIFY: national IG / profile and the
    disposition code system; the disposition is a local code until then.
    """
    from .services import concept_labels

    admission = summary.admission
    patient = summary.patient
    labels = concept_labels()
    patient_ref = _urn("Patient", patient.id)
    encounter_ref = _urn("Encounter", admission.id)
    composition_ref = _urn("Composition", summary.id)
    resources = [(patient_ref, build_patient_resource(patient))]

    episode = summary.episode
    episode_ref = None
    if episode:
        episode_ref = _urn("EpisodeOfCare", episode.id)
        resources.append(
            (
                episode_ref,
                EpisodeOfCare(
                    id=str(episode.id),
                    status=episode.status,
                    statusHistory=[
                        EpisodeOfCareStatusHistory(
                            status=h.status,
                            period=Period(
                                start=h.period_start.isoformat(),
                                end=h.period_end.isoformat() if h.period_end else None,
                            ),
                        )
                        for h in episode.status_history.all()
                    ]
                    or None,
                    patient=Reference(reference=patient_ref),
                    period=_episode_period(episode),
                ),
            )
        )

    encounter = build_encounter_resource(admission, patient_ref)
    encounter.status = "finished"
    encounter.period = Period(
        start=admission.admitted_at.isoformat(), end=summary.discharged_at.isoformat()
    )
    encounter.hospitalization = EncounterHospitalization(
        dischargeDisposition=_local(
            "discharge-disposition",
            summary.disposition,
            labels.get(("discharge-disposition", summary.disposition)),
        )
    )
    if episode_ref:
        encounter.episodeOfCare = [Reference(reference=episode_ref)]
    resources.append((encounter_ref, encounter))

    diagnosis_refs = []
    for diagnosis in summary.diagnoses.select_related("icd11_code"):
        ref = _urn("Condition", diagnosis.id)
        condition = build_condition_resource(diagnosis, patient_ref)
        condition.encounter = Reference(reference=encounter_ref)
        resources.append((ref, condition))
        diagnosis_refs.append(Reference(reference=ref))

    medication_refs = []
    for line in summary.medications.select_related("drug"):
        ref = _urn("MedicationRequest", line.id)
        resources.append((ref, _discharge_med_request(line, patient_ref, summary)))
        medication_refs.append(Reference(reference=ref))

    sections = [
        CompositionSection(
            title="Clinical status at discharge", text=_narrative(summary.clinical_status)
        ),
        CompositionSection(title="Treatment summary", text=_narrative(summary.treatment_summary)),
    ]
    if summary.legal_status_at_discharge:
        sections.append(
            CompositionSection(
                title="Legal status at discharge",
                text=_narrative(summary.legal_status_at_discharge),
            )
        )
    if diagnosis_refs:
        sections.append(CompositionSection(title="Diagnoses", entry=diagnosis_refs))
    if medication_refs:
        sections.append(CompositionSection(title="Discharge medications", entry=medication_refs))
    if summary.education:
        sections.append(
            CompositionSection(
                title="Education provided",
                text=_narrative(
                    "; ".join(labels.get(("discharge-education", c), c) for c in summary.education)
                ),
            )
        )

    # A document's references must resolve inside it, and no Practitioner is
    # emitted (workforce data, not yet profiled): the signer is named, not linked.
    author = Reference(display=_actor(summary.signed_by).display)
    composition = Composition(
        id=str(summary.id),
        status="amended" if summary.supersedes_id else "final",
        type=CodeableConcept(text="Discharge summary"),
        subject=Reference(reference=patient_ref),
        encounter=Reference(reference=encounter_ref),
        date=summary.signed_at.isoformat(),
        author=[author],
        title=f"Discharge summary (version {summary.version})",
        attester=[
            CompositionAttester(mode="legal", time=summary.signed_at.isoformat(), party=author)
        ],
        relatesTo=(
            [
                CompositionRelatesTo(
                    code="replaces",
                    targetReference=Reference(reference=_urn("Composition", summary.supersedes_id)),
                )
            ]
            if summary.supersedes_id
            else None
        ),
        section=sections,
    )
    provenance = Provenance(
        id=f"prov-{summary.id}",
        target=[Reference(reference=composition_ref)],
        recorded=summary.signed_at.isoformat(),
        agent=[
            ProvenanceAgent(
                who=author,
                role=[CodeableConcept(text=summary.signed_role)] if summary.signed_role else None,
            )
        ],
    )
    entries = [BundleEntry(fullUrl=composition_ref, resource=composition)]
    entries += [BundleEntry(fullUrl=url, resource=resource) for url, resource in resources]
    if summary.disposition == "AMA":
        for ack_ref, ack_provenance in _against_advice_provenances(
            admission, patient_ref, encounter_ref
        ):
            entries.append(BundleEntry(fullUrl=ack_ref, resource=ack_provenance))
    # The signature's Provenance stays the document's last entry.
    entries.append(BundleEntry(fullUrl=_urn("Provenance", summary.id), resource=provenance))
    # bdl-9 / bdl-10: a document carries its own identity and assembly time.
    # urn:ietf:rfc:3986 is the base-spec system for a value that is itself a URI.
    bundle = Bundle(
        type="document",
        identifier=Identifier(system="urn:ietf:rfc:3986", value=f"urn:uuid:{summary.id}"),
        timestamp=summary.signed_at.isoformat(),
        entry=entries,
    )
    return json.loads(bundle.json())
