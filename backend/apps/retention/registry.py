"""
The client record, as one unit — every model that belongs to a Patient's
chart, with the ORM path from that model back to the Patient.

This one table drives three things, so they can never disagree about what
"the client record" contains:

- the archive write-guard (apps.retention.guards) — nothing under an
  archived client can be created, changed or deleted until it is restored;
- the retention scan's "last clinical activity" (apps.retention.services) —
  the latest `updated_at` across every row listed here;
- the never-hard-delete Django admin lock (apps.retention.apps.ready).

`tests.RegistryCoverageTests` fails if a model with a foreign key path to
Patient is added without being listed here, so a new clinical table can't
silently fall outside archiving.

Path "" means the model *is* the Patient.
"""

PATIENT_PATHS = {
    "client_registry.Patient": "",
    "client_registry.EmergencyContact": "patient",
    "client_registry.AllergyRecord": "patient",
    "client_registry.InsuranceCoverage": "patient",
    "client_registry.Appointment": "patient",
    "client_registry.Attachment": "patient",
    "client_registry.AttachmentDownloadRequest": "attachment__patient",
    "client_registry.ConsentRecord": "patient",
    "client_registry.ErasureRequest": "patient",
    "client_registry.PatientIdentifier": "patient",
    "client_registry.PatientAddress": "patient",
    "client_registry.PatientMerge": "surviving",
    "client_registry.PatientMergeReversal": "merge__surviving",
    "client_registry.PatientBranchLink": "patient",
    "clinical_encounter.Encounter": "patient",
    "clinical_encounter.SoapNote": "encounter__patient",
    "clinical_encounter.DiagnosisCode": "encounter__patient",
    "clinical_encounter.ClinicalOrder": "encounter__patient",
    "clinical_encounter.Prescription": "encounter__patient",
    "clinical_encounter.PrescriptionItem": "prescription__encounter__patient",
    "clinical_encounter.PrescriptionStatusChange": "item__prescription__encounter__patient",
    "clinical_encounter.ReferralPacket": "encounter__patient",
    "triage.VitalSigns": "encounter__patient",
    "triage.MentalStatusExam": "encounter__patient",
    "lims.LabOrder": "encounter__patient",
    "lims.LabSpecimen": "lab_order__encounter__patient",
    "lims.LabResult": "lab_order__encounter__patient",
    "pharmacy.DispenseRecord": "prescription_item__prescription__encounter__patient",
    "ipd_ward.Admission": "patient",
    "ipd_ward.MedicationAdministration": "patient",
    "ipd_ward.NursingNote": "admission__patient",
    "ipd_ward.ShiftHandover": "patient",
    "ipd_ward.ShiftAssignment": "patient",
    "ipd_ward.WardActivity": "patient",
    "ipd_ward.BedStay": "admission__patient",
    "ipd_ward.BedNight": "admission__patient",
    "billing.Invoice": "patient",
    "billing.InvoiceLine": "invoice__patient",
    "billing.Payment": "invoice__patient",
    "insurance_claims.PreAuthorization": "patient",
    "insurance_claims.InsuranceClaim": "patient",
    "insurance_claims.Remittance": "claim__patient",
    "insurance_claims.ClaimLine": "claim__patient",
    "insurance_claims.ClaimAttachment": "claim__patient",
    "insurance_claims.ShaVisit": "patient",
    "insurance_claims.ShaEligibilityCheck": "patient",
    "dha_interop.ShrConsent": "patient",
    "mhp_program.CareTeamMembership": "patient",
    "mhp_program.BiopsychosocialAssessment": "patient",
    "mhp_program.SubstanceUseEntry": "assessment__patient",
    "mhp_program.ReviewOfSystemEntry": "assessment__patient",
    "mhp_program.PsychotherapySession": "patient",
    "mhp_program.SudRehabPlan": "patient",
    "mhp_program.RehabMilestone": "plan__patient",
    "mhp_program.UrineDrugScreen": "plan__patient",
    "mhp_program.ClinicalReview": "patient",
    "mhp_program.SupervisionRequest": "patient",
    "care_pathway.EpisodeOfCare": "patient",
    "care_pathway.EpisodeStatusHistory": "episode__patient",
    "care_pathway.TriageEncounter": "patient",
    "care_pathway.TriageAssessment": "triage_encounter__patient",
    "care_pathway.TriageRecheck": "triage_encounter__patient",
    "care_pathway.ClinicalAlert": "patient",
    "care_pathway.ClinicalFinding": "patient",
    "care_pathway.CareTask": "patient",
    "care_pathway.IntakeAssessment": "patient",
    "care_pathway.MedicationHistoryEntry": "patient",
    "care_pathway.OutcomeScore": "patient",
    "care_pathway.AssessmentToolDecision": "patient",
    "care_pathway.AssessmentAttempt": "patient",
    "care_pathway.LabResultAcknowledgement": "patient",
    "care_pathway.LegalForm": "patient",
    "care_pathway.LegalStatus": "patient",
    "care_pathway.LegalStatusEvent": "legal_status__patient",
    "care_pathway.LegalDocument": "patient",
    "care_pathway.DischargeNotice": "legal_status__patient",
    "care_pathway.NaloxoneSupply": "patient",
    "care_pathway.OatEnrolment": "patient",
    "care_pathway.TherapyEpisode": "patient",
    "care_pathway.PsychotherapyNote": "patient",
    "care_pathway.PsychotherapyNoteAmendment": "patient",
    "care_pathway.RiskProposal": "patient",
    "care_pathway.CapacityAssessment": "patient",
    "care_pathway.VisitConsent": "patient",
    "care_pathway.ProgressNote": "patient",
    "care_pathway.EpisodeOutcome": "patient",
    "care_pathway.CarePlan": "patient",
    "care_pathway.CarePlanActivity": "care_plan__patient",
    "care_pathway.CarePlanVersion": "patient",
    "care_pathway.CarePlanTask": "activity__care_plan__patient",
    "care_pathway.CarePlanGoal": "patient",
    "care_pathway.CarePlanGoalProgress": "goal__patient",
    "care_pathway.CarePlanReview": "patient",
    "care_pathway.SafetyPlan": "patient",
    "care_pathway.MdtReview": "patient",
    "care_pathway.NursingCarePlanEntry": "patient",
    "care_pathway.ObservationLevelChange": "patient",
    "care_pathway.ObserverHandover": "patient",
    "care_pathway.ObservationEntry": "patient",
    "care_pathway.RestrictivePracticeEpisode": "patient",
    "care_pathway.RestrictiveCheck": "episode__patient",
    "care_pathway.CosignRequest": "patient",
    "care_pathway.InterventionRecord": "patient",
    "care_pathway.ChargeItem": "patient",
    "care_pathway.DischargeSummary": "patient",
    "care_pathway.DischargeMedicationLine": "summary__patient",
    "care_pathway.AgainstAdviceAcknowledgement": "patient",
    "care_pathway.GroupSessionEntry": "patient",
    "documents.GeneratedDocument": "patient",
    "documents.DocumentEvent": "patient",
    "documents.DisclosureRecord": "patient",
    "documents.PartySignature": "patient",
}

