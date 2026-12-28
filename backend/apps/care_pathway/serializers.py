from rest_framework import serializers

from .models import (
    BillingService,
    CarePlan,
    CarePlanActivity,
    CareTask,
    IntakeAssessment,
    InterventionRecord,
    MedicationHistoryEntry,
    OutcomeScore,
)
from .services import user_display


class CareTaskSerializer(serializers.ModelSerializer):
    created_by_name = serializers.SerializerMethodField()
    # The named person the task is assigned to (task_assignees), as an id string.
    assignee = serializers.SerializerMethodField()
    triage_priority = serializers.SerializerMethodField()
    # The care-plan action this task belongs to, and this person's part in it:
    # "lead" (its responsible clinician) or "taking_part".
    care_plan_action = serializers.SerializerMethodField()
    care_plan_role = serializers.SerializerMethodField()

    class Meta:
        model = CareTask
        fields = [
            "id",
            "action_code",
            "action_label",
            "action_detail",
            "owner",
            "assignee",
            "triage_priority",
            "status",
            "created_at",
            "created_by_name",
            "focus_type",
            "due_at",
            "priority",
            "outcome",
            "outcome_note",
            "completed_at",
            "care_plan_action",
            "care_plan_role",
        ]
        read_only_fields = [
            "action_code",
            "action_label",
            "action_detail",
            "owner",
            "created_at",
            "focus_type",
            "triage_priority",
            "due_at",
            "priority",
            "outcome",
            "outcome_note",
            "completed_at",
        ]

    def get_assignee(self, obj):
        return str(obj.assignee_id) if obj.assignee_id else None

    def get_triage_priority(self, obj):
        return obj.triage_encounter.priority if obj.triage_encounter_id else ""

    def get_care_plan_action(self, obj):
        activity = obj.care_plan_activity
        return activity.title if activity is not None else None

    def get_care_plan_role(self, obj):
        activity = obj.care_plan_activity
        if activity is None or not obj.assignee_id:
            return None
        return "lead" if obj.assignee_id == activity.responsible_id else "taking_part"

    def get_created_by_name(self, obj):
        return user_display(obj.created_by)


MSE_FIELDS = {
    "mse_appearance": "appearance",
    "mse_behaviour": "behavior",
    "mse_mood": "mood",
    "mse_affect": "affect",
}


class IntakeAssessmentSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    mse_appearance = serializers.CharField(required=False, allow_blank=True)
    mse_behaviour = serializers.CharField(required=False, allow_blank=True)
    mse_mood = serializers.CharField(required=False, allow_blank=True)
    mse_affect = serializers.CharField(required=False, allow_blank=True)

    def to_representation(self, instance):
        from . import intake_schema
        from .intake import can_view_restricted

        data = super().to_representation(instance)
        for field, mse_field in MSE_FIELDS.items():
            data[field] = getattr(instance.mse, mse_field) if instance.mse_id else ""
        request = self.context.get("request")
        data["sections"] = intake_schema.strip_restricted(
            instance.sections, can_view_restricted(getattr(request, "user", None))
        )
        return data

    class Meta:
        model = IntakeAssessment
        fields = [
            "id",
            "patient",
            "episode",
            "encounter",
            "presenting_concern",
            "history",
            "symptoms",
            "risk_level",
            "risk_notes",
            "mse_appearance",
            "mse_behaviour",
            "mse_mood",
            "mse_affect",
            "mse",
            "gad7_score",
            "phq9_score",
            "formulation",
            "clinical_decision",
            "care_needs",
            "version",
            "status",
            "completeness",
            "section_state",
            "current_section",
            "signed_at",
            "outstanding",
            "author_name",
            "created_at",
        ]
        read_only_fields = [
            "patient",
            "episode",
            "encounter",
            "mse",
            "created_at",
            "version",
            "status",
            "completeness",
            "section_state",
            "current_section",
            "signed_at",
            "outstanding",
        ]

    def validate_gad7_score(self, value):
        if value is not None and value > 21:
            raise serializers.ValidationError("GAD-7 scores range from 0 to 21.")
        return value

    def validate_phq9_score(self, value):
        if value is not None and value > 27:
            raise serializers.ValidationError("PHQ-9 scores range from 0 to 27.")
        return value

    def get_author_name(self, obj):
        return user_display(obj.author)


class OutcomeScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutcomeScore
        fields = [
            "id",
            "instrument",
            "score",
            "items",
            "flags",
            "positive",
            "detail",
            "context",
            "timepoint",
            "note",
            "recorded_at",
            "source_intake",
        ]


class CarePlanActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = CarePlanActivity
        fields = ["id", "title", "goal", "module", "status", "created_at"]
        read_only_fields = ["created_at"]


class CarePlanSerializer(serializers.ModelSerializer):
    activities = serializers.SerializerMethodField()

    def get_activities(self, plan):
        # Declined recommendations stay on record but are not live plan actions.
        return CarePlanActivitySerializer(
            plan.activities.exclude(decision="DECLINED"), many=True
        ).data

    care_coordinator_name = serializers.SerializerMethodField()

    class Meta:
        model = CarePlan
        fields = [
            "id",
            "patient",
            "episode",
            "plan_type",
            "interventions",
            "goals",
            "review_date",
            "care_coordinator",
            "care_coordinator_name",
            "activities",
            "updated_at",
        ]
        read_only_fields = ["patient", "episode", "updated_at"]

    def get_care_coordinator_name(self, obj):
        return user_display(obj.care_coordinator)


