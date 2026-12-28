"""Intervention-module endpoints: the v4 Interventions workspace and record
corrections, observation & safety, observation sets, SBAR, prescribing checks and
structured orders, MAR and restrictive practice."""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.clinical_encounter.models import PrescriptionItem
from apps.ipd_ward.models import MedicationAdministration

from . import episode_scope, intervention_catalogue
from . import interventions as iv
from .access import CARE, PRESCRIBE, clinical_only
from .models import (
    CosignRequest,
    InterventionRecord,
    MedicationHistoryEntry,
    RestrictiveCheck,
    RestrictivePracticeEpisode,
)
from .serializers import InterventionRecordSerializer
from .views import _is_org_admin, _patient, _vital_row


class InterventionWorkspaceView(APIView):
    """GET care/clients/<id>/interventions/workspace/ — care-plan actions, the
    clinical modules (with recommendations and tariff) and carried context."""

    def get(self, request, patient_id):
        return Response(intervention_catalogue.workspace(_patient(patient_id)))


class MedicalReviewSummaryView(APIView):
    """GET care/clients/<id>/medical-review/summary/ — what the record already
    holds for a medical review, read-only: the latest vital signs and early-warning
    score, active allergies, current medication orders, laboratory results, and the
    latest signed intake's Medical & Neurological History. Nothing is copied or stored."""

    @clinical_only()
    def get(self, request, patient_id):
        from apps.triage.models import VitalSigns

        from . import (
            client_report,
            intake,
            intake_schema,
            labs,
            medical_review,
            medical_review_plan,
            medication_orders,
            services,
        )

        patient = _patient(patient_id)
        vital = (
            episode_scope.in_current_episode(
                VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
            )
            .order_by("-recorded_at")
            .first()
        )
        signed = intake.latest_signed(patient)
        history = []
        if signed:
            # The section is found by its key; its title is only how it is shown.
            title = next(s["title"] for s in intake_schema.SECTIONS if s["key"] == "medical")
            sections = client_report._intake_sections(signed, services.concept_labels())
            history = next((s["rows"] for s in sections if s["title"] == title), [])
        return Response(
            {
                "vitals": _vital_row(vital) if vital else None,
                "allergies": client_report._allergies(patient),
                "can_sign": iv.can_prescribe(request.user),
                "diagnoses": medical_review.diagnosis_rows(patient),
                "staff": medical_review_plan.staff(patient, episode_scope.current_episode(patient)),
                "medicines": medication_orders.current_rows(patient),
                "labs": labs.review_rows(patient),
                # What the client reported taking at intake (current entries only).
                "reported_medicines": [
                    {
                        "name": m.name,
                        "dose": m.dose,
                        "frequency": m.frequency,
                        "route": m.route,
                        "status": m.get_status_display(),
                    }
                    for m in MedicationHistoryEntry.objects.filter(
                        patient=patient, superseded_at__isnull=True
                    ).order_by("name")
                ],
                "intake": {
                    "signed_at": (
                        signed.signed_at.isoformat() if signed and signed.signed_at else None
                    ),
                    "history": history,
                },
            }
        )


class MedicalReviewView(APIView):
    """POST care/clients/<id>/medical-review/ — sign a medical review."""

    @clinical_only(PRESCRIBE)
    def post(self, request, patient_id):
        from . import medical_review

        record = medical_review.sign(_patient(patient_id), request.user, request.data)
        return Response(InterventionRecordSerializer(record).data, status=status.HTTP_201_CREATED)


class MedicalReviewPlanView(APIView):
    """GET care/medical-reviews/<id>/plan/ — how each action of a signed
    review's plan stands now."""

    @clinical_only()
    def get(self, request, pk):
        from . import medical_review, medical_review_plan

        record = get_object_or_404(InterventionRecord, pk=pk, module=medical_review.MODULE)
        return Response(medical_review_plan.progress(record))


