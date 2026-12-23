from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import _has_org_admin_role
from apps.care_pathway import pricing
from apps.retention.mixins import NoHardDeleteMixin
from apps.sysadmin_audit.audit import log_view
from apps.sysadmin_audit.mixins import AuditedReadMixin

from . import accommodation
from .models import (
    AccommodationType,
    Admission,
    Bed,
    MedicationAdministration,
    NursingNote,
    Room,
    Ward,
)
from .serializers import (
    AdmissionSerializer,
    BedSerializer,
    MedicationAdministrationSerializer,
    NursingNoteSerializer,
    RoomSerializer,
    WardSerializer,
)


def _require_org_admin_for_layout_change(request, changed_fields, what):
    """Renaming a ward or bed, or moving a bed, is facility administration —
    the Org Admin's (apps.accounts.catalogue). Every save is audited with its
    before/after values by apps.sysadmin_audit's signals."""
    if changed_fields and not _has_org_admin_role(request.user):
        raise PermissionDenied(
            f"Only an Org Admin can change {what} details.", code="org_admin_required"
        )


class WardViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = WardSerializer

    def perform_update(self, serializer):
        _require_org_admin_for_layout_change(
            self.request, set(serializer.validated_data) & {"name", "ward_type", "branch"}, "ward"
        )
        serializer.save()

    def get_queryset(self):
        # Not `queryset = Ward.objects.all()` as a class attribute — that
        # would bind the tenant-scoped manager's filter at import time
        # (before any request context exists), returning nothing forever.
        from django.db.models import Count

        queryset = Ward.objects.annotate(bed_count=Count("beds", distinct=True)).order_by("name")
        branch = self.request.query_params.get("branch")
        if branch:
            queryset = queryset.filter(branch_id=branch)
        return queryset

    def perform_create(self, serializer):
        _require_org_admin_for_layout_change(self.request, {"ward"}, "ward")
        serializer.save(organization=self.request.user.organization)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Ward & Bed Management screen's legend counts (vacant/occupied/
        reserved/maintenance) and per-ward totals, in one call."""
        from django.db.models import Count

        branch = request.query_params.get("branch")
        beds = Bed.objects.all()
        if branch:
            beds = beds.filter(ward__branch_id=branch)
        by_status = {
            row["status"]: row["count"] for row in beds.values("status").annotate(count=Count("id"))
        }
        wards = self.get_queryset()
        return Response(
            {
                "beds_by_status": {
                    status: by_status.get(status, 0) for status, _ in Bed.STATUS_CHOICES
                },
                "wards": WardSerializer(wards, many=True).data,
            }
        )


class BedViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = BedSerializer

    def perform_update(self, serializer):
        # Status (vacant / reserved / maintenance) stays with ward staff, as
        # before; the bed's number, ward, room and accommodation type (its
        # price) are Org Admin changes.
        _require_org_admin_for_layout_change(
            self.request,
            set(serializer.validated_data) & {"bed_number", "ward", "room", "accommodation_type"},
            "bed",
        )
        serializer.save()

    def get_queryset(self):
        queryset = (
            Bed.objects.select_related(
                "ward",
                "room",
                "accommodation_type__billing_service",
                "room__accommodation_type__billing_service",
            )
            .prefetch_related("admissions__patient")
            .order_by("ward__name", "bed_number")
        )
        ward = self.request.query_params.get("ward")
        if ward:
            queryset = queryset.filter(ward_id=ward)
        return queryset

    def perform_create(self, serializer):
        _require_org_admin_for_layout_change(self.request, {"bed"}, "bed")
        serializer.save(organization=self.request.user.organization)


class RoomViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    """Rooms in a ward (Org Admin layout). Never deleted: a room with beds keeps
    them; an empty one can simply be left unused."""

    serializer_class = RoomSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        queryset = Room.objects.select_related(
            "ward", "accommodation_type__billing_service"
        ).order_by("ward__name", "name")
        ward = self.request.query_params.get("ward")
        if ward:
            queryset = queryset.filter(ward_id=ward)
        return queryset

    def perform_create(self, serializer):
        _require_org_admin_for_layout_change(self.request, {"room"}, "room")
        serializer.save(organization=self.request.user.organization)

    def perform_update(self, serializer):
        _require_org_admin_for_layout_change(self.request, set(serializer.validated_data), "room")
        serializer.save()


class AccommodationTypeViewSet(viewsets.ViewSet):
    """GET / POST ipd/accommodation-types/, PATCH …/<id>/ {name?, active?, room_class?}.
    Listing is open to staff (the admission screen shows each bed's price);
    changes are Org Admin only and audited by the write-audit signals."""

    def list(self, request):
        accommodation.seed_types(request.user.organization_id)
        return Response({"results": [accommodation.type_row(k) for k in accommodation.types()]})

    def create(self, request):
        kind = accommodation.add_type(request.user, request.data.get("name"))
        return Response(accommodation.type_row(kind), status=201)

    def partial_update(self, request, pk=None):
        kind = AccommodationType.objects.filter(pk=pk).first() if _is_uuid(pk) else None
        if kind is None:
            from django.http import Http404

            raise Http404
        kind = accommodation.change_type(request.user, kind, request.data)
        return Response(accommodation.type_row(kind))


class AdmissionViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    ADT — docs/07-CLINICAL-MODULES-SPEC.md §7.7. `admission_type` distinguishes
    voluntary (client-consented) from involuntary (Mental Health Act Cap. 248
    legal order) inpatient admission — mockups/citramac_clinical_workspace.html.
    """

    serializer_class = AdmissionSerializer

    def get_queryset(self):
        queryset = Admission.objects.select_related(
            "patient", "bed", "bed__ward", "encounter"
        ).order_by("-admitted_at")
        params = self.request.query_params
        if params.get("admission_type"):
            queryset = queryset.filter(admission_type=params["admission_type"])
        if params.get("status"):
            queryset = queryset.filter(status=params["status"])
        if params.get("patient"):
            queryset = queryset.filter(patient_id=params["patient"])
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        from apps.care_pathway.models import BillingService, ChargeItem
        from apps.care_pathway.services import get_or_open_episode
        from apps.clinical_encounter.models import Encounter

        patient = serializer.validated_data["patient"]
        user = self.request.user
        _take_bed(serializer.validated_data.get("bed"))
        if Admission.objects.filter(
            patient=patient, status__in=("ADMITTED", "TRANSFERRED")
        ).exists():
            raise ValidationError({"patient": "This client is already admitted."})
        # The admission is an Encounter (class IMP) inside the client's
        # EpisodeOfCare — guide.md §4, docs/15-CLINICAL-WORKSPACE-V3.md §1.10.
        episode = get_or_open_episode(patient, user)
        # Rule 8 (2026-11-27): admission is decided on the care plan, with
        # emergency / involuntary / admitting-officer exceptions (admission_gate).
        from apps.care_pathway import admission_gate

        bypassed = admission_gate.check(
            user,
            patient,
            episode,
            serializer.validated_data.get("admission_type") or "VOLUNTARY",
            serializer.validated_data.get("priority") or "ROUTINE",
            self.request.data.get("plan_override_reason", ""),
            serializer.validated_data.get("clinical_priority") or "",
        )
        if bypassed:
            admission_gate.add_to_plan(user, patient, episode)
        admitted_at = serializer.validated_data.get("admitted_at") or timezone.now()
        encounter = serializer.validated_data.get("encounter") or Encounter.objects.create(
            organization=user.organization,
            patient=patient,
            episode=episode,
            opened_by=user,
            encounter_type="INPATIENT",
            status="IN_PROGRESS",
            opened_at=admitted_at,
        )
        admission = serializer.save(
            organization=user.organization,
            admitted_by=user,
            episode=episode,
            encounter=encounter,
        )
        admission.bed.status = "OCCUPIED"
        admission.bed.save(update_fields=["status"])
        # Bed-days are counted from here (accommodation.charge_nights).
        accommodation.open_stay(admission, admission.bed, admission.admitted_at)
        if episode.status in ("planned", "waitlist"):
            episode.transition("active", user=user, at=admitted_at)
        # The admission is a documented delivered service; priced from the
        # facility tariff, or recorded unpriced when no rate is configured.
        service = BillingService.objects.filter(name="Admission", active=True).first()
        if service:
            ChargeItem.objects.create(
                organization=user.organization,
                patient=patient,
                episode=episode,
                quantity=1,
                **pricing.charge_fields(service, patient),
                delivered_at=admitted_at,
                created_by=user,
            )
        # Meeting 2026-12-18: a same-day inpatient admission waives the assessment fee.
        from apps.care_pathway import entry_fees

        entry_fees.waive_assessment_for_admission(patient, user, admitted_at)

    @action(detail=False, methods=["get"], url_path="eligible-patients")
    def eligible_patients(self, request):
        """
        Inpatient-category clients without a currently active admission —
        the pool a new Voluntary/Involuntary Admission can be started against
        (mockup's "Voluntary/Involuntary Admissions" records screen).
        """
        from apps.client_registry.models import Patient
        from apps.client_registry.serializers import PatientListSerializer

        admitted_patient_ids = Admission.objects.filter(
            status__in=("ADMITTED", "TRANSFERRED")
        ).values_list("patient_id", flat=True)
        # An archived record can't be admitted into until it is restored.
        patients = Patient.objects.filter(archived_at__isnull=True).exclude(
            id__in=admitted_patient_ids
        )
        # `?all=true` — the v3 admission form (docs/15 §1.10) admits any
        # registered client; the older screen keeps the Inpatient-category pool.
        if request.query_params.get("all") != "true":
            patients = patients.filter(patient_category="INPATIENT")
        return Response(PatientListSerializer(patients, many=True).data)

    @action(detail=True, methods=["get"])
    def fhir(self, request, pk=None):
        """FHIR Bundle (Encounter + Consent/RiskAssessment) for this admission."""
        from apps.accounts.access import has_permission
        from apps.dha_interop.fhir_mapper import build_admission_bundle

        admission = self.get_object()
        log_view(admission)
        include_review = has_permission(request.user, "clinical.care.record") and has_permission(
            request.user, "clinical.cosign"
        )
        bundle = build_admission_bundle(admission, include_psychiatric_review=include_review)
        if include_review:
            from apps.care_pathway.models import CareTask
            from apps.care_pathway.psychiatric_review_request import FOCUS

            for task in CareTask.objects.filter(
                focus_type=FOCUS, encounter_id=admission.encounter_id
            ):
                log_view(task)
        return Response(bundle)

    @action(
        detail=True,
        methods=["get", "post"],
        url_path="psychiatric-review",
        url_name="psychiatric-review",
    )
    def psychiatric_review_request(self, request, pk=None):
        from apps.care_pathway import psychiatric_review_request
        from apps.care_pathway.access import require

        require(request.user)
        admission = self.get_object()
        log_view(admission)
        if request.method == "GET":
            task = psychiatric_review_request.latest_for_admission(admission)
            if task:
                log_view(task)
                return Response(psychiatric_review_request.row(task))
            return Response(None)

        task, created = psychiatric_review_request.request(admission, request.user)
        return Response(
            psychiatric_review_request.row(task),
            status=201 if created else 200,
        )

    @action(detail=True, methods=["post"])
    def discharge(self, request, pk=None):
        """Retired. A discharge is a signed, versioned clinical record, recorded in
        Discharge planning (`POST /care/admissions/<id>/discharge/sign/`) — never as
        free text copied onto the admission, which could be overwritten later."""
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {
                "detail": "Discharge is recorded in Discharge planning, where it is signed "
                "and kept as a versioned record. Open Discharge planning for this client."
            }
        )

    def perform_update(self, serializer):
        # A bed changes only by transfer, which frees the old bed and checks
        # the new one is free.
        from apps.care_pathway.access import require

        require(self.request.user)
        bed = serializer.validated_data.get("bed")
        if bed is not None and bed.pk != serializer.instance.bed_id:
            raise ValidationError({"bed": "Move the client with a transfer."})
        # The admission time opens the first bed stay, from which bed-nights
        # are counted and charged (2026-11-24): it is set when admitting only.
        admitted_at = serializer.validated_data.get("admitted_at")
        if admitted_at is not None and admitted_at != serializer.instance.admitted_at:
            raise ValidationError({"admitted_at": "The admission time can't be changed."})
        serializer.save()

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def transfer(self, request, pk=None):
        admission = self.get_object()
        if admission.status not in ("ADMITTED", "TRANSFERRED"):
            raise ValidationError({"detail": "Only a current admission can be transferred."})
        new_bed = (
            Bed.objects.filter(pk=request.data.get("bed")).first()
            if _is_uuid(request.data.get("bed"))
            else None
        )
        if new_bed is None:
            raise ValidationError({"bed": "Choose the bed to move to."})
        if new_bed.pk == admission.bed_id:
            raise ValidationError({"bed": "The client is already in this bed."})
        _take_bed(new_bed)
        now = timezone.now()
        accommodation.close_stay(admission, now)
        accommodation.open_stay(admission, new_bed, now)
        old_bed = admission.bed
        admission.bed = new_bed
        admission.status = "TRANSFERRED"
        admission.save(update_fields=["bed", "status"])
        old_bed.status = "AVAILABLE"
        old_bed.save(update_fields=["status"])
        new_bed.status = "OCCUPIED"
        new_bed.save(update_fields=["status"])
        return Response(AdmissionSerializer(admission).data)


