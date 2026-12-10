"""
Which tenant tables are isolated per branch, and how each reaches its branch.

Applied at startup (TenancyConfig.ready) as `Model.branch_scope_path`, which
TenantScopedQuerySet uses to narrow every query to the branches a request may
see (apps.tenancy.context.get_branch_scope). A row is visible when any of its
paths lands on a visible branch. A row none of whose paths reaches a branch
(made before branches were stamped, or with no episode link) is visible
wherever its client is visible.

Clients (owner's decision of 2026-12-03, replacing the organisation-wide
registry of 2026-10-26): a branch sees a client registered there
(`Patient.registration_branch`), brought in there (`PatientBranchLink`, found
by an exact identifier and a reason), or with an episode of care there. A
client registered before branches were recorded, with no branched episode and
no link, stays visible across the organisation. Everything else about the
client — identifiers, contacts, allergies, consents, alerts, care team —
follows the client (`PATIENT_PATH`): visible exactly where the client is.

Client-level clinical records with no episode (safety plans, outcome scores,
findings, observations, …) carry the branch they were written at (`STAMPED`)
and stay in it. Active risk alerts follow the client so a risk is never hidden
from the clinician in front of them; another branch sees their title, status
and dates, not who raised or resolved them (apps.care_pathway.views._alert_row).
Allergies follow the client too.

`STAMPED` models take the request's working branch on create when no branch
was given (apps.tenancy.models.TenantScopedModel.save).
"""

