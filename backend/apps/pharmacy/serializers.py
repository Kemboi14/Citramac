from django.db.models import Q
from rest_framework import serializers

from .models import (
    ControlledMedicine,
    ControlledStockCheck,
    DispenseRecord,
    DrugStockItem,
    ProductIngredient,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockRequest,
    StockTake,
    StockTakeLine,
    StockTransfer,
    Store,
    SupplierReturn,
)


class StoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = Store
        fields = ["id", "name", "store_type", "branch"]


class DrugStockItemSerializer(serializers.ModelSerializer):
    drug_name = serializers.CharField(source="drug.generic_name", read_only=True)
    drug_label = serializers.SerializerMethodField()

    class Meta:
        model = DrugStockItem
        fields = [
            "id",
            "store",
            "drug",
            "drug_name",
            "drug_label",
            "batch_number",
            "expiry_date",
            "quantity_on_hand",
        ]

    def get_drug_label(self, obj):
        return str(obj.drug)


class StockMovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockMovement
        fields = [
            "id",
            "stock_item",
            "movement_type",
            "quantity",
            "moved_by",
            "moved_at",
            "receipt",
            "adjustment",
            "supplier_return",
            "transfer",
            "dispense_record",
        ]
        read_only_fields = ["moved_by", "moved_at"]


class DispenseRecordSerializer(serializers.ModelSerializer):
    batch_number = serializers.CharField(source="stock_item.batch_number", read_only=True)
    dispensed_by_name = serializers.SerializerMethodField()
    # False when nothing on the bill covers this dispense (no tariff line linked
    # to the medicine): finance sees it under "not charged"
    # (billing.order_payments.not_charged), and the pharmacist is told.
    charged = serializers.SerializerMethodField()
    dispensed_drug_name = serializers.SerializerMethodField()

    def get_dispensed_drug_name(self, obj):
        return str(obj.dispensed_drug) if obj.dispensed_drug_id else ""

    def get_dispensed_by_name(self, obj):
        user = obj.dispensed_by
        return (user.get_full_name() or user.email) if user else ""

    def get_charged(self, obj):
        from apps.care_pathway.models import ChargeItem

        return ChargeItem.objects.filter(
            Q(dispense_record=obj) | Q(prescription_item_id=obj.prescription_item_id),
            voided_at__isnull=True,
        ).exists()

    class Meta:
        model = DispenseRecord
        fields = [
            "id",
            "prescription_item",
            "stock_item",
            "quantity_dispensed",
            "dispensed_by",
            "dispensed_at",
            "client_request_id",
            "reversed_at",
            "reversed_by",
            "reversal_reason",
            "allergy_override_reason",
            "batch_number",
            "dispensed_by_name",
            "charged",
            "dispensed_drug",
            "dispensed_drug_name",
        ]
        read_only_fields = [
            "allergy_override_reason",
            "dispensed_drug",
            "stock_item",
            "dispensed_by",
            "dispensed_at",
            "client_request_id",
            "reversed_at",
            "reversed_by",
            "reversal_reason",
        ]


class ReceiptLineInSerializer(serializers.Serializer):
    drug = serializers.CharField(max_length=32)
    batch_number = serializers.CharField(max_length=100, trim_whitespace=True)
    expiry_date = serializers.DateField()
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)
    # Optional: received in packs (quantity must be packs x the medicine's pack size).
    packs = serializers.IntegerField(min_value=1, max_value=100_000, required=False)
    # Optional: cost per unit, KES.
    unit_cost = serializers.DecimalField(
        max_digits=12, decimal_places=4, min_value=0, required=False, allow_null=True
    )


class StockReceiptInSerializer(serializers.Serializer):
    store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    supplier = serializers.CharField(max_length=200, trim_whitespace=True)
    reference = serializers.CharField(max_length=100, trim_whitespace=True)
    received_on = serializers.DateField()
    note = serializers.CharField(required=False, allow_blank=True, default="")
    client_request_id = serializers.UUIDField()
    lines = ReceiptLineInSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The tenant-scoped manager is filtered per request, so bind it here.
        self.fields["store"].queryset = Store.objects.all()


