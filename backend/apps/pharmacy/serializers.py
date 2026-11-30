from rest_framework import serializers

from .models import DispenseRecord, DrugStockItem, StockMovement, StockReceipt, Store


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
        ]
        read_only_fields = ["moved_by", "moved_at"]


class DispenseRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = DispenseRecord
        fields = [
            "id",
            "prescription_item",
            "stock_item",
            "quantity_dispensed",
            "dispensed_by",
            "dispensed_at",
        ]
        read_only_fields = ["stock_item", "dispensed_by", "dispensed_at"]


class ReceiptLineInSerializer(serializers.Serializer):
    drug = serializers.CharField(max_length=32)
    batch_number = serializers.CharField(max_length=100, trim_whitespace=True)
    expiry_date = serializers.DateField()
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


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
        fields = ["id", "drug", "drug_name", "batch_number", "expiry_date", "quantity"]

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
