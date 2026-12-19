import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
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
from apps.sysadmin_audit.mixins import AuditedReadMixin

from . import controlled, dispensing, stocktake
from .fefo import InsufficientStock
from .models import (
    ControlledMedicine,
    ControlledStockCheck,
    DispenseRecord,
    DrugStockItem,
    MedicinePack,
    ProductIngredient,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockRequest,
    StockTake,
    StockTransfer,
    Store,
    SupplierReturn,
)
from .serializers import (
    ControlledMedicineSerializer,
    ControlledStockCheckSerializer,
    DispenseRecordSerializer,
    DrugStockItemSerializer,
    ProductIngredientSerializer,
    StockAdjustmentSerializer,
    StockMovementSerializer,
    StockReceiptSerializer,
    StockRequestInSerializer,
    StockRequestSerializer,
    StockTakeLineSerializer,
    StockTakeSerializer,
    StockTransferSerializer,
    StoreSerializer,
    SupplierReturnSerializer,
)


def _require_stock_manager(user):
    """Stores and stock batches are pharmacy administration: the pharmacist
    (pharmacy.dispense) or the Org Admin."""
    from apps.accounts.permissions import _has_org_admin_role

    if user.is_superuser or has_permission(user, "pharmacy.dispense") or _has_org_admin_role(user):
        return
    raise PermissionDenied("Only pharmacy staff or an Org Admin can manage stores and stock.")


def _held_response(check):
    """202: the change waits for a second person (apps.pharmacy.controlled)."""
    return Response(
        {"held": True, "check": ControlledStockCheckSerializer(check).data},
        status=status.HTTP_202_ACCEPTED,
    )


def _held(kind, request):
    check = controlled.hold_if_controlled(kind, request)
    return _held_response(check) if check is not None else None


def _require_visible_branch(branch):
    """A new store goes in a branch the user can open (or is organisation-wide
    only for someone who sees every branch)."""
    from apps.tenancy.context import get_branch_scope

    scope = get_branch_scope()
    if scope is None:
        return
    if branch is None or str(branch.pk) not in scope:
        raise ValidationError({"branch": "Choose one of your own branches for the store."})


class StoreViewSet(NoHardDeleteMixin, viewsets.ModelViewSet):
    serializer_class = StoreSerializer

    def get_queryset(self):
        # Not `queryset = Store.objects.all()` as a class attribute — that
        # would bind the tenant-scoped manager's filter at import time
        # (before any request context exists), returning nothing forever.
        return Store.objects.order_by("name")

    def perform_create(self, serializer):
        _require_stock_manager(self.request.user)
        _require_visible_branch(serializer.validated_data.get("branch"))
        serializer.save(organization=self.request.user.organization)

    def perform_update(self, serializer):
        # A store's branch is fixed once it exists: moving it would carry its
        # stock and history into another branch (security review 2026-12-03).
        _require_stock_manager(self.request.user)
        if "branch" in serializer.validated_data and (
            serializer.validated_data["branch"] != serializer.instance.branch
        ):
            raise ValidationError({"branch": "A store's branch can't be changed once it exists."})
        serializer.save()

    @action(detail=True, methods=["get", "post"])
    def levels(self, request, pk=None):
        """GET: the store's minimum levels, low stock and expiring batches.
        POST {drug, minimum}: set a medicine's minimum (pharmacy staff or Org Admin)."""
        from apps.dha_interop.models import NationalDrugIndex

        from . import stock_alerts

        store = self.get_object()
        if request.method == "POST":
            _require_stock_manager(request.user)
            drug = NationalDrugIndex.objects.filter(pk=request.data.get("drug") or "").first()
            if drug is None:
                raise ValidationError({"drug": "Choose the medicine from the drug index."})
            stock_alerts.set_level(request.user, store, drug, request.data.get("minimum"))
        return Response(stock_alerts.summary(store))

    @action(detail=True, methods=["get"])
    def value(self, request, pk=None):
        """GET: stock value of the store (on hand x unit cost). Finance staff or
        the Org Admin; every opening is audited."""
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        from . import valuation

        valuation.require_valuation_access(request.user)
        store = self.get_object()
        write_event(
            request.user.organization_id,
            AuditLogEntry.ACTION_VIEW,
            "pharmacy.stockvalue",
            store.pk,
            {},
        )
        return Response(valuation.store_value(store))


class StockPagination(PageNumberPagination):
    # A store's whole stock list on one screen.
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 500


