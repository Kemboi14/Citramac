from rest_framework import serializers

from .models import LabOrder, LabResult, LabSpecimen


class LabOrderSerializer(serializers.ModelSerializer):
    # Whether the lab may collect the sample yet (apps.billing.gate); ordering
    # itself is never blocked by payment.
    payment = serializers.SerializerMethodField()

    class Meta:
        model = LabOrder
        fields = [
            "id",
            "encounter",
            "loinc_code",
            "ordered_by",
            "ordered_at",
            "status",
            "priority",
            "reason",
            "cancelled_by",
            "cancelled_at",
            "cancel_reason",
            "payment",
        ]
        # Status follows the workflow (specimen, result, validation, cancel); a
        # PATCH must never be able to mark an order validated or cancelled.
        read_only_fields = [
            "ordered_by",
            "ordered_at",
            "status",
            "cancelled_by",
            "cancelled_at",
            "cancel_reason",
        ]

    def validate_priority(self, value):
        from .workflow import clean_priority

        return clean_priority(value)

    def validate_reason(self, value):
        from .workflow import clean_reason

        return clean_reason(value)

    def get_payment(self, obj):
        from apps.billing.gate import order_clearance

        return order_clearance(lab_order=obj)


class LabSpecimenSerializer(serializers.ModelSerializer):
    class Meta:
        model = LabSpecimen
        fields = [
            "id",
            "lab_order",
            "barcode",
            "specimen_type",
            "collected_by",
            "collected_at",
            "rejected_reason",
            "rejected_note",
            "rejected_by",
            "rejected_at",
        ]
        read_only_fields = [
            "barcode",
            "collected_by",
            "collected_at",
            "rejected_reason",
            "rejected_note",
            "rejected_by",
            "rejected_at",
        ]


class LabResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = LabResult
        fields = [
            "id",
            "lab_order",
            "specimen",
            "result_value",
            "unit",
            "reference_range",
            "is_abnormal",
            "interpretation",
            "recorded_by",
            "recorded_at",
            "is_validated",
            "validated_by",
            "validated_at",
            "supersedes",
            "correction_reason",
            "superseded_by",
        ]
        read_only_fields = [
            "recorded_by",
            "recorded_at",
            "is_validated",
            "validated_by",
            "validated_at",
            "supersedes",
            "correction_reason",
        ]

    superseded_by = serializers.SerializerMethodField()

    def get_superseded_by(self, obj):
        later = getattr(obj, "superseded_by", None)
        return str(later.pk) if later is not None else None

    def validate(self, attrs):
        flag = attrs.get("interpretation")
        if flag:
            attrs["is_abnormal"] = flag != "NORMAL"
        return attrs