def _is_uuid(value):
    import uuid

    try:
        uuid.UUID(str(value))
    except (TypeError, ValueError):
        return False
    return True


def _take_bed(bed):
    """Lock the bed and make sure nobody else is in it before it is given."""
    if bed is None:
        return
    locked = Bed.objects.select_for_update().get(pk=bed.pk)
    if locked.status != "AVAILABLE":
        raise ValidationError(
            {"bed": f"Bed {locked.bed_number} is {locked.get_status_display().lower()}."}
        )


class MedicationAdministrationViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = MedicationAdministrationSerializer
    # A recorded dose is never edited in place: status, who gave it and when
    # are set only by `administer` (the same checks as the client record's MAR).
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        queryset = MedicationAdministration.objects.select_related("admission").order_by(
            "scheduled_time"
        )
        admission = self.request.query_params.get("admission")
        if admission:
            queryset = queryset.filter(admission_id=admission)
        return queryset

    def perform_create(self, serializer):
        from apps.care_pathway.access import require
        from apps.care_pathway.interventions import open_slot_times

        require(self.request.user)
        item = serializer.validated_data.get("prescription_item")
        if item is None:
            # A dose with no order has no checks behind it (allergy, status,
            # confirmation, timing): every dose is charted against an order
            # (audit 2026-12-19).
            raise ValidationError(
                {"prescription_item": "Choose the order this dose is given under."}
            )
        with transaction.atomic():
            # Locked so a double click can't create the same dose time twice.
            item = type(item).objects.select_for_update().get(pk=item.pk)
            # No dose rows for an order that is stopped, held or ended — the
            # same check as recording a dose (administer_order).
            from apps.care_pathway.medication_orders import require_active

            require_active(item, "charted")
            when = serializer.validated_data.get("scheduled_time")
            slots = open_slot_times(item)
            if slots and when not in slots:
                raise ValidationError(
                    {"scheduled_time": "This is not one of the order's dose times."}
                )
            if (
                not item.is_prn
                and MedicationAdministration.objects.filter(
                    prescription_item=item,
                    admission=serializer.validated_data["admission"],
                    scheduled_time=when,
                ).exists()
            ):
                raise ValidationError({"scheduled_time": "This dose time is already on the MAR."})
            serializer.save(organization=self.request.user.organization)

    @action(detail=True, methods=["post"])
    def administer(self, request, pk=None):
        """Digital MAR checklist confirmation — docs/07-CLINICAL-MODULES-SPEC.md §7.7."""
        from apps.care_pathway.access import require
        from apps.care_pathway.interventions import record_administration

        require(request.user)
        entry = self.get_object()
        # The same rules as the client record's MAR (care_pathway.interventions):
        # one recording per dose, a reason to decline or withhold, a witness for
        # a controlled drug, an indication and the 24 h limit for PRN.
        entry = record_administration(
            entry,
            request.user,
            request.data.get("status", "ADMINISTERED"),
            notes=request.data.get("notes", ""),
            indication=request.data.get("prn_indication", ""),
            witness=request.data.get("witness") or "",
            override_reason=request.data.get("override_reason", ""),
            allergy_override_reason=request.data.get("allergy_override_reason", ""),
            early_reason=request.data.get("early_reason", ""),
        )
        return Response(MedicationAdministrationSerializer(entry).data)


class NursingNoteViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = NursingNoteSerializer
    # A shift note stands as written: added, never edited in place.
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        queryset = NursingNote.objects.select_related("admission").order_by("-recorded_at")
        admission = self.request.query_params.get("admission")
        if admission:
            queryset = queryset.filter(admission_id=admission)
        return queryset

    def perform_create(self, serializer):
        from apps.care_pathway.access import require

        require(self.request.user)
        serializer.save(organization=self.request.user.organization, author=self.request.user)


class AdmissionHandoversView(APIView):
    """GET / POST ipd/admissions/<id>/handovers/ — the client's shift handovers,
    and signing a new one (apps.ipd_ward.handover)."""

    def get(self, request, admission_id):
        from . import handover, ward_day

        admission = handover.admission_for(request.user, admission_id)
        log_view(admission)
        return Response(
            {
                "results": [
                    handover.row(h, request.user) for h in handover.for_admission(admission)
                ],
                "receivers": handover.receivers(admission),
                "shifts": [{"code": c, "display": d} for c, d in NursingNote.SHIFT_CHOICES],
                # The nurse assigned to the next shift, offered as the receiver.
                "default_incoming": {
                    code: ward_day.default_receiver(admission, ward_day.parse_day(None), code)
                    for code, _ in NursingNote.SHIFT_CHOICES
                },
            }
        )

    def post(self, request, admission_id):
        from . import handover

        admission = handover.admission_for(request.user, admission_id)
        h = handover.sign(request.user, admission, request.data)
        return Response(handover.row(h, request.user), status=201)