BRANCH_SCOPED = {
    # Episode of care and what hangs off it
    "care_pathway.EpisodeOfCare": ("branch",),
    "care_pathway.EpisodeStatusHistory": ("episode__branch",),
    "care_pathway.EpisodeOutcome": ("episode__branch",),
    "care_pathway.TriageEncounter": ("episode__branch",),
    "care_pathway.TriageAssessment": ("triage_encounter__episode__branch",),
    "care_pathway.TriageRecheck": ("triage_encounter__episode__branch",),
    "care_pathway.CareTask": (
        "triage_encounter__episode__branch",
        "episode__branch",
        "encounter__branch",
    ),
    "care_pathway.IntakeAssessment": ("episode__branch",),
    "care_pathway.MedicationHistoryEntry": ("episode__branch",),
    "care_pathway.CarePlan": ("episode__branch",),
    "care_pathway.CarePlanVersion": ("care_plan__episode__branch",),
    "care_pathway.CarePlanActivity": ("care_plan__episode__branch",),
    "care_pathway.CarePlanTask": ("activity__care_plan__episode__branch",),
    "care_pathway.ChargeItem": ("episode__branch",),
    "care_pathway.DischargeSummary": ("episode__branch",),
    "care_pathway.AgainstAdviceAcknowledgement": (
        "admission__episode__branch",
        "admission__encounter__branch",
    ),
    # encounter__branch too: a copied v3 SOAP note may have no episode, and must
    # stay in its encounter's branch rather than become organisation-wide.
    "care_pathway.ProgressNote": ("episode__branch", "encounter__branch"),
    "care_pathway.PsychotherapyNote": ("episode__branch",),
    "care_pathway.LegalStatus": ("episode__branch",),
    "care_pathway.LegalForm": ("episode__branch", "admission__episode__branch"),
    "care_pathway.GroupSession": ("appointment__branch",),
    "care_pathway.GroupSessionEntry": ("episode__branch",),
    "documents.GeneratedDocument": ("episode__branch",),
    "dha_interop.ShrConsent": ("branch",),
    # Appointments and encounters
    "client_registry.Appointment": ("branch",),
    "clinical_encounter.Encounter": ("branch",),
    "clinical_encounter.SoapNote": ("encounter__branch",),
    "clinical_encounter.DiagnosisCode": ("encounter__branch",),
    "clinical_encounter.ClinicalOrder": ("encounter__branch",),
    "clinical_encounter.Prescription": ("encounter__branch",),
    "clinical_encounter.PrescriptionItem": ("prescription__encounter__branch",),
    "clinical_encounter.PrescriptionStatusChange": ("item__prescription__encounter__branch",),
    "clinical_encounter.ReferralPacket": ("encounter__branch",),
    "triage.VitalSigns": ("encounter__branch",),
    "triage.MentalStatusExam": ("encounter__branch",),
    "lims.LabOrder": ("encounter__branch",),
    "lims.LabSpecimen": ("lab_order__encounter__branch",),
    "lims.LabResult": ("lab_order__encounter__branch",),
    # Inpatient
    "ipd_ward.Ward": ("branch",),
    "ipd_ward.Admission": ("episode__branch", "encounter__branch"),
    "ipd_ward.MedicationAdministration": (
        "admission__episode__branch",
        "admission__encounter__branch",
        "encounter__branch",
    ),
    "ipd_ward.NursingNote": ("admission__episode__branch", "admission__encounter__branch"),
    "ipd_ward.Room": ("ward__branch",),
    "ipd_ward.Bed": ("ward__branch",),
    "ipd_ward.BedStay": ("admission__episode__branch", "admission__encounter__branch"),
    "ipd_ward.BedNight": ("admission__episode__branch", "admission__encounter__branch"),
    "ipd_ward.ShiftHandover": ("admission__episode__branch", "admission__encounter__branch"),
    "ipd_ward.ShiftAssignment": ("admission__episode__branch", "admission__encounter__branch"),
    "ipd_ward.WardActivity": ("admission__episode__branch", "admission__encounter__branch"),
    # Finance — billing, claims, SHA
    "billing.CostCenter": ("branch",),
    "billing.Invoice": ("encounter__branch",),
    "billing.InvoiceLine": ("invoice__encounter__branch", "charge_item__episode__branch"),
    "billing.Payment": ("invoice__encounter__branch",),
    "billing.PaymentOverride": (
        "prescription_item__prescription__encounter__branch",
        "lab_order__encounter__branch",
    ),
    "insurance_claims.ShaEligibilityCheck": ("branch",),
    "insurance_claims.ShaVisit": ("branch",),
    "insurance_claims.InsuranceClaim": ("sha_visit__branch", "encounter__branch"),
    "insurance_claims.ClaimLine": ("claim__sha_visit__branch", "claim__encounter__branch"),
    "insurance_claims.PreAuthorization": ("encounter__branch",),
    "insurance_claims.Remittance": ("claim__sha_visit__branch", "claim__encounter__branch"),
    "insurance_claims.ClaimAttachment": ("claim__sha_visit__branch", "claim__encounter__branch"),
    # Pharmacy stores
    "pharmacy.Store": ("branch",),
    "pharmacy.DrugStockItem": ("store__branch",),
    "pharmacy.StockLevel": ("store__branch",),
    "pharmacy.ControlledStockCheck": ("store__branch",),
    "pharmacy.StockRequest": ("requesting_store__branch", "supplying_store__branch"),
    "pharmacy.StockRequestLine": (
        "request__requesting_store__branch",
        "request__supplying_store__branch",
    ),
    "pharmacy.StockMovement": ("stock_item__store__branch",),
    "pharmacy.StockReceipt": ("store__branch",),
    "pharmacy.StockAdjustment": ("stock_item__store__branch",),
    "pharmacy.SupplierReturn": ("store__branch",),
    "pharmacy.StockTake": ("store__branch",),
    "pharmacy.StockTakeLine": ("stock_take__store__branch",),
    "pharmacy.DispenseRecord": (
        "stock_item__store__branch",
        "prescription_item__prescription__encounter__branch",
    ),
    # Client-level clinical records (2026-12-03): the branch they were written
    # at, their episode (care_pathway 0077), plus whatever link they have to an
    # encounter, care-plan action or admission.
    "care_pathway.AssessmentAttempt": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.AssessmentToolDecision": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.CapacityAssessment": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.ClinicalFinding": ("branch", "episode__branch", "encounter__branch"),
    "care_pathway.CosignRequest": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.InterventionRecord": (
        "branch",
        "episode__branch",
        "activity__care_plan__episode__branch",
    ),
    "care_pathway.NaloxoneSupply": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.OatEnrolment": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.ObservationEntry": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.ObservationLevelChange": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.ObserverHandover": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.OutcomeScore": ("branch", "episode__branch", "source_intake__episode__branch"),
    "care_pathway.RestrictivePracticeEpisode": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.RiskProposal": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.SafetyPlan": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.TherapyEpisode": (
        "branch",
        "episode__branch",
        "activity__care_plan__episode__branch",
    ),
    "care_pathway.VisitConsent": (
        "branch",
        "episode__branch",
    ),
    "care_pathway.CarePlanGoal": ("care_plan__episode__branch",),
    "care_pathway.CarePlanReview": ("care_plan__episode__branch",),
    "care_pathway.MdtReview": ("care_plan__episode__branch",),
    "care_pathway.NursingCarePlanEntry": ("care_plan__episode__branch",),
    "care_pathway.LabResultAcknowledgement": ("result__lab_order__encounter__branch",),
    "care_pathway.LegalDocument": (
        "legal_status__episode__branch",
        "examination_encounter__branch",
    ),
    "care_pathway.PsychotherapyNoteAmendment": ("note__episode__branch",),
    "client_registry.Attachment": (
        "branch",
        "admission__episode__branch",
        "admission__encounter__branch",
    ),
    "client_registry.AllergyRecord": ("branch",),
    "documents.DisclosureRecord": ("document__episode__branch",),
    "documents.DocumentEvent": ("document__episode__branch",),
    "documents.PartySignature": (
        "branch",
        "document__episode__branch",
        "ama_acknowledgement__admission__episode__branch",
    ),
    "mhp_program.BiopsychosocialAssessment": ("branch",),
    "mhp_program.ClinicalReview": ("branch",),
    "mhp_program.PsychotherapySession": ("branch",),
    "mhp_program.SudRehabPlan": ("branch",),
    "mhp_program.SupervisionRequest": ("branch",),
    # Visible from either end: the sending and the receiving branch both see it.
    "pharmacy.StockTransfer": ("from_store__branch", "to_store__branch"),
    # Aggregate reports compiled for one branch (facility)
    "mhp_program.NacadaNdoReport": ("branch",),
    "mhp_program.NacadaReportSend": ("report__branch",),
    "moh_reporting.MohSummaryReport": ("branch",),
}