# A client with any row in one of these is held to the mental health /
# substance use retention period; any row in FINANCIAL_MODELS, to the
# financial one. The period applied is the longest that applies.
MENTAL_HEALTH_MODELS = {label for label in PATIENT_PATHS if label.startswith("mhp_program.")} | {
    # Every encounter, diagnosis and inpatient stay here is mental-health care:
    # they are as revealing as the notes, and decide the same retention period.
    "clinical_encounter.Encounter",
    "clinical_encounter.SoapNote",
    "clinical_encounter.DiagnosisCode",
    "clinical_encounter.ClinicalOrder",
    "clinical_encounter.Prescription",
    "clinical_encounter.PrescriptionItem",
    "clinical_encounter.PrescriptionStatusChange",
    "clinical_encounter.ReferralPacket",
    "pharmacy.DispenseRecord",
    "ipd_ward.Admission",
    "ipd_ward.MedicationAdministration",
    "ipd_ward.NursingNote",
    "ipd_ward.ShiftHandover",
    "ipd_ward.ShiftAssignment",
    "ipd_ward.WardActivity",
    "ipd_ward.BedStay",
    "care_pathway.EpisodeOfCare",
    "care_pathway.EpisodeStatusHistory",
    "care_pathway.TriageEncounter",
    "care_pathway.ClinicalAlert",
    "care_pathway.ClinicalFinding",
    "care_pathway.CareTask",
    "triage.MentalStatusExam",
    "care_pathway.TriageAssessment",
    "care_pathway.TriageRecheck",
    "care_pathway.IntakeAssessment",
    "care_pathway.MedicationHistoryEntry",
    "care_pathway.OutcomeScore",
    "care_pathway.AssessmentToolDecision",
    "care_pathway.AssessmentAttempt",
    "care_pathway.LabResultAcknowledgement",
    "care_pathway.LegalForm",
    "care_pathway.LegalStatus",
    "care_pathway.LegalStatusEvent",
    "care_pathway.LegalDocument",
    "care_pathway.DischargeNotice",
    "care_pathway.NaloxoneSupply",
    "care_pathway.OatEnrolment",
    "care_pathway.TherapyEpisode",
    "care_pathway.PsychotherapyNote",
    "care_pathway.PsychotherapyNoteAmendment",
    "care_pathway.RiskProposal",
    "care_pathway.CapacityAssessment",
    "care_pathway.VisitConsent",
    "care_pathway.ProgressNote",
    "care_pathway.EpisodeOutcome",
    "care_pathway.CarePlan",
    "care_pathway.CarePlanActivity",
    "care_pathway.CarePlanVersion",
    "care_pathway.CarePlanTask",
    "care_pathway.CarePlanGoal",
    "care_pathway.CarePlanGoalProgress",
    "care_pathway.CarePlanReview",
    "care_pathway.SafetyPlan",
    "care_pathway.MdtReview",
    "care_pathway.NursingCarePlanEntry",
    "care_pathway.ObservationLevelChange",
    "care_pathway.ObserverHandover",
    "care_pathway.ObservationEntry",
    "care_pathway.RestrictivePracticeEpisode",
    "care_pathway.RestrictiveCheck",
    "care_pathway.CosignRequest",
    "care_pathway.InterventionRecord",
    "care_pathway.DischargeSummary",
    "care_pathway.DischargeMedicationLine",
    "care_pathway.AgainstAdviceAcknowledgement",
    "care_pathway.GroupSessionEntry",
    "documents.GeneratedDocument",
    "documents.DocumentEvent",
    "documents.DisclosureRecord",
    "documents.PartySignature",
    "dha_interop.ShrConsent",
}