class StockReceiptLineSerializer(serializers.ModelSerializer):
    drug = serializers.CharField(source="stock_item.drug_id", read_only=True)
    drug_name = serializers.SerializerMethodField()
    batch_number = serializers.CharField(source="stock_item.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="stock_item.expiry_date", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "stock_item",
            "drug",
            "drug_name",
            "batch_number",
            "expiry_date",
            "quantity",
            "packs",
            "unit_cost",
        ]

    def get_drug_name(self, obj):
        return str(obj.stock_item.drug)


class StockReceiptSerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source="store.name", read_only=True)
    received_by_name = serializers.SerializerMethodField()
    lines = StockReceiptLineSerializer(many=True, read_only=True)

    class Meta:
        model = StockReceipt
        fields = [
            "id",
            "store",
            "store_name",
            "supplier",
            "reference",
            "received_on",
            "note",
            "received_by_name",
            "recorded_at",
            "lines",
        ]

    def get_received_by_name(self, obj):
        user = obj.received_by
        if user is None:
            return ""
        return user.get_full_name() or user.get_username()


def _person(user):
    if user is None:
        return ""
    return user.get_full_name() or user.get_username()


class StockAdjustmentInSerializer(serializers.Serializer):
    stock_item = serializers.PrimaryKeyRelatedField(queryset=DrugStockItem.objects.none())
    reason = serializers.ChoiceField(choices=StockAdjustment.REASON_CHOICES)
    quantity = serializers.IntegerField(min_value=-1_000_000, max_value=1_000_000)
    note = serializers.CharField(max_length=2000, trim_whitespace=True)
    receipt = serializers.PrimaryKeyRelatedField(
        queryset=StockReceipt.objects.none(), required=False, allow_null=True, default=None
    )
    client_request_id = serializers.UUIDField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The tenant-scoped managers are filtered per request, so bind them here.
        self.fields["stock_item"].queryset = DrugStockItem.objects.all()
        self.fields["receipt"].queryset = StockReceipt.objects.all()


class StockAdjustmentSerializer(serializers.ModelSerializer):
    store = serializers.UUIDField(source="stock_item.store_id", read_only=True)
    drug_name = serializers.SerializerMethodField()
    batch_number = serializers.CharField(source="stock_item.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="stock_item.expiry_date", read_only=True)
    reason_label = serializers.CharField(source="get_reason_display", read_only=True)
    receipt_reference = serializers.CharField(
        source="receipt.reference", read_only=True, default=""
    )
    recorded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = StockAdjustment
        fields = [
            "id",
            "stock_item",
            "store",
            "drug_name",
            "batch_number",
            "expiry_date",
            "reason",
            "reason_label",
            "quantity",
            "note",
            "receipt",
            "receipt_reference",
            "recorded_by_name",
            "recorded_at",
        ]

    def get_drug_name(self, obj):
        return str(obj.stock_item.drug)

    def get_recorded_by_name(self, obj):
        return _person(obj.recorded_by)


class ReturnLineInSerializer(serializers.Serializer):
    stock_item = serializers.PrimaryKeyRelatedField(queryset=DrugStockItem.objects.none())
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["stock_item"].queryset = DrugStockItem.objects.all()


class SupplierReturnInSerializer(serializers.Serializer):
    store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    supplier = serializers.CharField(max_length=200, trim_whitespace=True)
    reference = serializers.CharField(max_length=100, trim_whitespace=True)
    returned_on = serializers.DateField()
    reason = serializers.ChoiceField(choices=SupplierReturn.REASON_CHOICES)
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    receipt = serializers.PrimaryKeyRelatedField(
        queryset=StockReceipt.objects.none(), required=False, allow_null=True, default=None
    )
    client_request_id = serializers.UUIDField()
    lines = ReturnLineInSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["store"].queryset = Store.objects.all()
        self.fields["receipt"].queryset = StockReceipt.objects.all()


class SupplierReturnSerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source="store.name", read_only=True)
    reason_label = serializers.CharField(source="get_reason_display", read_only=True)
    receipt_reference = serializers.CharField(
        source="receipt.reference", read_only=True, default=""
    )
    returned_by_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = SupplierReturn
        fields = [
            "id",
            "store",
            "store_name",
            "supplier",
            "reference",
            "returned_on",
            "reason",
            "reason_label",
            "note",
            "receipt",
            "receipt_reference",
            "returned_by_name",
            "recorded_at",
            "lines",
        ]

    def get_returned_by_name(self, obj):
        return _person(obj.returned_by)

    def get_lines(self, obj):
        # Stored negative on the ledger; shown as the quantity sent back.
        return [
            {
                "id": str(m.id),
                "stock_item": str(m.stock_item_id),
                "drug_name": str(m.stock_item.drug),
                "batch_number": m.stock_item.batch_number,
                "expiry_date": m.stock_item.expiry_date,
                "quantity": -m.quantity,
            }
            for m in obj.lines.all()
        ]