STAMPED = {
    "care_pathway.EpisodeOfCare",
    "client_registry.Appointment",
    "client_registry.AllergyRecord",
    "clinical_encounter.Encounter",
    # Not branch-scoped (it follows the client), but the branch is kept so
    # another branch isn't told who raised it (care_pathway.views._alert_row).
    "care_pathway.ClinicalAlert",
    # Client-level clinical records (2026-12-03).
    "care_pathway.AssessmentAttempt",
    "care_pathway.AssessmentToolDecision",
    "care_pathway.CapacityAssessment",
    "care_pathway.ClinicalFinding",
    "care_pathway.CosignRequest",
    "care_pathway.InterventionRecord",
    "care_pathway.NaloxoneSupply",
    "care_pathway.OatEnrolment",
    "care_pathway.ObservationEntry",
    "care_pathway.ObservationLevelChange",
    "care_pathway.ObserverHandover",
    "care_pathway.OutcomeScore",
    "care_pathway.RestrictivePracticeEpisode",
    "care_pathway.RiskProposal",
    "care_pathway.SafetyPlan",
    "care_pathway.TherapyEpisode",
    "care_pathway.VisitConsent",
    "client_registry.Attachment",
    "documents.PartySignature",
    "mhp_program.BiopsychosocialAssessment",
    "mhp_program.ClinicalReview",
    "mhp_program.PsychotherapySession",
    "mhp_program.SudRehabPlan",
    "mhp_program.SupervisionRequest",
}

# The field each model names its client by, for rows that reach no branch
# (and for tables that are not branch-scoped at all): such a row is visible
# exactly where its client is. Every other model with a `patient` foreign key
# is added automatically in apply_branch_scope.
PATIENT_PATH = {
    "client_registry.PatientMerge": "surviving",
}


def patient_scope_q(branch_ids):
    """Which clients a request scoped to `branch_ids` may see (2026-12-03)."""
    from django.db.models import Exists, OuterRef, Q

    from apps.care_pathway.models import EpisodeOfCare
    from apps.client_registry.models import PatientBranchLink

    episodes = EpisodeOfCare.all_objects.filter(patient=OuterRef("pk"))
    links = PatientBranchLink.all_objects.filter(patient=OuterRef("pk"))
    legacy = (
        Q(registration_branch__isnull=True)
        & ~Exists(episodes.filter(branch__isnull=False))
        & ~Exists(links)
    )
    return (
        Q(registration_branch_id__in=branch_ids)
        | Exists(episodes.filter(branch_id__in=branch_ids))
        | Exists(links.filter(branch_id__in=branch_ids))
        | legacy
    )


def apply_branch_scope():
    from django.apps import apps
    from django.core.exceptions import FieldDoesNotExist

    patient_model = apps.get_model("client_registry.Patient")
    patient_model.branch_scope_q = staticmethod(patient_scope_q)
    patient_model.stamps_working_branch = "registration_branch"

    for label, paths in BRANCH_SCOPED.items():
        model = apps.get_model(label)
        model.branch_scope_path = paths
    for label in STAMPED:
        apps.get_model(label).stamps_working_branch = "branch"

    for model in apps.get_models():
        label = model._meta.label
        if model is patient_model or not hasattr(model, "branch_scope_patient"):
            continue
        field = PATIENT_PATH.get(label)
        if field is None:
            try:
                candidate = model._meta.get_field("patient")
            except FieldDoesNotExist:
                continue
            if not (candidate.is_relation and candidate.related_model is patient_model):
                continue
            field = "patient"
        model.branch_scope_patient = field
