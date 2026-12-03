from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from rest_framework import status, viewsets
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.module_access import ModuleAccess

from .models import CostCenter, InvoiceLine
from .permissions import IsFinanceOrReadOnly
from .serializers import CostCenterSerializer


class CostCenterViewSet(viewsets.ModelViewSet):
    serializer_class = CostCenterSerializer
    # Everyone reads; only finance creates or changes a cost centre.
    permission_classes = [IsFinanceOrReadOnly, ModuleAccess]

    def get_queryset(self):
        return CostCenter.objects.all()

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization)


class CostCenterReportView(APIView):
    """GET /api/v1/billing/cost-centers/report/ — docs/10-API-SPECIFICATION.md §10.11."""

    def get(self, request):
        # Organisation revenue: finance staff only (review 2026-12-03).
        from rest_framework.exceptions import PermissionDenied

        from .permissions import is_finance

        if not is_finance(request.user):
            raise PermissionDenied("Only finance staff can see revenue by cost centre.")
        line_total = ExpressionWrapper(
            F("quantity") * F("unit_price"),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        )
        rows = (
            InvoiceLine.objects.annotate(computed_line_total=line_total)
            .values("cost_center__id", "cost_center__name")
            .annotate(total_revenue=Sum("computed_line_total"))
            .order_by("cost_center__name")
        )
        return Response(
            [
                {
                    "cost_center_id": row["cost_center__id"],
                    "cost_center_name": row["cost_center__name"] or "Unassigned",
                    "total_revenue": row["total_revenue"] or 0,
                }
                for row in rows
            ]
        )


class OrdersAwaitingPaymentView(APIView):
    """GET billing/orders-awaiting-payment/ — medication and lab orders the
    pharmacy or lab can't hand over yet, and those handed over with no charge
    (apps.billing.order_payments). Finance, clinical, pharmacy and lab staff
    can read it; only finance adds to a bill."""

    def get(self, request):
        from apps.accounts.access import has_permission

        from . import order_payments
        from .permissions import is_finance

        # It names clients and what was ordered for them.
        allowed = is_finance(request.user) or any(
            has_permission(request.user, p)
            for p in ("clinical.care.record", "pharmacy.dispense", "laboratory.results.validate")
        )
        if not allowed:
            raise PermissionDenied(
                "Only finance, clinical, pharmacy or lab staff can see this list."
            )
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        # A list naming clients and their orders: one VIEW entry per read.
        write_event(
            request.user.organization_id,
            AuditLogEntry.ACTION_VIEW,
            "billing.ordersawaitingpayment",
            "list",
            {"view": "orders_awaiting_payment"},
        )
        return Response(
            {"orders": order_payments.awaiting(), "not_charged": order_payments.not_charged()}
        )


class OrderAddToBillView(APIView):
    """POST billing/orders/<kind>/<id>/add-to-bill/ {service, quantity} — finance."""

    def post(self, request, kind, pk):
        from . import order_payments
        from .permissions import IsFinanceOrReadOnly, is_finance

        if not is_finance(request.user):
            raise PermissionDenied(IsFinanceOrReadOnly.message)
        if kind not in order_payments.KINDS:
            raise NotFound()
        return Response(
            order_payments.add_to_bill(
                request.user,
                kind,
                pk,
                request.data.get("service"),
                request.data.get("quantity", 1),
                remember=bool(request.data.get("remember")),
            ),
            status=status.HTTP_201_CREATED,
        )


class OrderEmergencyOverrideView(APIView):
    """POST billing/orders/<kind>/<id>/emergency/ {reason} — a senior clinician's
    "give now, bill later" (`clinical.cosign`)."""

    def post(self, request, kind, pk):
        from . import order_payments

        if kind not in order_payments.KINDS:
            raise NotFound()
        return Response(
            order_payments.override(request.user, kind, pk, request.data.get("reason")),
            status=status.HTTP_201_CREATED,
        )