class InterventionVoidView(APIView):
    """POST care/interventions/<id>/void/ {reason} — correct a delivery recorded
    in error. Only its provider or an Org Admin may correct it."""

    def post(self, request, pk):
        record = get_object_or_404(InterventionRecord, pk=pk)
        if record.provider_id != request.user.id and not _is_org_admin(request.user):
            raise PermissionDenied(
                "Only the recording clinician or an Org Admin can correct this record."
            )
        record = intervention_catalogue.correct_record(
            request.user, record, request.data.get("reason")
        )
        return Response(InterventionRecordSerializer(record).data)


class ObservationConfigView(APIView):
    def get(self, request):
        return Response(iv.served_observation())


class ObservationStateView(APIView):
    def get(self, request, patient_id):
        return Response(iv.observation_state(_patient(patient_id)))


class ObservationLevelView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        iv.set_observation_level(
            patient, request.user, request.data.get("level"), request.data.get("reason")
        )
        return Response(iv.observation_state(patient), status=status.HTTP_201_CREATED)


class ObserverHandoverView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        iv.hand_over_observer(
            patient,
            request.user,
            request.data.get("observer_name"),
            request.data.get("observer_gender", ""),
        )
        return Response(iv.observation_state(patient), status=status.HTTP_201_CREATED)


class ObservationEntryView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        d = request.data
        iv.add_observation_entry(
            patient, request.user, d.get("location"), d.get("engagement", ""), d.get("note", "")
        )
        return Response(iv.observation_state(patient), status=status.HTTP_201_CREATED)


class ObservationSetView(APIView):
    """POST care/clients/<id>/observation-sets/ — a full set of vital signs, with
    the early warning score computed and unmeasured parameters reported."""

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        vital, warnings, skipped = iv.record_observation_set(patient, request.user, request.data)
        return Response(
            {**_vital_row(vital), "warnings": warnings, "not_measured": skipped},
            status=status.HTTP_201_CREATED,
        )


class SbarView(APIView):
    def get(self, request, patient_id):
        return Response({"text": iv.build_sbar(_patient(patient_id), request.user)})


class PrescribingChecksView(APIView):
    def post(self, request, patient_id):
        from apps.dha_interop.models import NationalDrugIndex

        # `drug_code` (optional) lets the check match by ingredient code too.
        code = str(request.data.get("drug_code") or "").strip()
        drug = NationalDrugIndex.objects.filter(pk=code).first() if code else None
        return Response(iv.prescribing_checks(_patient(patient_id), request.data.get("drug"), drug))


class PrescribingView(APIView):
    """GET care/clients/<id>/prescribing/ — allergy lock, who may prescribe and
    recent orders. POST — a structured order, checked before it is placed."""

    def get(self, request, patient_id):
        return Response(iv.prescribing_state(_patient(patient_id), request.user))

    def post(self, request, patient_id):
        patient = _patient(patient_id)
        iv.place_order(patient, request.user, request.data)
        return Response(iv.prescribing_state(patient, request.user), status=status.HTTP_201_CREATED)


class PrescriptionCosignView(APIView):
    @clinical_only()
    def post(self, request, pk):
        item = get_object_or_404(PrescriptionItem, pk=pk)
        iv.cosign_order(item, request.user)
        patient = item.prescription.encounter.patient
        return Response(iv.prescribing_state(patient, request.user))


class PrescriptionStatusView(APIView):
    """POST care/prescriptions/<id>/status/ {action: hold|resume|stop|entered_in_error,
    reason?, note} — R4 MedicationRequest.status (medication_orders)."""

    @clinical_only()
    def post(self, request, pk):
        from . import medication_orders

        item = get_object_or_404(PrescriptionItem, pk=pk)
        d = request.data
        medication_orders.change_status(
            item, request.user, str(d.get("action") or ""), d.get("reason") or "", d.get("note")
        )
        patient = item.prescription.encounter.patient
        return Response(iv.prescribing_state(patient, request.user))


class MarView(APIView):
    def get(self, request, patient_id):
        return Response(iv.mar_today(_patient(patient_id)))


