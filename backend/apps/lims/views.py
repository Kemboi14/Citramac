from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.accounts.access import has_permission
from apps.billing.gate import BillingNotCleared, payment_required, require_clearance
from apps.retention.mixins import NoHardDeleteMixin
from apps.sysadmin_audit.mixins import AuditedReadMixin

from . import workflow
from .models import LabOrder, LabResult, LabSpecimen
from .permissions import can_see_unvalidated_results
from .serializers import LabOrderSerializer, LabResultSerializer, LabSpecimenSerializer


def _require_lab_or_clinical(user):
    """Ordering, collecting and recording are clinical or laboratory work."""
    from apps.care_pathway.access import CARE, require

    require(user, (CARE, "laboratory.results.validate"))


class LabOrderViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    docs/10-API-SPECIFICATION.md §10.6 — Module 4. Ordering a test is never
    blocked by payment (owner decision 2026-11-30); the sample is collected only
    once the order is cleared (LabSpecimenViewSet, apps.billing.gate).
    """

    serializer_class = LabOrderSerializer

    def get_queryset(self):
        # Orders and results are read by lab or clinical staff only (review 2026-12-03).
        _require_lab_or_clinical(self.request.user)
        return LabOrder.objects.select_related("encounter", "loinc_code").order_by("-ordered_at")

    def create(self, request, *args, **kwargs):
        _require_lab_or_clinical(request.user)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(organization=request.user.organization, ordered_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        _require_lab_or_clinical(self.request.user)
        if serializer.instance.status == "CANCELLED":
            raise ValidationError({"detail": "This order was cancelled."})
        # Who the order is for and which test it is are fixed once it is placed:
        # changing either would move its specimens and results with it
        # (review 2026-12-03). A wrong order is cancelled and placed again.
        for field in ("encounter", "loinc_code"):
            if field in serializer.validated_data and serializer.validated_data[field] != getattr(
                serializer.instance, field
            ):
                raise ValidationError(
                    {
                        field: "This can't change once the order is placed. Cancel it and order again."
                    }
                )
        serializer.save()

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """POST {reason} — cancel an order that has no result (ServiceRequest revoked)."""
        _require_lab_or_clinical(request.user)
        order, invoiced = workflow.cancel_order(
            self.get_object(), request.user, request.data.get("reason")
        )
        data = LabOrderSerializer(order).data
        data["charge_invoiced"] = invoiced
        return Response(data)


class LabSpecimenViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = LabSpecimenSerializer

    def get_queryset(self):
        _require_lab_or_clinical(self.request.user)
        return LabSpecimen.objects.select_related("lab_order").order_by("-collected_at")

    def create(self, request, *args, **kwargs):
        # The sample is collected only once the order's payment is cleared.
        _require_lab_or_clinical(request.user)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lab_order = serializer.validated_data["lab_order"]
        workflow.require_open_for_collection(lab_order)
        try:
            clearance = require_clearance(lab_order=lab_order)
        except BillingNotCleared as exc:
            return payment_required(exc)
        with transaction.atomic():
            self.perform_create(serializer)
            # A cleared order is charged at its linked tariff line on collection.
            from apps.billing.order_payments import charge_collection

            charge_collection(request.user, lab_order, clearance)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        _require_lab_or_clinical(self.request.user)
        specimen = serializer.save(
            organization=self.request.user.organization, collected_by=self.request.user
        )
        specimen.lab_order.status = "SPECIMEN_COLLECTED"
        specimen.lab_order.save(update_fields=["status"])

    def perform_update(self, serializer):
        _require_lab_or_clinical(self.request.user)
        order = serializer.validated_data.get("lab_order")
        if order is not None and order.pk != serializer.instance.lab_order_id:
            raise ValidationError({"lab_order": "A specimen can't be moved to another order."})
        if serializer.instance.rejected_at:
            raise ValidationError({"detail": "A rejected sample can't be changed."})
        serializer.save()

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """POST {reason, note?} — the sample can't be used (Specimen unsatisfactory)."""
        _require_lab_or_clinical(request.user)
        specimen = workflow.reject_specimen(
            self.get_object(),
            request.user,
            request.data.get("reason"),
            request.data.get("note") or "",
        )
        return Response(LabSpecimenSerializer(specimen).data)


class LabResultViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    QC gate — docs/07-CLINICAL-MODULES-SPEC.md §7.4: unvalidated results are
    excluded from the queryset entirely for anyone who isn't lab staff/an
    auditor/superuser. Once a senior lab scientist validates a result, it
    becomes visible to ordering clinicians like any other clinical result —
    the gate is about *when* it's visible, not *who* may ever see it.
    """

    serializer_class = LabResultSerializer

    def get_queryset(self):
        _require_lab_or_clinical(self.request.user)
        queryset = LabResult.objects.select_related("lab_order").order_by("-recorded_at")
        if not can_see_unvalidated_results(self.request.user):
            queryset = queryset.filter(is_validated=True)
        return queryset

    def perform_create(self, serializer):
        _require_lab_or_clinical(self.request.user)
        workflow.require_open_for_result(
            serializer.validated_data["lab_order"], serializer.validated_data.get("specimen")
        )
        result = serializer.save(
            organization=self.request.user.organization, recorded_by=self.request.user
        )
        result.lab_order.status = "RESULT_PENDING"
        result.lab_order.save(update_fields=["status"])

    @transaction.atomic
    def perform_update(self, serializer):
        _require_lab_or_clinical(self.request.user)
        # Locked and re-read: an edit racing a validation must not save the
        # result back to unvalidated.
        serializer.instance = (
            type(serializer.instance).objects.select_for_update().get(pk=serializer.instance.pk)
        )
        if serializer.instance.is_validated:
            raise ValidationError({"detail": "A validated result can no longer be changed."})
        order = serializer.validated_data.get("lab_order")
        if order is not None and order.pk != serializer.instance.lab_order_id:
            raise ValidationError({"lab_order": "A result can't be moved to another order."})
        specimen = serializer.validated_data.get("specimen")
        if specimen is not None:
            workflow.require_open_for_result(serializer.instance.lab_order, specimen)
        # Whoever changes the result counts as its enterer, so they can't also
        # validate it (four eyes).
        serializer.save(recorded_by=self.request.user)

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        """Senior lab scientist review & approval gate — never the person who
        entered the result (four eyes, owner decision 2026-11-30)."""
        if not (request.user.is_superuser or has_permission(request.user, workflow.VALIDATE)):
            raise PermissionDenied("You don't have permission to validate laboratory results.")
        result = workflow.validate_result(self.get_object(), request.user)
        return Response(LabResultSerializer(result).data)

    @action(detail=True, methods=["post"])
    def correct(self, request, pk=None):
        """POST {result_value, reason, interpretation?, unit?, reference_range?} —
        a corrected result superseding a validated one; it is validated again."""
        _require_lab_or_clinical(request.user)
        corrected = workflow.correct_result(self.get_object(), request.user, request.data)
        return Response(LabResultSerializer(corrected).data, status=status.HTTP_201_CREATED)