FINANCIAL_MODELS = {
    "billing.Invoice",
    "billing.InvoiceLine",
    "billing.Payment",
    "insurance_claims.PreAuthorization",
    "insurance_claims.InsuranceClaim",
    "insurance_claims.Remittance",
    "insurance_claims.ClaimLine",
    "insurance_claims.ClaimAttachment",
    "insurance_claims.ShaVisit",
    "insurance_claims.ShaEligibilityCheck",
    "care_pathway.ChargeItem",
    "ipd_ward.BedNight",
}


# Clinical, but not specific to mental-health care (a blood test, an allergy,
# a pulse). Every label in PATIENT_PATHS is in at least one of these four sets
# (tests.RegistryCoverageTests), so a new table is always classified.
GENERAL_CLINICAL_MODELS = {
    "client_registry.AllergyRecord",
    "client_registry.Attachment",
    "client_registry.PatientIdentifier",
    "triage.VitalSigns",
    "lims.LabOrder",
    "lims.LabSpecimen",
    "lims.LabResult",
}


# Demographic and administrative parts of the record. They count towards
# the archive clock (anything touched keeps the record active) but not
# towards the *clinical* clock the erasure workflow's statutory-minimum
# check uses — DPIA-CAFRIC-MENTAL-HEALTH-MHP.md §1 times that minimum from
# the last clinical contact, not from registration or a phone-number edit.
ADMINISTRATIVE_MODELS = {
    "client_registry.Patient",
    "client_registry.PatientAddress",
    "client_registry.EmergencyContact",
    "client_registry.InsuranceCoverage",
    "client_registry.Appointment",
    "client_registry.ConsentRecord",
    "client_registry.ErasureRequest",
    "client_registry.AttachmentDownloadRequest",
    "client_registry.PatientMerge",
    "client_registry.PatientMergeReversal",
    "client_registry.PatientBranchLink",
    "mhp_program.CareTeamMembership",
}


def patient_models():
    """(model class, path) for every registered model."""
    from django.apps import apps

    return [(apps.get_model(label), path) for label, path in PATIENT_PATHS.items()]