class HandoverAcknowledgeView(APIView):
    """POST ipd/handovers/<id>/acknowledge/ — the incoming nurse acknowledges."""

    def post(self, request, pk):
        from . import handover

        h = handover.acknowledge(request.user, pk, request.data.get("note"))
        return Response(handover.row(h, request.user))


class AdmissionTodayView(APIView):
    """GET ipd/admissions/<id>/today/ — the client's day (read-time)."""

    def get(self, request, admission_id):
        from . import handover

        admission = handover.admission_for(request.user, admission_id)
        log_view(admission)
        return Response(handover.today(admission, request.user))


class AdmissionShiftNurseView(APIView):
    """GET / POST ipd/admissions/<id>/shift-nurse/ — the nurse responsible on a
    shift (ward_day.assign_nurse). GET lists the current assignments and staff."""

    def get(self, request, admission_id):
        from . import handover, ward_day

        admission = handover.admission_for(request.user, admission_id)
        return Response(
            {
                "results": [
                    ward_day.assignment_row(a) for a in ward_day.current_assignments(admission)
                ],
                "staff": ward_day.staff(admission),
            }
        )

    def post(self, request, admission_id):
        from . import handover, ward_day

        admission = handover.admission_for(request.user, admission_id)
        row = ward_day.assign_nurse(request.user, admission, request.data)
        return Response(ward_day.assignment_row(row), status=201)