class MarAdministerView(APIView):
    @clinical_only()
    def post(self, request, pk):
        entry = get_object_or_404(MedicationAdministration, pk=pk)
        d = request.data
        iv.record_administration(
            entry,
            request.user,
            d.get("outcome"),
            notes=d.get("notes", ""),
            indication=d.get("prn_indication", ""),
            witness=d.get("witness") or "",
            own_supply=d.get("own_supply", False),
            override_reason=d.get("override_reason", ""),
            allergy_override_reason=d.get("allergy_override_reason", ""),
            early_reason=d.get("early_reason", ""),
        )
        return Response(iv.mar_today(entry.patient))


class MarOrderAdministerView(APIView):
    """POST care/clients/<id>/mar/orders/<item>/administer/ {slot?, outcome, …} —
    a dose against an order at one of today's dose times, or unscheduled."""

    @clinical_only()
    def post(self, request, patient_id, item_id):
        from . import services

        patient = _patient(patient_id)
        admission = services.current_admission(patient)
        if admission is None:
            raise ValidationError(
                {"detail": "This client is not admitted, so there is no MAR to record on."}
            )
        item = get_object_or_404(iv.admission_orders(admission), pk=item_id)
        d = request.data
        iv.administer_order(
            admission,
            item,
            request.user,
            d.get("outcome"),
            slot=d.get("slot") or "",
            notes=d.get("notes", ""),
            indication=d.get("prn_indication", ""),
            witness=d.get("witness") or "",
            own_supply=d.get("own_supply", False),
            override_reason=d.get("override_reason", ""),
            allergy_override_reason=d.get("allergy_override_reason", ""),
            early_reason=d.get("early_reason", ""),
        )
        return Response(iv.mar_today(patient), status=status.HTTP_201_CREATED)


class DepotsDueView(APIView):
    """GET care/depots/ — depot injections due within a week, or overdue, at the
    user's branches. Lists names, so each client listed is a VIEW audit entry."""

    @clinical_only()
    def get(self, request):
        from apps.client_registry.models import Patient
        from apps.sysadmin_audit.audit import log_view

        from . import depots

        rows = depots.due_list()
        for patient in Patient.objects.filter(pk__in={r["patient_id"] for r in rows}):
            log_view(patient)
        return Response({"due": rows, "within_days": depots.DUE_WITHIN_DAYS})


class DepotGivenView(APIView):
    """POST care/clients/<id>/depots/<item>/administer/ {outcome, notes, witness, …}
    — a depot dose given (declined, withheld) in clinic."""

    @clinical_only()
    def post(self, request, patient_id, item_id):
        from . import depots

        patient = _patient(patient_id)
        item = get_object_or_404(
            PrescriptionItem, pk=item_id, prescription__encounter__patient=patient
        )
        d = request.data
        entry = depots.record_in_clinic(
            patient,
            item,
            request.user,
            d.get("outcome"),
            notes=d.get("notes", ""),
            witness=d.get("witness") or "",
            allergy_override_reason=d.get("allergy_override_reason", ""),
            early_reason=d.get("early_reason", ""),
        )
        return Response(
            {"entry": str(entry.pk), "status": entry.status, "next_due_on": iv.next_due_on(item)},
            status=status.HTTP_201_CREATED,
        )


class MarEffectView(APIView):
    @clinical_only()
    def post(self, request, pk):
        entry = get_object_or_404(MedicationAdministration, pk=pk)
        iv.record_effect(entry, request.user, request.data.get("effect"))
        return Response(iv.mar_today(entry.patient))


def _episode_row(e):
    cosign = CosignRequest.objects.filter(
        subject_type="RestrictivePracticeEpisode", subject_id=str(e.pk)
    ).first()
    return {
        "id": str(e.id),
        "kind": e.kind,
        "kind_display": e.get_kind_display(),
        "de_escalation": e.de_escalation,
        "authorised_by": iv._name(e.authorised_by),
        "start_at": e.start_at,
        "end_at": e.end_at,
        "injury_check": e.get_injury_check_display(),
        "incident_reference": e.incident_reference,
        "client_debrief_at": e.client_debrief_at,
        "staff_debrief_held": e.staff_debrief_held,
        "senior_review_due": iv.seclusion_review_due(e),
        "recorded_by": iv._name(e.recorded_by),
        "cosign_status": cosign.status if cosign else None,
        "checks": [
            {
                "id": str(c.id),
                "label": c.label,
                "due_at": c.due_at,
                "done_at": c.done_at,
                "done_by": iv._name(c.done_by),
            }
            for c in e.checks.all()
        ],
    }


