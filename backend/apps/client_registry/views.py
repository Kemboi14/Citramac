from django.db import models
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.retention.mixins import NoHardDeleteMixin
from apps.sysadmin_audit.mixins import AuditedReadMixin
from config.errors import error_response

from .consent import capture_consent
from .erasure import execute_erasure
from .identifier_crypto import blind_index
from .identity import generate_citramac_number
from .models import (
    AllergyRecord,
    Appointment,
    Attachment,
    ConsentRecord,
    ErasureRequest,
    Patient,
)
from .serializers import (
    AllergyRecordSerializer,
    AppointmentSerializer,
    AttachmentSerializer,
    ConsentRecordSerializer,
    EmergencyContactSerializer,
    ErasureRequestSerializer,
    InsuranceCoverageSerializer,
    PatientDetailSerializer,
    PatientListSerializer,
)


def _is_org_admin(user):
    from apps.accounts.access import is_org_admin

    return user.is_superuser or is_org_admin(user)


def _is_compliance_officer(user):
    """docs/09 §9.5's "compliance officer" sign-off maps to the Auditor role."""
    from apps.accounts.access import is_org_auditor

    return user.is_superuser or is_org_auditor(user)


def _generate_citramac_number(organization, temporary=False):
    return generate_citramac_number(organization, temporary=temporary)


class PatientViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """docs/10-API-SPECIFICATION.md §10.4 — Module 1."""

    @action(detail=False, methods=["get"], url_path="registry")
    def registry(self, request):
        """Read-time registry view over patients and their current care records."""
        from apps.care_pathway.models import EpisodeOfCare, TriageEncounter
        from apps.care_pathway.services import EFFECTIVE_STATUS_LABELS
        from apps.ipd_ward.models import Admission
        from apps.mhp_program.models import BiopsychosocialAssessment

        TRIAGE_QUEUE_STATES = ("AWAITING", "IN_TRIAGE", "RECHECK_DUE")

        # `?sort=recent` lists the newest registrations first, so a client just
        # registered is at the top; the default is by surname.
        ordering = (
            ("-registered_at",)
            if request.query_params.get("sort") == "recent"
            else ("last_name", "first_name")
        )
        patients = list(
            self.get_queryset()
            .filter(archived_at__isnull=True, merged_into__isnull=True)
            .select_related("doctor")
            .order_by(*ordering)
        )
        patient_ids = [patient.id for patient in patients]

        admissions = {}
        for admission in (
            Admission.objects.filter(
                patient_id__in=patient_ids, status__in=("ADMITTED", "TRANSFERRED")
            )
            .select_related("bed__ward", "consultant")
            .order_by("admitted_at")
        ):
            admissions[admission.patient_id] = admission

        # The latest admission of any status: a triage opened before it is
        # overtaken by it, and a discharge is shown as such.
        latest_admission = {}
        for adm in Admission.objects.filter(patient_id__in=patient_ids).order_by("admitted_at"):
            latest_admission[adm.patient_id] = adm

        episodes = {}
        for episode in EpisodeOfCare.objects.filter(patient_id__in=patient_ids).select_related(
            "care_manager"
        ):
            if (
                episode.patient_id not in episodes
                or episode.period_start > episodes[episode.patient_id].period_start
            ):
                episodes[episode.patient_id] = episode

        latest_triage = {}
        for triage in TriageEncounter.objects.filter(patient_id__in=patient_ids).order_by(
            "arrival_at"
        ):
            latest_triage[triage.patient_id] = triage

        priorities = {}
        for triage in (
            TriageEncounter.objects.filter(patient_id__in=patient_ids, triage_version__gt=0)
            .order_by("last_triaged_at")
            .values("patient_id", "priority")
        ):
            priorities[triage["patient_id"]] = triage["priority"]

        levels_of_care = {}
        for assessment in (
            BiopsychosocialAssessment.objects.filter(patient_id__in=patient_ids, status="SUBMITTED")
            .exclude(level_of_care="")
            .order_by("created_at")
            .values("patient_id", "level_of_care")
        ):
            levels_of_care[assessment["patient_id"]] = assessment["level_of_care"]

        allergies = {}
        for allergy in (
            AllergyRecord.objects.filter(
                patient_id__in=patient_ids,
                clinical_status="ACTIVE",
                allergy_type="ALLERGY",
            )
            .exclude(verification_status="REFUTED")
            .order_by("noted_at")
        ):
            allergies.setdefault(allergy.patient_id, []).append(allergy.substance)

        rows = []
        for patient in patients:
            admission = admissions.get(patient.id)
            episode = episodes.get(patient.id)
            triage = latest_triage.get(patient.id)
            priority = priorities.get(patient.id) or (
                admission.clinical_priority if admission else ""
            )
            setting = (
                "INPATIENT"
                if admission
                else levels_of_care.get(patient.id) or patient.patient_category
            )
            # Triage states as the triage queue and dashboard show them
            # (services.triage_worklist): a completed triage whose re-check
            # time has come is "Re-check due", not the episode's status.
            last_admission = latest_admission.get(patient.id)
            triage_state = triage.effective_status if triage else ""
            if triage and last_admission and last_admission.admitted_at >= triage.arrival_at:
                triage_state = ""
            if admission:
                status_label = "Inpatient"
            elif triage_state in TRIAGE_QUEUE_STATES:
                status_label = EFFECTIVE_STATUS_LABELS[triage_state]
            elif (
                last_admission
                and last_admission.status == "DISCHARGED"
                and episode
                and episode.status in EpisodeOfCare.OPEN_STATUSES
                and (triage is None or last_admission.admitted_at >= triage.arrival_at)
            ):
                status_label = "Discharged from inpatient"
            elif episode:
                status_label = episode.get_status_display()
            else:
                status_label = "Active"

            team_parts = []
            clinician = (
                (admission.consultant if admission else None)
                or (episode.care_manager if episode else None)
                or patient.doctor
            )
            if clinician:
                team_parts.append(clinician.get_full_name())
            if admission:
                team_name = admission.primary_care_team or (
                    f"{admission.bed.ward.name} team" if admission.bed_id else ""
                )
                if team_name:
                    team_parts.append(team_name)

            rows.append(
                {
                    "id": str(patient.id),
                    "name": patient.get_full_name(),
                    "client_number": patient.uhid_number or patient.citramac_number,
                    "age": patient.age_years,
                    "sex": patient.gender,
                    "setting": setting,
                    "priority": priority,
                    "status": status_label,
                    "allergy_status": patient.allergy_status,
                    "allergies": allergies.get(patient.id, []),
                    "responsible_team": " · ".join(team_parts),
                }
            )

        total_client_count = len(rows)
        query = (request.query_params.get("q") or "").strip().casefold()
        if query:
            rows = [
                row
                for row in rows
                if query in row["name"].casefold() or query in row["client_number"].casefold()
            ]
        category = request.query_params.get("category")
        if category == "awaiting-triage":
            queue_labels = {EFFECTIVE_STATUS_LABELS[state] for state in TRIAGE_QUEUE_STATES}
            rows = [row for row in rows if row["status"] in queue_labels]
        elif category == "emergency":
            rows = [row for row in rows if row["priority"] in ("RED", "ORANGE")]
        elif category in ("INPATIENT", "OUTPATIENT", "RESIDENTIAL"):
            rows = [row for row in rows if row["setting"] == category]

        page = self.paginate_queryset(rows)
        if page is not None:
            response = self.get_paginated_response(page)
            response.data["total_count"] = total_client_count
            return response
        return Response({"count": len(rows), "total_count": total_client_count, "results": rows})

    def get_serializer_class(self):
        return PatientListSerializer if self.action == "list" else PatientDetailSerializer

    def get_queryset(self):
        queryset = Patient.objects.select_related("doctor").order_by("-registered_at")
        if self.action == "list":
            # Archived client records (apps.retention) drop out of the
            # registry by default; `?archived=include` shows them alongside
            # active ones, `?archived=only` shows just them. Opening one by
            # id always works — it's read-only, not hidden.
            params = self.request.query_params
            archived = params.get("archived")
            if archived == "only":
                queryset = queryset.filter(archived_at__isnull=False)
            elif archived != "include":
                queryset = queryset.filter(archived_at__isnull=True)
            # A temporary record merged into an identified client is not a
            # second client; opening it by id still works (Patient.link).
            queryset = queryset.filter(merged_into__isnull=True)
            if params.get("legal_hold") == "true":
                queryset = queryset.filter(legal_hold=True)
            q = (params.get("q") or "").strip()
            if q:
                queryset = queryset.filter(
                    models.Q(first_name__icontains=q)
                    | models.Q(last_name__icontains=q)
                    | models.Q(uhid_number__icontains=q)
                    | models.Q(citramac_number__icontains=q)
                    | models.Q(national_id__icontains=q)
                    | models.Q(national_id_index=blind_index(q))
                )
        return queryset

    def perform_create(self, serializer):
        serializer.save(
            organization=self.request.user.organization,
            registered_by=self.request.user,
            citramac_number=_generate_citramac_number(
                self.request.user.organization,
                # Unidentified / unknown arrivals get a temporary CIT-ER number.
                temporary=serializer.validated_data.get(
                    "identity_status", Patient.IDENTITY_IDENTIFIED
                )
                != Patient.IDENTITY_IDENTIFIED,
            ),
        )

    @action(detail=True, methods=["post"], url_path="client-registry")
    def client_registry(self, request, pk=None):
        """
        DHA Client Registry. `{"confirm": false}` (default) searches and shows
        the match; `{"confirm": true, "cr_id": …}` re-fetches the same record
        server-side and, if it still carries that CR ID, records it as a
        verified identifier slice (apps.dha_interop.registries). Nothing the
        browser sends about the match is trusted.
        """
        from apps.dha_interop import registries

        patient = self.get_object()
        id_type = (request.data.get("identification_type") or "").strip()
        number = (request.data.get("identification_number") or "").strip()
        if not id_type:
            id_type, number = registries.patient_search_identifier(patient)
        if not id_type:
            return error_response(
                "registry_refused",
                "This client has no identifier the Client Registry can search — enter one.",
                fields={"identification_number": ["Enter an identifier to search with."]},
            )
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        try:
            record = registries.search_client(patient.organization_id, id_type, number)
        except registries.RegistryError as exc:
            return error_response(
                "registry_refused",
                exc.message,
                fields={exc.field: [exc.message]} if exc.field else None,
            )
        # The identifier went to DHA: audited on the client (type only, never the number).
        write_event(
            patient.organization_id,
            AuditLogEntry.ACTION_HIE_DISCLOSURE,
            "client_registry.patient",
            patient.id,
            {
                "recipient": "DHA Client Registry",
                "identification_type": id_type,
                "matched": record is not None,
            },
        )
        searched = {"identification_type": id_type, "identification_number": number}
        if not request.data.get("confirm"):
            return Response(
                {
                    "searched": searched,
                    "match": registries.client_summary(record) if record else None,
                }
            )
        if record is None or record.get("id") != request.data.get("cr_id"):
            return error_response(
                "registry_refused",
                "The registry no longer returns that record for this identifier — search again.",
            )
        registries.confirm_client_match(patient, request.user, record)
        return Response(
            {
                "searched": searched,
                "match": registries.client_summary(record),
                "confirmed": True,
                "patient": PatientDetailSerializer(patient, context={"request": request}).data,
            }
        )

    @action(detail=True, methods=["get", "post"], url_path="emergency-contacts")
    def emergency_contacts(self, request, pk=None):
        patient = self.get_object()
        if request.method == "POST":
            serializer = EmergencyContactSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(patient=patient, organization=patient.organization)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        contacts = patient.emergency_contacts.all()
        return Response(EmergencyContactSerializer(contacts, many=True).data)

    @action(detail=True, methods=["get", "post"], url_path="insurance-coverage")
    def insurance_coverage(self, request, pk=None):
        patient = self.get_object()
        if request.method == "POST":
            serializer = InsuranceCoverageSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(patient=patient, organization=patient.organization)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        coverages = patient.insurance_coverages.all()
        return Response(InsuranceCoverageSerializer(coverages, many=True).data)

    @action(detail=True, methods=["post"], url_path="insurance-coverage/verify-sha")
    def verify_sha(self, request, pk=None):
        """
        Stub — real SHA member-verification API call lands in Phase 6
        (docs/08-DHA-SHA-INTEGRATION.md §8.3.1); logged to ShaTransactionLog
        once that's built. For now, marks the coverage row unverified and
        says so rather than faking a positive result.
        """
        patient = self.get_object()
        coverage = patient.insurance_coverages.order_by("-id").first()
        if not coverage:
            return Response(
                {"detail": "No insurance coverage on file."}, status=status.HTTP_404_NOT_FOUND
            )
        return Response(
            {
                "verified": False,
                "detail": "SHA gateway integration is a Phase 6 stub — no live call made.",
                "coverage_id": coverage.id,
            }
        )

    @action(detail=True, methods=["get", "post"])
    def attachments(self, request, pk=None):
        patient = self.get_object()
        if request.method == "POST":
            data = request.data.copy()
            data["patient"] = str(patient.id)
            serializer = AttachmentSerializer(data=data, context={"request": request})
            serializer.is_valid(raise_exception=True)
            serializer.save(organization=patient.organization, uploaded_by=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(
            AttachmentSerializer(
                patient.attachments.all(), many=True, context={"request": request}
            ).data
        )

    @action(detail=True, methods=["get", "post"], url_path="allergy-records")
    def allergy_records(self, request, pk=None):
        patient = self.get_object()
        if request.method == "POST":
            serializer = AllergyRecordSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(patient=patient, organization=patient.organization)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(AllergyRecordSerializer(patient.allergy_records.all(), many=True).data)

    @action(detail=True, methods=["get", "post"])
    def consent(self, request, pk=None):
        """
        docs/09-SECURITY-COMPLIANCE.md §9.5 — explicit, timestamped,
        revocable consent capture with the exact text version shown at
        capture time. POST to grant or revoke (both write a new history
        row rather than mutating one); GET returns the full history.
        """
        patient = self.get_object()
        if request.method == "POST":
            granted = request.data.get("granted")
            decision = request.data.get("decision")
            consent_type = request.data.get("consent_type") or "DATA_SHARING_HIE"
            if decision is not None:
                if decision not in dict(ConsentRecord.DECISION_CHOICES):
                    return Response(
                        {"error": {"code": "INVALID_DECISION", "message": "Unknown decision."}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if consent_type not in dict(ConsentRecord.CONSENT_TYPE_CHOICES):
                    return Response(
                        {"error": {"code": "INVALID_TYPE", "message": "Unknown consent type."}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # `granted` is derived: only an explicit YES is a grant.
                granted = decision == "YES"
            if granted is None:
                return Response(
                    {"error": {"code": "MISSING_FIELDS", "message": "granted is required."}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            from .consent import active_wording

            # The facility's own wording, looked up here — never the browser's copy.
            wording = active_wording(patient.organization_id, consent_type)
            if wording is None:
                return Response(
                    {
                        "error": {
                            "code": "NO_WORDING",
                            "message": "No consent wording is configured for this facility. "
                            "An Org Admin must set it before consent can be recorded.",
                        }
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            record = capture_consent(
                patient,
                request.user,
                granted,
                wording.version,
                wording.text,
                consent_type=consent_type,
                decision=decision,
                purpose=request.data.get("purpose") or "",
                valid_until=request.data.get("valid_until") or None,
            )
            return Response(ConsentRecordSerializer(record).data, status=status.HTTP_201_CREATED)
        return Response(ConsentRecordSerializer(patient.consent_records.all(), many=True).data)


class AppointmentViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """Appointments Calendar — filterable by `from`/`to` (ISO dates) and `status`."""

    serializer_class = AppointmentSerializer

    def get_queryset(self):
        queryset = Appointment.objects.select_related(
            "patient", "provider", "care_plan_activity"
        ).order_by("scheduled_for")
        params = self.request.query_params
        if params.get("from"):
            queryset = queryset.filter(scheduled_for__date__gte=params["from"])
        if params.get("to"):
            queryset = queryset.filter(scheduled_for__date__lte=params["to"])
        if params.get("status"):
            queryset = queryset.filter(status=params["status"])
        if params.get("patient"):
            queryset = queryset.filter(patient_id=params["patient"])
        return queryset

    def perform_create(self, serializer):
        from . import appointment_messages

        appointment = serializer.save(organization=self.request.user.organization)
        appointment_messages.booked(appointment)

    def perform_update(self, serializer):
        from . import appointment_messages

        instance = serializer.instance
        new_scheduled_for = serializer.validated_data.get("scheduled_for")
        if new_scheduled_for and new_scheduled_for != instance.scheduled_for:
            appointment = serializer.save(reminder_sent_at=None)
            appointment_messages.rescheduled(appointment)
        else:
            serializer.save()


class AttachmentViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    Global document manager — mockups/citramac_clinical_workspace.html's
    "Attachments" nav item. Per-patient upload/list continues to also be
    reachable via PatientViewSet.attachments (kept for that existing usage);
    this is the cross-patient view + insights.
    """

    serializer_class = AttachmentSerializer

    def get_queryset(self):
        queryset = Attachment.objects.select_related("patient", "uploaded_by").order_by(
            "-uploaded_at"
        )
        params = self.request.query_params
        if params.get("patient"):
            queryset = queryset.filter(patient_id=params["patient"])
        if params.get("admission"):
            queryset = queryset.filter(admission_id=params["admission"])
        if params.get("category"):
            queryset = queryset.filter(category=params["category"])
        if params.get("status"):
            queryset = queryset.filter(doc_status=params["status"])
        q = params.get("q")
        if q:
            queryset = queryset.filter(
                models.Q(description__icontains=q)
                | models.Q(file__icontains=q)
                | models.Q(patient__first_name__icontains=q)
                | models.Q(patient__last_name__icontains=q)
            )
        return queryset

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization, uploaded_by=self.request.user)

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None):
        """The file in the page (inline). Audited."""
        from . import attachment_access

        return attachment_access.preview(self.get_object())

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        """A copy: Org Admin directly, anyone else once per approval. Audited."""
        from . import attachment_access

        return attachment_access.download(self.get_object(), request.user)

    @action(detail=True, methods=["post"], url_path="download-requests")
    def request_download(self, request, pk=None):
        from . import attachment_access

        attachment = self.get_object()
        attachment_access.request_download(attachment, request.user, request.data.get("reason"))
        return Response(
            AttachmentSerializer(attachment, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=["get"])
    def insights(self, request):
        """Document Insights dashboard — real aggregate counts, no fabricated metrics."""
        queryset = Attachment.objects.all()
        total = queryset.count()
        by_category = {
            row["category"]: row["count"]
            for row in queryset.values("category").annotate(count=models.Count("id"))
        }
        by_status = {
            row["doc_status"]: row["count"]
            for row in queryset.values("doc_status").annotate(count=models.Count("id"))
        }
        recent = queryset.select_related("patient").order_by("-uploaded_at")[:5]
        return Response(
            {
                "total": total,
                "favourites": queryset.filter(is_favorite=True).count(),
                "by_category": by_category,
                "by_status": by_status,
                "recent": AttachmentSerializer(recent, many=True).data,
            }
        )


class ClinicalDashboardSummaryView(APIView):
    """
    Clinical Workspace dashboard — see the second (2026-09) clinical-
    workspace mockup and /home/nick/.claude/plans/drifting-baking-falcon.md
    Phase 2 item 3. Every figure here is a real, directly-derivable count;
    there is no "documentation completeness %" style metric since nothing in
    the data model can honestly compute one yet (same real-vs-stub
    discipline as the SHA/IPRS verification stubs elsewhere — don't
    fabricate a positive-looking number rather than admit the data isn't
    there). `fhir_status` is likewise real: the most recent outbound
    `FhirResourceCache` row for this org, or an honest "not yet configured"
    state — never the mockup's fabricated "4 minutes ago".
    """

    def get(self, request):
        from apps.dha_interop.models import FhirResourceCache
        from apps.ipd_ward.models import Admission, Bed, Ward

        today = timezone.localdate()
        now = timezone.now()
        organization_id = request.user.organization_id

        patients = Patient.objects.filter(archived_at__isnull=True)
        appointments_today = Appointment.objects.filter(scheduled_for__date=today)
        appointments_remaining_today = appointments_today.filter(
            scheduled_for__gte=now, status="SCHEDULED"
        )
        active_admissions = Admission.objects.filter(status="ADMITTED")

        beds = Bed.objects.select_related("ward").all()
        beds_total = beds.count()
        beds_occupied = beds.filter(status="OCCUPIED").count()

        ward_occupancy = []
        for ward in Ward.objects.all().order_by("name"):
            ward_beds = [b for b in beds if b.ward_id == ward.id]
            if not ward_beds:
                continue
            ward_occupancy.append(
                {
                    "ward": ward.name,
                    "occupied": sum(1 for b in ward_beds if b.status == "OCCUPIED"),
                    "total": len(ward_beds),
                }
            )

        last_transmission = (
            FhirResourceCache.objects.filter(organization_id=organization_id, direction="OUTBOUND")
            .order_by("-created_at")
            .first()
        )
        fhir_status = (
            {
                "configured": True,
                "status": last_transmission.status,
                "resource_type": last_transmission.resource_type,
                "last_transmitted_at": last_transmission.created_at.isoformat(),
            }
            if last_transmission
            else {
                "configured": False,
                "status": None,
                "resource_type": None,
                "last_transmitted_at": None,
            }
        )

        recent_patients = patients.order_by("-registered_at")[:5]
        recent_appointments = appointments_today.select_related("patient").order_by(
            "scheduled_for"
        )[:5]

        return Response(
            {
                "registered_clients": patients.count(),
                "appointments_today": appointments_today.count(),
                "appointments_remaining_today": appointments_remaining_today.count(),
                "active_admissions": active_admissions.count(),
                "beds_occupied": beds_occupied,
                "beds_total": beds_total,
                "ward_occupancy": ward_occupancy,
                "attachments_total": Attachment.objects.count(),
                "fhir_status": fhir_status,
                "recent_patients": PatientListSerializer(recent_patients, many=True).data,
                "recent_appointments": AppointmentSerializer(recent_appointments, many=True).data,
            }
        )


class ErasureRequestViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    Right-to-Erasure workflow — docs/09-SECURITY-COMPLIANCE.md §9.5.
    Distinct from routine soft-delete: requires Org Admin + compliance
    officer (Auditor role) sign-off, and `execute` enforces the statutory
    retention check before anonymizing the patient.
    """

    serializer_class = ErasureRequestSerializer

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        from apps.accounts.access import has_permission

        user = request.user
        if not (
            _is_org_admin(user)
            or _is_compliance_officer(user)
            or has_permission(user, "records.registration")
            or has_permission(user, "clinical.care.record")
        ):
            raise PermissionDenied(
                "You don't have access to this part of the system. Ask your Org Admin."
            )

    def get_queryset(self):
        return ErasureRequest.objects.select_related("patient").order_by("-created_at")

    OPEN_STATUSES = (ErasureRequest.STATUS_PENDING, ErasureRequest.STATUS_RETENTION_CONFLICT)

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization, requested_by=self.request.user)

    def perform_update(self, serializer):
        # The patient is fixed when the request is made, and nothing changes
        # once anyone has signed it off: an approval must cover exactly what
        # will be erased.
        request_ = serializer.instance
        if "patient" in serializer.validated_data and (
            serializer.validated_data["patient"].pk != request_.patient_id
        ):
            raise ValidationError({"patient": "The client on an erasure request can't be changed."})
        if (
            request_.status != ErasureRequest.STATUS_PENDING
            or request_.org_admin_approved_by_id
            or request_.compliance_officer_approved_by_id
        ):
            raise ValidationError(
                {"detail": "This request has been signed off or decided and can't be changed."}
            )
        serializer.save()

    def _open_request(self):
        erasure_request = self.get_object()
        if erasure_request.status not in self.OPEN_STATUSES:
            raise ValidationError({"detail": "This request has already been decided."})
        return erasure_request

    @action(detail=True, methods=["post"], url_path="approve-org-admin")
    def approve_org_admin(self, request, pk=None):
        if not _is_org_admin(request.user):
            return Response(
                {"error": {"code": "FORBIDDEN", "message": "Requires the Org Admin role."}},
                status=status.HTTP_403_FORBIDDEN,
            )
        erasure_request = self._open_request()
        if erasure_request.compliance_officer_approved_by_id == request.user.id:
            raise PermissionDenied("The two sign-offs must be given by two different people.")
        erasure_request.org_admin_approved_by = request.user
        erasure_request.org_admin_approved_at = timezone.now()
        erasure_request.save(update_fields=["org_admin_approved_by", "org_admin_approved_at"])
        return Response(ErasureRequestSerializer(erasure_request).data)

    @action(detail=True, methods=["post"], url_path="approve-compliance")
    def approve_compliance(self, request, pk=None):
        if not _is_compliance_officer(request.user):
            return Response(
                {
                    "error": {
                        "code": "FORBIDDEN",
                        "message": "Requires the Auditor/compliance role.",
                    }
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        erasure_request = self._open_request()
        if erasure_request.org_admin_approved_by_id == request.user.id:
            raise PermissionDenied("The two sign-offs must be given by two different people.")
        erasure_request.compliance_officer_approved_by = request.user
        erasure_request.compliance_officer_approved_at = timezone.now()
        erasure_request.save(
            update_fields=["compliance_officer_approved_by", "compliance_officer_approved_at"]
        )
        return Response(ErasureRequestSerializer(erasure_request).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        if not (_is_org_admin(request.user) or _is_compliance_officer(request.user)):
            return Response(
                {"error": {"code": "FORBIDDEN", "message": "Requires Org Admin or Auditor."}},
                status=status.HTTP_403_FORBIDDEN,
            )
        erasure_request = self._open_request()
        erasure_request.status = ErasureRequest.STATUS_REJECTED
        erasure_request.rejection_reason = request.data.get("rejection_reason", "")
        erasure_request.save(update_fields=["status", "rejection_reason"])
        return Response(ErasureRequestSerializer(erasure_request).data)

    @action(detail=True, methods=["post"])
    def execute(self, request, pk=None):
        if not (_is_org_admin(request.user) or _is_compliance_officer(request.user)):
            return Response(
                {"error": {"code": "FORBIDDEN", "message": "Requires Org Admin or Auditor."}},
                status=status.HTTP_403_FORBIDDEN,
            )
        erasure_request = self._open_request()
        if not erasure_request.is_fully_approved:
            return Response(
                {
                    "error": {
                        "code": "APPROVALS_INCOMPLETE",
                        "message": "Both Org Admin and compliance officer sign-off are required.",
                    }
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        override = bool(request.data.get("override_retention_conflict", False))
        if override and not _is_compliance_officer(request.user):
            return Response(
                {
                    "error": {
                        "code": "FORBIDDEN",
                        "message": "Only the compliance officer may override a retention conflict.",
                    }
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        erasure_request = execute_erasure(erasure_request, override_retention_conflict=override)
        return Response(ErasureRequestSerializer(erasure_request).data)


def caseload_patients(user):
    """The clients on this user's caseload: they are the registered doctor, the
    care coordinator on the open episode, hold an active care-team membership, or
    are the consultant on the current admission.
    Archived clients are left out. The one definition of "my clients" — the
    caseload page and the dashboard's "My work" both use it."""
    from apps.care_pathway.models import EpisodeOfCare
    from apps.ipd_ward.models import Admission
    from apps.mhp_program.models import CareTeamMembership

    care_team = CareTeamMembership.objects.filter(user=user, ended_at__isnull=True).values(
        "patient_id"
    )
    coordinator = EpisodeOfCare.objects.filter(
        care_manager=user, status__in=EpisodeOfCare.OPEN_STATUSES
    ).values("patient_id")
    consultant = Admission.objects.filter(
        consultant=user, status__in=("ADMITTED", "TRANSFERRED")
    ).values("patient_id")
    return (
        Patient.objects.filter(archived_at__isnull=True)
        .filter(
            models.Q(doctor=user)
            | models.Q(id__in=care_team)
            | models.Q(id__in=coordinator)
            | models.Q(id__in=consultant)
        )
        .distinct()
    )


class CaseloadView(APIView):
    """
    "My Caseload" — docs/15-CLINICAL-WORKSPACE-V3.md §1.12 / mapping M9 (a
    read view over stored data). A client is on the signed-in user's caseload
    when the user is their registered doctor, holds a care-team membership for
    them, or is the consultant on their current admission. Archived clients
    are left out. `priority` is the latest signed triage priority, or "" when
    the client has not been triaged.
    """

    def get(self, request):
        from apps.clinical_encounter.models import DiagnosisCode
        from apps.ipd_ward.models import Admission

        user = request.user
        current_admission_statuses = ("ADMITTED", "TRANSFERRED")
        patients = list(caseload_patients(user).order_by("last_name", "first_name"))
        patient_ids = [p.id for p in patients]

        admissions = {}
        for admission in (
            Admission.objects.filter(
                patient_id__in=patient_ids, status__in=current_admission_statuses
            )
            .select_related("bed__ward")
            .order_by("admitted_at")
        ):
            admissions[admission.patient_id] = admission

        diagnoses = {}
        for diagnosis in (
            DiagnosisCode.objects.filter(encounter__patient_id__in=patient_ids, status="ACTIVE")
            .select_related("icd11_code", "encounter")
            .order_by("is_primary", "noted_at")
        ):
            # Ordered so the primary, most recent active diagnosis is written last and wins.
            diagnoses[diagnosis.encounter.patient_id] = diagnosis

        # Latest signed triage priority per client (care_pathway, doc 15 §1.12).
        from apps.care_pathway.models import TriageEncounter

        priorities = {}
        for patient_id, priority in (
            TriageEncounter.objects.filter(patient_id__in=patient_ids, triage_version__gt=0)
            .order_by("last_triaged_at")
            .values_list("patient_id", "priority")
        ):
            priorities[patient_id] = priority

        next_appointments = {}
        for appointment in Appointment.objects.filter(
            patient_id__in=patient_ids,
            scheduled_for__gte=timezone.now(),
            status="SCHEDULED",
        ).order_by("-scheduled_for"):
            # Descending so the earliest upcoming appointment is written last and wins.
            next_appointments[appointment.patient_id] = appointment

        rows = []
        for patient in patients:
            admission = admissions.get(patient.id)
            diagnosis = diagnoses.get(patient.id)
            appointment = next_appointments.get(patient.id)
            rows.append(
                {
                    "id": str(patient.id),
                    "name": patient.get_full_name(),
                    "citramac_number": patient.citramac_number,
                    "uhid_number": patient.uhid_number,
                    "care_setting": "INPATIENT" if admission else "OUTPATIENT",
                    "ward": admission.bed.ward.name if admission else None,
                    "bed": admission.bed.bed_number if admission else None,
                    "status": admission.get_status_display() if admission else "Active",
                    "priority": priorities.get(patient.id, ""),
                    "diagnosis": (
                        {
                            "code": diagnosis.shown_code,
                            "description": diagnosis.shown_label,
                        }
                        if diagnosis
                        else None
                    ),
                    "next_appointment": (
                        {
                            "scheduled_for": appointment.scheduled_for.isoformat(),
                            "appointment_type": appointment.appointment_type,
                        }
                        if appointment
                        else None
                    ),
                }
            )
        return Response({"results": rows})


class AttachmentDownloadRequestListView(APIView):
    """GET attachment-download-requests/?status=PENDING — the Org Admin's queue."""

    def get(self, request):
        from apps.accounts.access import is_org_admin

        from .models import AttachmentDownloadRequest

        if not is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin reviews download requests.")
        rows = AttachmentDownloadRequest.objects.select_related(
            "attachment__patient", "requested_by", "decided_by"
        )
        wanted = request.query_params.get("status")
        if wanted:
            rows = rows.filter(status=wanted)
        from .attachment_access import display_name

        return Response(
            {
                "results": [
                    {
                        "id": str(r.pk),
                        "attachment": str(r.attachment_id),
                        "document": display_name(r.attachment),
                        "patient_id": str(r.attachment.patient_id),
                        "patient_name": r.attachment.patient.get_full_name(),
                        "requested_by": r.requested_by.get_full_name() or r.requested_by.email,
                        "requested_by_id": str(r.requested_by_id),
                        "requested_at": r.requested_at.isoformat(),
                        "reason": r.reason,
                        "status": r.status,
                        "decided_by": (
                            (r.decided_by.get_full_name() or r.decided_by.email)
                            if r.decided_by_id
                            else ""
                        ),
                        "decided_at": r.decided_at.isoformat() if r.decided_at else None,
                        "decision_reason": r.decision_reason,
                        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                        "used_at": r.used_at.isoformat() if r.used_at else None,
                    }
                    for r in rows[:200]
                ]
            }
        )


class AttachmentDownloadDecisionView(APIView):
    """POST attachment-download-requests/<id>/decide/ {decision, reason} — Org Admin."""

    def post(self, request, pk):
        from django.shortcuts import get_object_or_404

        from . import attachment_access
        from .models import AttachmentDownloadRequest

        req = get_object_or_404(AttachmentDownloadRequest, pk=pk)
        attachment_access.decide(
            req, request.user, request.data.get("decision"), request.data.get("reason", "")
        )
        return Response({"id": str(req.pk), "status": "ok"})