class AdmissionWardActivitiesView(APIView):
    """GET / POST ipd/admissions/<id>/activities/?date=YYYY-MM-DD — scheduled
    ward activities for a day, and scheduling one."""

    def get(self, request, admission_id):
        from apps.care_pathway.services import concept_labels

        from . import handover, ward_day

        admission = handover.admission_for(request.user, admission_id)
        labels = concept_labels()
        day = ward_day.parse_day(request.query_params.get("date"))
        return Response(
            {
                "date": day,
                "results": [
                    ward_day.activity_row(a, request.user, labels)
                    for a in ward_day.day_activities(admission, day)
                ],
                "staff": ward_day.staff(admission),
            }
        )

    def post(self, request, admission_id):
        from apps.care_pathway.services import concept_labels

        from . import handover, ward_day

        admission = handover.admission_for(request.user, admission_id)
        row = ward_day.schedule(request.user, admission, request.data)
        return Response(ward_day.activity_row(row, request.user, concept_labels()), status=201)


class WardActivityStatusView(APIView):
    """POST ipd/activities/<id>/status/ {status: DONE | NOT_DONE | CANCELLED, reason}."""

    def post(self, request, pk):
        from apps.care_pathway.services import concept_labels

        from . import ward_day

        row = ward_day.set_status(
            request.user, pk, request.data.get("status"), request.data.get("reason")
        )
        return Response(ward_day.activity_row(row, request.user, concept_labels()))