class DrugStockItemViewSet(viewsets.ReadOnlyModelViewSet):
    """docs/10-API-SPECIFICATION.md §10.8 — Module 6 stock items, read-only.

    A batch comes into stock only through a delivery (receiving), an import or a
    transfer, and its quantity changes only through a movement. Its medicine,
    store and expiry are fixed once it exists: editing the expiry would let an
    expired batch be dispensed, and editing the medicine or store would move
    stock with nothing on the ledger (security review 2026-12-03). A batch
    entered wrongly is corrected against its delivery (StockAdjustment).
    """

    serializer_class = DrugStockItemSerializer
    pagination_class = StockPagination

    def get_queryset(self):
        qs = DrugStockItem.objects.select_related("store", "drug").order_by("expiry_date")
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(store_id=store)
        return qs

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
        held = _held(controlled.K.KIND_RECEIPT, request)
        if held:
            return held
        receipt, created = controlled.run(controlled.K.KIND_RECEIPT, request.data, request.user)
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
        held = _held(controlled.K.KIND_ADJUSTMENT, request)
        if held:
            return held
        adjustment, created = controlled.run(
            controlled.K.KIND_ADJUSTMENT, request.data, request.user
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
        held = _held(controlled.K.KIND_RETURN, request)
        if held:
            return held
        supplier_return, created = controlled.run(
            controlled.K.KIND_RETURN, request.data, request.user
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
        held = _held(controlled.K.KIND_TRANSFER, request)
        if held:
            return held
        transfer, created = controlled.run(controlled.K.KIND_TRANSFER, request.data, request.user)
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
        check = controlled.hold_stocktake_if_controlled(stock_take, request.user)
        if check is not None:
            return _held_response(check)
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


class DispenseRecordViewSet(AuditedReadMixin, NoHardDeleteMixin, viewsets.ModelViewSet):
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
        qs = DispenseRecord.objects.select_related(
            "prescription_item", "stock_item", "dispensed_by", "reversed_by"
        ).order_by("-dispensed_at")
        # ?prescription_item=<id>: the dispenses of one order (Pharmacy page).
        item = self.request.query_params.get("prescription_item")
        if item:
            try:
                qs = qs.filter(prescription_item_id=uuid.UUID(item))
            except ValueError:
                return qs.none()
        return qs

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        # One transaction: the stock taken and the dispense records written
        # together, or neither (apps.pharmacy.dispensing).
        if not dispensing.can_dispense(request.user):
            raise PermissionDenied("You don't have permission to dispense medication.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        prescription_item = serializer.validated_data["prescription_item"]
        quantity = serializer.validated_data["quantity_dispensed"]
        request_id = str(request.data.get("client_request_id") or "").strip()
        if not request_id:
            # Without it a retried press (a timeout, a double tap) hands the
            # medicine over twice (audit 2026-12-19).
            raise ValidationError({"client_request_id": "Required."})

        # A retry of a dispense already recorded returns it, before any check
        # that might now answer differently (payment, stock).
        already = dispensing.previous(request_id[:64])
        if already and all(r.prescription_item_id == prescription_item.pk for r in already):
            return Response(DispenseRecordSerializer(already, many=True).data)

        try:
            store = Store.objects.get(pk=request.data.get("store"))
        except (Store.DoesNotExist, ValueError, TypeError, KeyError, DjangoValidationError):
            return Response(
                {"error": {"code": "INVALID_STORE", "message": "A valid store id is required."}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.care_pathway.medication_orders import require_active

        require_active(prescription_item, "dispensed")
        try:
            clearance = require_clearance(prescription_item=prescription_item)
        except BillingNotCleared as exc:
            return payment_required(exc)

        try:
            records = dispensing.dispense(
                request.user,
                prescription_item,
                store,
                quantity,
                request_id,
                clearance,
                allergy_override_reason=str(request.data.get("allergy_override_reason") or ""),
                product=request.data.get("product") or None,
            )
        except InsufficientStock as exc:
            return Response(
                {"error": {"code": "INSUFFICIENT_STOCK", "message": str(exc)}},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            DispenseRecordSerializer(records, many=True).data, status=status.HTTP_201_CREATED
        )

    @action(detail=False, methods=["get"])
    def products(self, request):
        """GET pharmacy/dispense/products/?prescription_item=<id>[&store=<id>] —
        what may be handed over against the order (dispensing.products_for),
        with the in-date units on hand in the store."""
        from django.db.models import Sum

        from apps.care_pathway.facility_time import local_date
        from apps.clinical_encounter.models import PrescriptionItem

        dispensing._require_dispenser(request.user)
        try:
            item = PrescriptionItem.objects.select_related("drug").get(
                pk=request.query_params.get("prescription_item")
            )
        except (PrescriptionItem.DoesNotExist, ValueError, DjangoValidationError) as exc:
            raise ValidationError({"prescription_item": "Choose an order."}) from exc
        store = request.query_params.get("store")
        rows = []
        for drug in dispensing.products_for(item):
            on_hand = None
            if store:
                try:
                    on_hand = (
                        DrugStockItem.objects.filter(
                            store_id=store, drug=drug, expiry_date__gte=local_date()
                        ).aggregate(n=Sum("quantity_on_hand"))["n"]
                        or 0
                    )
                except DjangoValidationError as exc:
                    raise ValidationError({"store": "Choose a store."}) from exc
            rows.append(
                {"id": str(drug.pk), "name": str(drug), "kind": drug.kind, "on_hand": on_hand}
            )
        return Response({"ordered_as_ingredient": item.drug.kind == "INGREDIENT", "products": rows})

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """POST pharmacy/dispense/<id>/reverse/ {reason} — a dispense recorded in
        error, before the medicine left the pharmacy, goes back into its batch."""
        record = dispensing.reverse(request.user, self.get_object(), request.data.get("reason"))
        return Response(DispenseRecordSerializer(record).data)


class ControlledMedicineViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Medicines the organisation treats as controlled (apps.pharmacy.controlled).
    GET (live marks), POST {drug, note} to mark, POST <id>/remove/ {reason}."""

    serializer_class = ControlledMedicineSerializer
    pagination_class = None

    def get_queryset(self):
        return ControlledMedicine.objects.filter(removed_at__isnull=True).select_related(
            "drug", "marked_by"
        )

    def create(self, request, *args, **kwargs):
        from apps.dha_interop.models import NationalDrugIndex

        _require_stock_manager(request.user)
        drug = NationalDrugIndex.objects.filter(pk=request.data.get("drug") or "").first()
        if drug is None:
            raise ValidationError({"drug": "Choose the medicine from the drug index."})
        marked = controlled.mark(request.user, drug, str(request.data.get("note") or ""))
        return Response(ControlledMedicineSerializer(marked).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def remove(self, request, pk=None):
        _require_stock_manager(request.user)
        controlled.unmark(request.user, self.get_object(), request.data.get("reason"))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ControlledStockCheckViewSet(viewsets.ReadOnlyModelViewSet):
    """Stock changes of controlled medicines waiting for (or given) a second check.
    GET (?status=PENDING, ?store=), POST <id>/confirm/, POST <id>/decline/ {reason}."""

    serializer_class = ControlledStockCheckSerializer

    def get_queryset(self):
        _require_stock_manager(self.request.user)
        qs = ControlledStockCheck.objects.select_related("store", "requested_by", "decided_by")
        for field in ("status", "store"):
            value = self.request.query_params.get(field)
            if value:
                qs = qs.filter(**{field: value})
        return qs

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        check = controlled.confirm(self.get_object(), request.user)
        return Response(ControlledStockCheckSerializer(check).data)

    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        check = controlled.decline(self.get_object(), request.user, request.data.get("reason"))
        return Response(ControlledStockCheckSerializer(check).data)


class ControlledRegisterViewSet(viewsets.ViewSet):
    """The running register of one controlled medicine in one store
    (?store=&drug=). Names the client on a dispense, so it is on screen or a PDF
    only, never a spreadsheet; every opening is audited, and every client named
    is a VIEW entry."""

    def _load(self, request):
        from apps.client_registry.models import Patient
        from apps.dha_interop.models import NationalDrugIndex
        from apps.sysadmin_audit.audit import log_view, write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        _require_stock_manager(request.user)
        store = Store.objects.filter(pk=str(request.query_params.get("store") or "")).first()
        drug = NationalDrugIndex.objects.filter(
            pk=str(request.query_params.get("drug") or "")
        ).first()
        if store is None or drug is None:
            raise ValidationError({"detail": "Choose a store and a medicine."})
        if drug.pk not in controlled.controlled_ids(request.user.organization_id):
            raise ValidationError({"drug": f"{drug} is not marked controlled."})
        data, patients = controlled.register(store, drug)
        write_event(
            request.user.organization_id,
            AuditLogEntry.ACTION_VIEW,
            "pharmacy.controlledregister",
            store.pk,
            {"drug": drug.pk, "output": request.query_params.get("output") or "screen"},
        )
        for patient in Patient.objects.filter(pk__in=[p.pk for p in patients]):
            log_view(patient)
        return store, drug, data

    def list(self, request):
        store, drug, data = self._load(request)
        return Response({"store": store.name, "drug": str(drug), **data})

    @action(detail=False, methods=["get"], url_path="print", url_name="print")
    def print_register(self, request):
        from apps.care_pathway import facility_time
        from apps.documents import printing, tabular

        if tabular.wanted(request):
            raise ValidationError(
                {"output": "The register names clients: Preview or PDF only, no spreadsheet."}
            )
        store, drug, data = self._load(request)
        as_at = facility_time.local_format(timezone.now(), "%d %b %Y %H:%M")
        report = tabular.TabularReport(
            title=f"Controlled medicine register — {drug}",
            filename=printing.safe_filename("cd-register", str(drug), store.name),
            about=[
                ("Organisation", request.user.organization.name),
                ("Store", store.name),
                ("Medicine", str(drug)),
                ("As at", as_at),
            ],
            sheets=[
                tabular.Sheet(
                    "Register",
                    ["Date", "Entry", "Batch", "In / out", "Balance", "By", "Checked by", "Client"],
                    [
                        [
                            (
                                facility_time.local_format(r["at"], "%d %b %Y %H:%M")
                                if r["at"]
                                else ""
                            ),
                            r["type"],
                            r["batch"],
                            r["quantity"],
                            r["balance"],
                            r["by"],
                            r["checked_by"],
                            r["client"],
                        ]
                        for r in data["rows"]
                    ],
                )
            ],
            notes=[
                "The facility's own register layout, not a statutory form (VERIFY the "
                "prescribed format). Balance is the store's stock of this medicine, all "
                "batches."
            ],
        )
        return tabular.render_pdf_table(
            request,
            report,
            printing.letterhead(
                request.user.organization,
                store.branch or printing.default_branch(request.user.organization),
            ),
            meta=[("Store", store.name), ("Medicine", str(drug)), ("As at", as_at)],
            end_meta=f"Balance as at {as_at}: {data['on_hand']}.",
        )


class MedicinePackViewSet(viewsets.ViewSet):
    """GET: every medicine's base unit and pack size in the organisation.
    POST {drug, base_unit, pack_size}: set one (pharmacy staff or Org Admin)."""

    def _rows(self):
        return [
            {
                "drug": p.drug_id,
                "drug_label": str(p.drug),
                "base_unit": p.base_unit,
                "base_unit_label": p.get_base_unit_display(),
                "pack_size": p.pack_size,
            }
            for p in MedicinePack.objects.select_related("drug").order_by("drug__generic_name")
        ]

    def list(self, request):
        return Response(
            {
                "packs": self._rows(),
                "base_units": [
                    {"value": v, "label": label} for v, label in MedicinePack.BASE_UNIT_CHOICES
                ],
            }
        )

    def create(self, request):
        from apps.dha_interop.models import NationalDrugIndex

        from . import valuation

        _require_stock_manager(request.user)
        drug = NationalDrugIndex.objects.filter(pk=request.data.get("drug") or "").first()
        if drug is None:
            raise ValidationError({"drug": "Choose the medicine from the drug index."})
        valuation.set_pack(
            request.user, drug, request.data.get("base_unit"), request.data.get("pack_size")
        )
        return self.list(request)


class StockRequestViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Ward stock requests (apps.pharmacy.requests). GET (?status=, ?store= either
    end), POST to ask, POST <id>/cancel/ {reason}. Issued through POST
    pharmacy/transfers/ with `stock_request`."""

    serializer_class = StockRequestSerializer

    def get_queryset(self):
        from django.db.models import Q

        qs = StockRequest.objects.select_related(
            "requesting_store", "supplying_store", "requested_by"
        ).prefetch_related("lines__drug")
        status_ = self.request.query_params.get("status")
        if status_:
            qs = qs.filter(status__in=status_.split(","))
        store = self.request.query_params.get("store")
        if store:
            qs = qs.filter(Q(requesting_store_id=store) | Q(supplying_store_id=store))
        return qs

    def create(self, request, *args, **kwargs):
        from . import requests as stock_requests

        data = StockRequestInSerializer(data=request.data)
        if not data.is_valid():
            raise ValidationError(_flat_line_errors(data.errors))
        values = dict(data.validated_data)
        made, created = stock_requests.create(request.user, **values)
        return Response(
            StockRequestSerializer(self.get_queryset().get(pk=made.pk)).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        from . import requests as stock_requests

        made = stock_requests.cancel(request.user, self.get_object(), request.data.get("reason"))
        return Response(StockRequestSerializer(self.get_queryset().get(pk=made.pk)).data)