class ProductIngredientSerializer(serializers.ModelSerializer):
    product_label = serializers.CharField(source="product.__str__", read_only=True)
    product_kind = serializers.CharField(source="product.kind", read_only=True)
    ingredient_label = serializers.CharField(source="ingredient.generic_name", read_only=True)
    added_by_name = serializers.SerializerMethodField()
    removed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ProductIngredient
        fields = [
            "id",
            "product",
            "product_label",
            "product_kind",
            "ingredient",
            "ingredient_label",
            "added_by_name",
            "added_at",
            "removed_by_name",
            "removed_at",
            "removal_reason",
        ]

    def get_added_by_name(self, obj):
        return _person(obj.added_by)

    def get_removed_by_name(self, obj):
        return _person(obj.removed_by)


class TransferLineInSerializer(serializers.Serializer):
    stock_item = serializers.PrimaryKeyRelatedField(queryset=DrugStockItem.objects.none())
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["stock_item"].queryset = DrugStockItem.objects.all()


class StockTransferInSerializer(serializers.Serializer):
    from_store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    to_store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    transferred_on = serializers.DateField()
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    client_request_id = serializers.UUIDField()
    lines = TransferLineInSerializer(many=True, allow_empty=False)
    # Issuing a ward's request (apps.pharmacy.requests).
    stock_request = serializers.PrimaryKeyRelatedField(
        queryset=StockRequest.objects.none(), required=False, allow_null=True
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Branch-scoped per request: only stores the caller can open.
        self.fields["from_store"].queryset = Store.objects.all()
        self.fields["to_store"].queryset = Store.objects.all()
        self.fields["stock_request"].queryset = StockRequest.objects.all()


class StockTransferSerializer(serializers.ModelSerializer):
    from_store_name = serializers.CharField(source="from_store.name", read_only=True)
    to_store_name = serializers.CharField(source="to_store.name", read_only=True)
    transferred_by_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = StockTransfer
        fields = [
            "id",
            "from_store",
            "from_store_name",
            "to_store",
            "to_store_name",
            "transferred_on",
            "note",
            "transferred_by_name",
            "recorded_at",
            "stock_request",
            "lines",
        ]

    def get_transferred_by_name(self, obj):
        return _person(obj.transferred_by)

    def get_lines(self, obj):
        # One line per TRANSFER_OUT movement (the matching TRANSFER_IN mirrors it).
        return [
            {
                "id": str(m.id),
                "drug_name": str(m.stock_item.drug),
                "batch_number": m.stock_item.batch_number,
                "expiry_date": m.stock_item.expiry_date,
                "quantity": -m.quantity,
            }
            for m in obj.movements.all()
            if m.movement_type == "TRANSFER_OUT"
        ]


class StockTakeLineSerializer(serializers.ModelSerializer):
    drug_name = serializers.CharField(source="stock_item.drug.__str__", read_only=True)
    batch_number = serializers.CharField(source="stock_item.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="stock_item.expiry_date", read_only=True)
    difference = serializers.IntegerField(read_only=True)
    counted_by_name = serializers.SerializerMethodField()

    class Meta:
        model = StockTakeLine
        fields = [
            "id",
            "stock_item",
            "drug_name",
            "batch_number",
            "expiry_date",
            "expected",
            "counted",
            "difference",
            "note",
            "counted_by_name",
            "counted_at",
        ]

    def get_counted_by_name(self, obj):
        return _person(obj.counted_by)


class StockTakeSerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source="store.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    started_by_name = serializers.SerializerMethodField()
    closed_by_name = serializers.SerializerMethodField()
    lines = StockTakeLineSerializer(many=True, read_only=True)
    to_count = serializers.SerializerMethodField()

    class Meta:
        model = StockTake
        fields = [
            "id",
            "store",
            "store_name",
            "status",
            "status_label",
            "note",
            "started_by_name",
            "started_at",
            "closed_by_name",
            "closed_at",
            "cancel_reason",
            "lines",
            "to_count",
        ]

    def get_started_by_name(self, obj):
        return _person(obj.started_by)

    def get_closed_by_name(self, obj):
        return _person(obj.closed_by)

    def get_to_count(self, obj):
        """While counting: the store's batches with stock or already counted, WITHOUT
        quantities, so the count is blind (the system figure shows once counted)."""
        if obj.status != StockTake.STATUS_OPEN:
            return []
        from django.db.models import Q

        counted = [line.stock_item_id for line in obj.lines.all()]
        batches = (
            DrugStockItem.objects.filter(store=obj.store)
            .filter(Q(quantity_on_hand__gt=0) | Q(pk__in=counted))
            .select_related("drug")
            .order_by("drug__generic_name", "expiry_date")
        )
        return [
            {
                "stock_item": str(b.id),
                "drug_name": str(b.drug),
                "batch_number": b.batch_number,
                "expiry_date": b.expiry_date,
            }
            for b in batches
        ]


def _who(user):
    return (user.get_full_name() or user.email) if user else ""


class ControlledMedicineSerializer(serializers.ModelSerializer):
    drug_label = serializers.CharField(source="drug.__str__", read_only=True)
    marked_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ControlledMedicine
        fields = ["id", "drug", "drug_label", "note", "marked_by_name", "marked_at"]

    def get_marked_by_name(self, obj):
        return _who(obj.marked_by)


class ControlledStockCheckSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    store_name = serializers.CharField(source="store.name", read_only=True)
    requested_by_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ControlledStockCheck
        fields = [
            "id",
            "kind",
            "kind_label",
            "store",
            "store_name",
            "summary",
            "status",
            "status_label",
            "requested_by",
            "requested_by_name",
            "requested_at",
            "decided_by_name",
            "decided_at",
            "decline_reason",
            "result_id",
        ]

    def get_requested_by_name(self, obj):
        return _who(obj.requested_by)

    def get_decided_by_name(self, obj):
        return _who(obj.decided_by)


class StockRequestLineInSerializer(serializers.Serializer):
    drug = serializers.CharField(max_length=32)
    quantity = serializers.IntegerField(min_value=1, max_value=100_000)


class StockRequestInSerializer(serializers.Serializer):
    requesting_store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    supplying_store = serializers.PrimaryKeyRelatedField(queryset=Store.objects.none())
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    client_request_id = serializers.UUIDField()
    lines = StockRequestLineInSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["requesting_store"].queryset = Store.objects.all()
        self.fields["supplying_store"].queryset = Store.objects.all()


class StockRequestSerializer(serializers.ModelSerializer):
    requesting_store_name = serializers.CharField(source="requesting_store.name", read_only=True)
    supplying_store_name = serializers.CharField(source="supplying_store.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    requested_by_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = StockRequest
        fields = [
            "id",
            "requesting_store",
            "requesting_store_name",
            "supplying_store",
            "supplying_store_name",
            "note",
            "status",
            "status_label",
            "requested_by",
            "requested_by_name",
            "requested_at",
            "cancelled_at",
            "cancel_reason",
            "lines",
        ]

    def get_requested_by_name(self, obj):
        return _who(obj.requested_by)

    def get_lines(self, obj):
        return [
            {
                "id": str(ln.pk),
                "drug": ln.drug_id,
                "drug_label": str(ln.drug),
                "quantity": ln.quantity,
                "issued": ln.issued,
                "remaining": max(ln.quantity - ln.issued, 0),
            }
            for ln in obj.lines.all()
        ]
