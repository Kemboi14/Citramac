from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.accounts.access import has_permission
from apps.billing.gate import BillingNotCleared, payment_required, require_clearance
from apps.retention.mixins import NoHardDeleteMixin

from . import stocktake
from .adjustments import adjust_stock, return_to_supplier
from .fefo import InsufficientStock, dispense_fefo
from .models import (
    DispenseRecord,
    DrugStockItem,
    ProductIngredient,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockTake,
    StockTransfer,
    Store,
    SupplierReturn,
)
from .receiving import receive_stock
from .serializers import (
    DispenseRecordSerializer,
    DrugStockItemSerializer,
    ProductIngredientSerializer,
    StockAdjustmentInSerializer,
    StockAdjustmentSerializer,
    StockMovementSerializer,
    StockReceiptInSerializer,
    StockReceiptSerializer,
    StockTakeLineSerializer,
    StockTakeSerializer,
    StockTransferInSerializer,
    StockTransferSerializer,
    StoreSerializer,
    SupplierReturnInSerializer,
    SupplierReturnSerializer,
)
from .transfers import transfer_stock


def _require_stock_manager(user):
    """Stores and stock batches are pharmacy administration: the pharmacist
    (pharmacy.dispense) or the Org Admin."""
    from apps.accounts.permissions import _has_org_admin_role

    if user.is_superuser or has_permission(user, "pharmacy.dispense") or _has_org_admin_role(user):
        return
    raise PermissionDenied("Only pharmacy staff or an Org Admin can manage stores and stock.")


class StoreViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = StoreSerializer

    def get_queryset(self):
        # Not `queryset = Store.objects.all()` as a class attribute — that
        # would bind the tenant-scoped manager's filter at import time
        # (before any request context exists), returning nothing forever.
        return Store.objects.order_by("name")

    def perform_create(self, serializer):
        _require_stock_manager(self.request.user)
        serializer.save(organization=self.request.user.organization)

    def perform_update(self, serializer):
        _require_stock_manager(self.request.user)
        serializer.save()


class StockPagination(PageNumberPagination):
    # A store's whole stock list on one screen.
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 500


class DrugStockItemViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    """docs/10-API-SPECIFICATION.md §10.8 — Module 6 stock items."""

    serializer_class = DrugStockItemSerializer
    pagination_class = StockPagination

    def get_queryset(self):
        qs = DrugStockItem.objects.select_related("store", "drug").order_by("expiry_date")
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(store_id=store)
        return qs

    def perform_create(self, serializer):
        _require_stock_manager(self.request.user)
        stock_item = serializer.save(organization=self.request.user.organization)
        StockMovement.objects.create(
            organization=self.request.user.organization,
            stock_item=stock_item,
            movement_type="RECEIPT",
            quantity=stock_item.quantity_on_hand,
            moved_by=self.request.user,
        )

    @action(detail=False, methods=["get"], url_path="print")
    def print_stock(self, request):
        """A store's stock on hand by batch — preview, `?output=pdf`, `?output=xlsx`
        or `?output=csv` (apps.documents.tabular). Pharmacy staff or Org Admin;
        every download is audited."""
        from apps.care_pathway import facility_time
        from apps.documents import printing, tabular
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        _require_stock_manager(request.user)
        store = Store.objects.filter(pk=str(request.query_params.get("store") or "")).first()
        if store is None:
            raise ValidationError({"store": "Choose a store."})
        today = facility_time.local_date()
        as_at = facility_time.local_format(timezone.now(), "%d %b %Y %H:%M")
        batches = (
            DrugStockItem.objects.filter(store=store, quantity_on_hand__gt=0)
            .select_related("drug")
            .order_by("drug__generic_name", "expiry_date")
        )

        def expiry_note(batch):
            days = (batch.expiry_date - today).days
            if days < 0:
                return "Expired"
            return f"Expires in {days} days" if days <= 90 else ""

        report = tabular.TabularReport(
            title=f"Stock on hand — {store.name}",
            filename=printing.safe_filename("stock", store.name, today.isoformat()),
            about=[
                ("Organisation", request.user.organization.name),
                ("Store", f"{store.name} ({store.get_store_type_display()})"),
                ("Branch", store.branch.name if store.branch_id else "Organisation-wide"),
                ("As at", as_at),
                ("Compiled by", request.user.get_full_name() or request.user.get_username()),
            ],
            sheets=[
                tabular.Sheet(
                    "Stock on hand",
                    [
                        "Store",
                        "Medicine",
                        "Code",
                        "Coding",
                        "Batch",
                        "Expiry",
                        "On hand",
                        "Expiry status",
                    ],
                    [
                        [
                            store.name,
                            str(b.drug),
                            b.drug.code,
                            b.drug.get_kind_display(),
                            b.batch_number,
                            b.expiry_date.isoformat(),
                            b.quantity_on_hand,
                            expiry_note(b),
                        ]
                        for b in batches
                    ],
                )
            ],
            notes=[
                "Batches with nothing on hand are left out. Flagged: expired, or expiring "
                "within 90 days."
            ],
        )
        write_event(
            request.user.organization_id,
            AuditLogEntry.ACTION_VIEW,
            "pharmacy.stockonhand",
            store.pk,
            {"output": tabular.output_label(request)},
        )
        spreadsheet = tabular.wanted(request)
        if spreadsheet:
            return tabular.respond(report, spreadsheet)
        return tabular.render_pdf_table(
            request,
            report,
            printing.letterhead(
                request.user.organization,
                store.branch or printing.default_branch(request.user.organization),
            ),
            meta=[("Store", store.name), ("As at", as_at)],
            end_meta=f"Stock as at {as_at}.",
        )

    def perform_update(self, serializer):
        # Stock on hand changes only through movements (receipt, dispense), so
        # the ledger always explains it. A batch's details may be corrected.
        _require_stock_manager(self.request.user)
        new = serializer.validated_data.get("quantity_on_hand")
        if new is not None and new != serializer.instance.quantity_on_hand:
            raise ValidationError(
                {"quantity_on_hand": "Stock on hand changes only through a stock movement."}
            )
        serializer.save()


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = StockMovementSerializer

    def get_queryset(self):
        return StockMovement.objects.select_related("stock_item").order_by("-moved_at")


def _flat_line_errors(errors):
    """Per-line errors as flat strings ("Line n: field: message"), so the client can show
    them. DRF nests them as a list per line, a dict keyed by line index, or a plain
    list of messages for the list as a whole."""
    errors = dict(errors)
    lines = errors.get("lines")
    if lines is None:
        return errors
    entries = lines.items() if isinstance(lines, dict) else enumerate(lines)
    flat = []
    for key, item in entries:
        prefix = (
            f"Line {int(key) + 1}: " if str(key).isdigit() and not isinstance(item, str) else ""
        )
        if isinstance(item, dict):
            for field, messages in item.items():
                for message in messages if isinstance(messages, list) else [messages]:
                    flat.append(f"{prefix}{field.replace('_', ' ')}: {message}")
        elif isinstance(item, list):
            flat.extend(f"{prefix}{message}" for message in item)
        else:
            flat.append(str(item))
    errors["lines"] = flat
    return errors


class StockReceiptViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    Deliveries received into a store — GET (list, ?store=), POST to receive.
    Append-only: a delivery is never edited or deleted.
    """

    serializer_class = StockReceiptSerializer

    def get_queryset(self):
        qs = StockReceipt.objects.select_related("store", "received_by").prefetch_related(
            "lines__stock_item__drug"
        )
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(store_id=store)
        return qs

    def create(self, request, *args, **kwargs):
        _require_stock_manager(request.user)
        data = StockReceiptInSerializer(data=request.data)
        if not data.is_valid():
            raise ValidationError(_flat_line_errors(data.errors))
        values = dict(data.validated_data)
        store = values.pop("store")
        lines = values.pop("lines")
        receipt, created = receive_stock(
            store=store,
            user=request.user,
            organization=request.user.organization,
            header=values,
            lines=lines,
        )
        receipt = self.get_queryset().get(pk=receipt.pk)
        return Response(
            StockReceiptSerializer(receipt).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class StockAdjustmentViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    Corrections to a batch's stock on hand — GET (list, ?store=, ?stock_item=),
    POST to record. Append-only: a wrong adjustment is undone by another.
    """

    serializer_class = StockAdjustmentSerializer

    def get_queryset(self):
        qs = StockAdjustment.objects.select_related("stock_item__drug", "receipt", "recorded_by")
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(stock_item__store_id=store)
        stock_item = self.request.query_params.get("stock_item")
        if stock_item:
            qs = qs.filter(stock_item_id=stock_item)
        return qs

    def create(self, request, *args, **kwargs):
        _require_stock_manager(request.user)
        data = StockAdjustmentInSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        values = dict(data.validated_data)
        stock_item = values.pop("stock_item")
        adjustment, created = adjust_stock(
            stock_item=stock_item,
            user=request.user,
            organization=request.user.organization,
            values=values,
        )
        adjustment = self.get_queryset().get(pk=adjustment.pk)
        return Response(
            StockAdjustmentSerializer(adjustment).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class SupplierReturnViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    Stock sent back to a supplier — GET (list, ?store=), POST to record.
    Append-only: a return is never edited or deleted.
    """

    serializer_class = SupplierReturnSerializer

    def get_queryset(self):
        qs = SupplierReturn.objects.select_related(
            "store", "receipt", "returned_by"
        ).prefetch_related("lines__stock_item__drug")
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(store_id=store)
        return qs

    def create(self, request, *args, **kwargs):
        _require_stock_manager(request.user)
        data = SupplierReturnInSerializer(data=request.data)
        if not data.is_valid():
            raise ValidationError(_flat_line_errors(data.errors))
        values = dict(data.validated_data)
        store = values.pop("store")
        lines = values.pop("lines")
        supplier_return, created = return_to_supplier(
            store=store,
            user=request.user,
            organization=request.user.organization,
            header=values,
            lines=lines,
        )
        supplier_return = self.get_queryset().get(pk=supplier_return.pk)
        return Response(
            SupplierReturnSerializer(supplier_return).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class StockTransferViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    Stock moved between two stores — GET (list, ?store= either end), POST to record.
    Append-only: a wrong transfer is undone by a transfer back.
    """

    serializer_class = StockTransferSerializer

    def get_queryset(self):
        from django.db.models import Q

        qs = StockTransfer.objects.select_related(
            "from_store", "to_store", "transferred_by"
        ).prefetch_related("movements__stock_item__drug")
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(Q(from_store_id=store) | Q(to_store_id=store))
        return qs

    def create(self, request, *args, **kwargs):
        _require_stock_manager(request.user)
        data = StockTransferInSerializer(data=request.data)
        if not data.is_valid():
            raise ValidationError(_flat_line_errors(data.errors))
        values = dict(data.validated_data)
        from_store = values.pop("from_store")
        to_store = values.pop("to_store")
        lines = values.pop("lines")
        transfer, created = transfer_stock(
            from_store=from_store,
            to_store=to_store,
            user=request.user,
            organization=request.user.organization,
            header=values,
            lines=lines,
        )
        transfer = self.get_queryset().get(pk=transfer.pk)
        return Response(
            StockTransferSerializer(transfer).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class StockTakeViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Physical counts of a store (apps.pharmacy.stocktake). GET (?store=); POST
    start/ {store, note}; POST <id>/count/ {stock_item, counted, note}; POST
    <id>/finalise/; POST <id>/cancel/ {reason}. Never edited once closed or deleted.
    """

    serializer_class = StockTakeSerializer

    def get_queryset(self):
        qs = StockTake.objects.select_related("store", "started_by", "closed_by").prefetch_related(
            "lines__stock_item__drug", "lines__counted_by"
        )
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(store_id=store)
        return qs

    def _detail(self, stock_take, code=status.HTTP_200_OK):
        return Response(
            StockTakeSerializer(self.get_queryset().get(pk=stock_take.pk)).data, status=code
        )

    @action(detail=False, methods=["post"])
    def start(self, request):
        _require_stock_manager(request.user)
        store = Store.objects.filter(pk=str(request.data.get("store") or "")).first()
        if store is None:
            raise ValidationError({"store": "Choose a store."})
        stock_take, created = stocktake.start(
            store=store,
            user=request.user,
            organization=request.user.organization,
            note=str(request.data.get("note") or "").strip(),
        )
        return self._detail(stock_take, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def count(self, request, pk=None):
        _require_stock_manager(request.user)
        stock_take = self.get_object()
        batch = DrugStockItem.objects.filter(pk=str(request.data.get("stock_item") or "")).first()
        if batch is None:
            raise ValidationError({"stock_item": "Choose a batch."})
        try:
            counted = int(request.data.get("counted"))
        except (TypeError, ValueError):
            counted = -1
        if counted < 0 or counted > 1_000_000:
            raise ValidationError({"counted": "Enter the number counted (0 or more)."})
        line = stocktake.count(
            stock_take=stock_take,
            stock_item=batch,
            counted=counted,
            user=request.user,
            note=str(request.data.get("note") or "").strip()[:255],
        )
        return Response(StockTakeLineSerializer(line).data)

    @action(detail=True, methods=["post"])
    def finalise(self, request, pk=None):
        _require_stock_manager(request.user)
        stock_take = self.get_object()
        result = stocktake.finalise(stock_take=stock_take, user=request.user)
        data = StockTakeSerializer(self.get_queryset().get(pk=stock_take.pk)).data
        data["result"] = {
            "corrected": len(result["applied"]),
            "unchanged": len(result["unchanged"]),
            "not_counted": [
                {"stock_item": str(b.id), "drug_name": str(b.drug), "batch_number": b.batch_number}
                for b in result["not_counted"]
            ],
        }
        return Response(data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        _require_stock_manager(request.user)
        stock_take = stocktake.cancel(
            stock_take=self.get_object(), user=request.user, reason=request.data.get("reason")
        )
        return self._detail(stock_take)


class ProductIngredientViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    Which ingredient(s) each medicine contains, as the pharmacist recorded it, so a
    coded allergy matches a product by code. GET (?product=, ?include_removed=1),
    POST {product, ingredient}, POST <id>/remove/ {reason}, GET needs/ (medicines
    this organisation stocks or prescribes with no ingredient recorded). A link is
    ended, never edited or deleted.
    """

    serializer_class = ProductIngredientSerializer

    def get_queryset(self):
        qs = ProductIngredient.objects.select_related(
            "product", "ingredient", "added_by", "removed_by"
        )
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        if self.request.query_params.get("include_removed") != "1":
            qs = qs.filter(removed_at__isnull=True)
        return qs

    def create(self, request, *args, **kwargs):
        from apps.dha_interop.models import NationalDrugIndex

        _require_stock_manager(request.user)
        product = NationalDrugIndex.objects.filter(
            pk=str(request.data.get("product") or ""),
            kind__in=[NationalDrugIndex.KIND_PRODUCT, NationalDrugIndex.KIND_LOCAL],
        ).first()
        if product is None:
            raise ValidationError({"product": "Choose a medicine (a product or a local entry)."})
        ingredient = NationalDrugIndex.objects.filter(
            pk=str(request.data.get("ingredient") or ""),
            kind=NationalDrugIndex.KIND_INGREDIENT,
        ).first()
        if ingredient is None:
            raise ValidationError({"ingredient": "Choose an ingredient from the national list."})
        try:
            with transaction.atomic():
                link = ProductIngredient.objects.create(
                    organization=request.user.organization,
                    product=product,
                    ingredient=ingredient,
                    added_by=request.user,
                )
        except IntegrityError:
            raise ValidationError(
                {"ingredient": f"{ingredient.generic_name} is already recorded for {product}."}
            ) from None
        return Response(ProductIngredientSerializer(link).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def remove(self, request, pk=None):
        _require_stock_manager(request.user)
        link = self.get_object()
        if link.removed_at:
            raise ValidationError({"detail": "This ingredient was already removed."})
        reason = str(request.data.get("reason") or "").strip()
        if not reason:
            raise ValidationError({"reason": "Say why this ingredient is being removed."})
        link.removed_at = timezone.now()
        link.removed_by = request.user
        link.removal_reason = reason[:255]
        link.save(update_fields=["removed_at", "removed_by", "removal_reason", "updated_at"])
        return Response(ProductIngredientSerializer(link).data)

    @action(detail=False, methods=["get"])
    def needs(self, request):
        """Medicines stocked or prescribed here whose ingredients aren't recorded."""
        from apps.clinical_encounter.models import PrescriptionItem
        from apps.dha_interop.models import NationalDrugIndex
        from apps.dha_interop.serializers import NationalDrugIndexSerializer

        used = set(DrugStockItem.objects.values_list("drug_id", flat=True)) | set(
            PrescriptionItem.objects.values_list("drug_id", flat=True)
        )
        linked = set(
            ProductIngredient.objects.filter(removed_at__isnull=True).values_list(
                "product_id", flat=True
            )
        )
        drugs = NationalDrugIndex.objects.filter(pk__in=used - linked).exclude(
            kind=NationalDrugIndex.KIND_INGREDIENT
        )
        return Response(NationalDrugIndexSerializer(drugs[:500], many=True).data)


class DispenseRecordViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    """
    E-prescription fulfillment — docs/10-API-SPECIFICATION.md §10.8:
    POST /pharmacy/dispense/. A medicine is handed over only once its order is
    cleared for payment (apps.billing.gate.order_clearance: inpatient, SHA,
    insurer / employer, waiver, pre-authorisation, the order paid at Billing, or
    a senior's emergency override). Ordering itself is never blocked.
    """

    serializer_class = DispenseRecordSerializer
    # A dispense is recorded once: changing its quantity or prescription after
    # the fact would leave the stock ledger unexplained.
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        return DispenseRecord.objects.select_related("prescription_item", "stock_item").order_by(
            "-dispensed_at"
        )

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        # One transaction: the stock taken and the dispense records written
        # together, or neither.
        from apps.accounts.access import has_permission

        if not (request.user.is_superuser or has_permission(request.user, "pharmacy.dispense")):
            raise PermissionDenied("You don't have permission to dispense medication.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        prescription_item = serializer.validated_data["prescription_item"]
        quantity = serializer.validated_data["quantity_dispensed"]

        try:
            store = Store.objects.get(pk=request.data.get("store"))
        except (Store.DoesNotExist, ValueError, TypeError, KeyError):
            return Response(
                {"error": {"code": "INVALID_STORE", "message": "A valid store id is required."}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            clearance = require_clearance(prescription_item=prescription_item)
        except BillingNotCleared as exc:
            return payment_required(exc)

        try:
            consumed = dispense_fefo(
                store=store,
                drug=prescription_item.drug,
                quantity=quantity,
                user=request.user,
                organization=request.user.organization,
            )
        except InsufficientStock as exc:
            return Response(
                {"error": {"code": "INSUFFICIENT_STOCK", "message": str(exc)}},
                status=status.HTTP_409_CONFLICT,
            )

        records = [
            DispenseRecord.objects.create(
                organization=request.user.organization,
                prescription_item=prescription_item,
                stock_item=batch,
                quantity_dispensed=taken,
                dispensed_by=request.user,
            )
            for batch, taken in consumed
        ]
        # A cleared order is charged per dispense at its linked tariff line.
        from apps.billing.order_payments import charge_dispense

        charge_dispense(request.user, prescription_item, records, clearance)
        return Response(
            DispenseRecordSerializer(records, many=True).data, status=status.HTTP_201_CREATED
        )