class InterventionRecordSerializer(serializers.ModelSerializer):
    """A delivery recorded from an Interventions module. With `module`, billing
    follows the module's tariff line (see intervention_catalogue); without it,
    the caller names the billed service explicitly."""

    provider_name = serializers.SerializerMethodField()
    medical_review = serializers.SerializerMethodField()
    activity_title = serializers.CharField(source="activity.title", read_only=True, default="")
    activity_goal = serializers.CharField(source="activity.goal", read_only=True, default="")
    billing_service_name = serializers.CharField(
        source="billing_service.name", read_only=True, default=None
    )
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False, default=1)

    class Meta:
        model = InterventionRecord
        fields = [
            "id",
            "activity",
            "module",
            "activity_title",
            "activity_goal",
            "performed_at",
            "provider",
            "provider_name",
            "intervention",
            "note",
            "response",
            "outcome",
            "next_action",
            "completes_activity",
            "billable",
            "billing_service",
            "billing_service_name",
            "quantity",
            "voided_at",
            "void_reason",
            "corrections",
            "medical_review",
        ]
        # The provider is whoever records the delivery: naming someone else
        # would attribute care (and a charge) to a clinician who didn't record it.
        read_only_fields = ["provider", "voided_at", "void_reason", "corrections"]
        # Optional for a module record (defaults to the module's name, below).
        extra_kwargs = {"intervention": {"required": False, "allow_blank": True}}

    def get_medical_review(self, obj):
        """A signed medical review's codes, or None (medical_review.py)."""
        fields = ("reason", "physical_cause", "impression", "outcome", "re_review_at")
        review = obj.medical_review
        return {field: review.get(field) for field in fields} if review else None

    def validate_module(self, value):
        from . import intervention_catalogue

        if value and not intervention_catalogue.is_served(value):
            raise serializers.ValidationError("Unknown intervention module.")
        if value == "medical_review":
            raise serializers.ValidationError("Record a medical review on its own form.")
        return value

    def validate(self, attrs):
        from . import intervention_catalogue

        module = attrs.get("module")
        if module:
            if not (attrs.get("note") or "").strip():
                raise serializers.ValidationError({"note": "Add a brief note of what was done."})
            spec = intervention_catalogue.BY_CODE[module]
            chosen = (attrs.get("intervention") or "").strip()
            if not chosen:
                # v4: the sub-intervention chip is optional; the module names the care.
                attrs["intervention"] = spec["display"]
            elif chosen not in spec["options"]:
                raise serializers.ValidationError(
                    {"intervention": "Choose one of this module's interventions."}
                )
            service = intervention_catalogue.billing_service_for(module)
            attrs["billing_service"] = service
            attrs["billable"] = service is not None
        elif not (attrs.get("intervention") or "").strip() and not self.instance:
            raise serializers.ValidationError({"intervention": "Name the intervention delivered."})
        elif attrs.get("billable") and not attrs.get("billing_service"):
            raise serializers.ValidationError(
                {"billing_service": "Choose the billed service for a billable intervention."}
            )
        if attrs.get("completes_activity") and not attrs.get("activity"):
            raise serializers.ValidationError(
                {"completes_activity": "Link a care-plan action to mark it complete."}
            )
        return attrs

    def get_provider_name(self, obj):
        return user_display(obj.provider)


class BillingServiceSerializer(serializers.ModelSerializer):
    rate = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    cost = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    markup_percent = serializers.DecimalField(
        max_digits=7, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    tax_percent = serializers.DecimalField(
        max_digits=7, decimal_places=2, min_value=0, allow_null=True, required=False
    )
    medicine_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    mass = serializers.CharField(required=False, allow_blank=True, max_length=80)
    payer_rates = serializers.SerializerMethodField()
    is_medication = serializers.BooleanField(read_only=True)
    display_name = serializers.CharField(read_only=True)

    class Meta:
        model = BillingService
        fields = [
            "id",
            "code",
            "category",
            "name",
            "display_name",
            "description",
            "medicine_name",
            "mass",
            "is_medication",
            "cost",
            "markup_percent",
            "tax_percent",
            "rate",
            "remarks",
            "active",
            "catalogue_item",
            "payer_rates",
        ]
        read_only_fields = [
            "name",
            "display_name",
            "is_medication",
            "catalogue_item",
            "payer_rates",
        ]

    def get_payer_rates(self, obj):
        rows = (
            obj.payer_codes.filter(active=True)
            .select_related("insurer")
            .order_by("payer", "insurer__name")
        )
        return [
            {
                "payer": row.payer,
                "insurer": str(row.insurer_id) if row.insurer_id else None,
                "insurer_name": row.insurer.name if row.insurer_id else "",
                "payer_code": row.payer_code,
                "rate": str(row.rate) if row.rate is not None else None,
                "requires_preauth": row.requires_preauth,
                "active": row.active,
            }
            for row in rows
        ]

    def validate(self, attrs):
        instance = self.instance
        is_medication = (
            attrs.get("category", instance.category if instance else "") or ""
        ).strip().lower() == "medication"
        medicine_name = attrs.get("medicine_name", instance.medicine_name if instance else "")
        mass = attrs.get("mass", instance.mass if instance else "")
        if is_medication:
            if not str(medicine_name or "").strip():
                raise serializers.ValidationError({"medicine_name": "Enter a medicine name."})
            if not str(mass or "").strip():
                raise serializers.ValidationError({"mass": "Enter a mass, strength or volume."})
        return attrs

    def update(self, instance, validated_data):
        from django.db import IntegrityError

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.sync_medication_name()
        try:
            instance.save()
        except IntegrityError as exc:
            raise serializers.ValidationError(
                {"medicine_name": "A service with this name already exists."}
            ) from exc
        return instance


class MedicationHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MedicationHistoryEntry
        fields = [
            "id",
            "name",
            "drug_code",
            "dose",
            "frequency",
            "route",
            "status",
            "reason",
            "source",
            "started_on",
            "recorded_at",
        ]
        read_only_fields = ["recorded_at"]