class RestrictivePracticeView(APIView):
    def get(self, request, patient_id):
        rows = episode_scope.in_current_episode(
            RestrictivePracticeEpisode.objects.filter(patient_id=patient_id), patient_id
        ).prefetch_related("checks")
        from . import plan_extras

        return Response(
            {
                "results": [_episode_row(e) for e in rows],
                "de_escalation_options": iv.DE_ESCALATION,
                "authorisers": [
                    {"id": str(u.pk), "name": iv._name(u), "senior": plan_extras.can_cosign(u)}
                    for u in iv.restrictive_authorisers(request.user.organization_id)
                ],
            }
        )

    @clinical_only()
    def post(self, request, patient_id):
        episode = iv.record_restrictive_episode(_patient(patient_id), request.user, request.data)
        return Response(_episode_row(episode), status=status.HTTP_201_CREATED)


class RestrictiveCheckView(APIView):
    @clinical_only()
    def post(self, request, pk):
        check = get_object_or_404(RestrictiveCheck, pk=pk)
        iv.complete_check(check, request.user)
        return Response(_episode_row(check.episode))


class RestrictiveEndView(APIView):
    @clinical_only()
    def post(self, request, pk):
        episode = get_object_or_404(RestrictivePracticeEpisode, pk=pk)
        iv.end_episode(episode, request.data.get("end_at"))
        return Response(_episode_row(episode))


class RestrictiveDebriefView(APIView):
    @clinical_only()
    def post(self, request, pk):
        episode = get_object_or_404(RestrictivePracticeEpisode, pk=pk)
        return Response(_episode_row(iv.client_debrief(episode)))


class LabResultEntryView(APIView):
    """POST care/labs/orders/<id>/result/ {value, interpretation, unit?, reference_range?}
    — a result from the laboratory report; it awaits laboratory validation."""

    @clinical_only((CARE, "laboratory.results.validate"))
    def post(self, request, pk):
        from apps.lims.models import LabOrder

        from . import labs

        order = get_object_or_404(LabOrder.objects.select_related("encounter__patient"), pk=pk)
        labs.enter_result(order, request.user, request.data)
        return Response(
            labs.lab_overview(order.encounter.patient, request.user), status=status.HTTP_201_CREATED
        )


class LabOrderCancelView(APIView):
    """POST care/labs/orders/<id>/cancel/ {reason} — an order with no result yet."""

    @clinical_only((CARE, "laboratory.results.validate"))
    def post(self, request, pk):
        from apps.lims import workflow
        from apps.lims.models import LabOrder

        from . import labs

        order = get_object_or_404(LabOrder.objects.select_related("encounter__patient"), pk=pk)
        workflow.cancel_order(order, request.user, request.data.get("reason"))
        return Response(labs.lab_overview(order.encounter.patient, request.user))


class LabResultCorrectView(APIView):
    """POST care/labs/results/<id>/correct/ {result_value, interpretation, reason,
    unit?, reference_range?} — a correction of a validated result from the
    laboratory's amended report; it is validated again before it is shown."""

    @clinical_only((CARE, "laboratory.results.validate"))
    def post(self, request, pk):
        from apps.lims import workflow
        from apps.lims.models import LabResult

        from . import labs

        result = get_object_or_404(
            LabResult.objects.select_related("lab_order__encounter__patient"),
            pk=pk,
            is_validated=True,
        )
        data = {**request.data}
        data["result_value"] = request.data.get("result_value") or request.data.get("value")
        if not data.get("interpretation"):
            raise ValidationError(
                {"interpretation": "Flag the result Normal, Abnormal or Critical."}
            )
        workflow.correct_result(result, request.user, data)
        return Response(
            labs.lab_overview(result.lab_order.encounter.patient, request.user),
            status=status.HTTP_201_CREATED,
        )
