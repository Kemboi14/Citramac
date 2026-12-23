from rest_framework import serializers

from .models import Admission, Bed, MedicationAdministration, NursingNote, Room, Ward


class WardSerializer(serializers.ModelSerializer):
    bed_count = serializers.SerializerMethodField()

    class Meta:
        model = Ward
        fields = ["id", "name", "branch", "ward_type", "bed_count"]

    def get_bed_count(self, obj):
        return getattr(obj, "bed_count", None) or obj.beds.count()

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter a ward name.")
        return value

    def validate_ward_type(self, value):
        return value.strip()

    def validate(self, attrs):
        # Two wards with the same name at one branch can't be told apart on
        # the bed board or in an admission's "Ward · Bed" label.
        instance = self.instance
        name = attrs.get("name", instance.name if instance else "")
        branch = attrs.get("branch", instance.branch if instance else None)
        clash = Ward.objects.filter(name__iexact=name, branch=branch)
        if instance:
            clash = clash.exclude(pk=instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {"name": [f'There is already a ward called "{name}" at this branch.']}
            )
        return attrs


def _accommodation(kind):
    """The type a bed or room is charged at, with its nightly rate (None when
    the Org Admin hasn't priced it yet)."""
    if kind is None:
        return None
    rate = kind.billing_service.rate
    return {
        "id": str(kind.id),
        "name": kind.name,
        "active": kind.active,
        "rate": None if rate is None else str(rate),
    }


class RoomSerializer(serializers.ModelSerializer):
    accommodation = serializers.SerializerMethodField()
    bed_count = serializers.SerializerMethodField()

    class Meta:
        model = Room
        fields = ["id", "ward", "name", "accommodation_type", "accommodation", "bed_count"]
        validators = []

    def get_accommodation(self, obj):
        return _accommodation(obj.accommodation_type)

    def get_bed_count(self, obj):
        return obj.beds.count()

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Enter a room name.")
        return value

    def validate_accommodation_type(self, value):
        from .accommodation import check_assignable

        if value is not None and (not self.instance or value != self.instance.accommodation_type):
            check_assignable(value)
        return value

    def validate(self, attrs):
        instance = self.instance
        ward = attrs.get("ward", instance.ward if instance else None)
        name = attrs.get("name", instance.name if instance else "")
        if instance and "ward" in attrs and attrs["ward"].pk != instance.ward_id:
            raise serializers.ValidationError(
                {"ward": ["A room can't move to another ward. Add a new room there instead."]}
            )
        clash = Room.objects.filter(ward=ward, name__iexact=name)
        if instance:
            clash = clash.exclude(pk=instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {"name": [f'{ward.name} already has a room "{name}".']}
            )
        return attrs


class BedSerializer(serializers.ModelSerializer):
    occupant_name = serializers.SerializerMethodField()
    room_name = serializers.CharField(source="room.name", read_only=True, default=None)
    # What the bed is charged at: its own type, else its room's.
    accommodation = serializers.SerializerMethodField()

    class Meta:
        model = Bed
        fields = [
            "id",
            "ward",
            "bed_number",
            "status",
            "occupant_name",
            "room",
            "room_name",
            "accommodation_type",
            "accommodation",
        ]
        # The ward + bed number uniqueness is checked in validate() with a
        # message staff can read; the database constraint still backs it.
        validators = []

    def validate_bed_number(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter a bed number.")
        return value

    def get_accommodation(self, obj):
        return _accommodation(obj.effective_type)

    def validate_accommodation_type(self, value):
        from .accommodation import check_assignable

        if value is not None and (not self.instance or value != self.instance.accommodation_type):
            check_assignable(value)
        return value

    def validate(self, attrs):
        instance = self.instance
        ward = attrs.get("ward", instance.ward if instance else None)
        bed_number = attrs.get("bed_number", instance.bed_number if instance else "")
        room = attrs.get("room", instance.room if instance else None)
        if room is not None and ward is not None and room.ward_id != ward.pk:
            raise serializers.ValidationError({"room": [f"{room.name} is not in {ward.name}."]})

        # Admissions show their ward and bed through this row, so moving a bed
        # that has ever held an admission would relocate those past stays to
        # the other ward. Renaming in place (a typo, new signage) is fine.
        if instance and "ward" in attrs and attrs["ward"].pk != instance.ward_id:
            if instance.admissions.exists():
                raise serializers.ValidationError(
                    {
                        "ward": [
                            f"Bed {instance.bed_number} has admission history, so it can't be "
                            "moved to another ward: its past admissions would then show the "
                            "wrong ward. Add a new bed in the other ward instead."
                        ]
                    }
                )

        if ward is not None:
            clash = Bed.objects.filter(ward=ward, bed_number__iexact=bed_number)
            if instance:
                clash = clash.exclude(pk=instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    {"bed_number": [f"{ward.name} already has a bed {bed_number}."]}
                )
        return attrs

    def get_occupant_name(self, obj):
        if obj.status != "OCCUPIED":
            return None
        admission = (
            obj.admissions.filter(status__in=("ADMITTED", "TRANSFERRED"))
            .order_by("-admitted_at")
            .first()
        )
        return admission.patient.get_full_name() if admission else None


class AdmissionSerializer(serializers.ModelSerializer):
    patient_name = serializers.SerializerMethodField()
    bed_label = serializers.SerializerMethodField()
    # The bed's accommodation type and nightly rate, and the nights counted so
    # far by type (apps.ipd_ward.accommodation).
    accommodation = serializers.SerializerMethodField()
    bed_nights = serializers.SerializerMethodField()

    class Meta:
        model = Admission
        fields = [
            "id",
            "patient",
            "patient_name",
            "encounter",
            "bed",
            "bed_label",
            "admitted_by",
            "admitted_at",
            "status",
            "discharged_at",
            "discharge_summary",
            "follow_up_date",
            "admission_type",
            "admission_source",
            "priority",
            "reason_for_admission",
            "clinical_summary",
            "primary_diagnosis",
            "associated_conditions",
            "risk_self_harm",
            "risk_to_others",
            "risk_absconding",
            "risk_medical",
            "observation_level",
            "safety_actions",
            "risk_summary",
            "primary_care_team",
            "consultant",
            "initial_care_priorities",
            "consent_status",
            "consent_at",
            "consent_obtained_by",
            "capacity_assessed",
            "consent_notes",
            "legal_status",
            "legal_order_reference",
            "legal_order_date",
            "legal_review_due_date",
            "authorizing_professional",
            "legal_rationale",
            "oversight_notes",
            "next_of_kin_notification",
            "next_of_kin_notes",
            "handover_note",
            "clinical_priority",
            "episode",
            "consultant_name",
            "patient_citramac_number",
            "legal_status_record",
            "accommodation",
            "bed_nights",
        ]
        # admitted_at is writable: the admission form records the admission date
        # (docs/15-CLINICAL-WORKSPACE-V3.md §1.10); it defaults to now.
        # The legacy discharge_summary / follow_up_date columns are frozen: a
        # discharge is now a signed DischargeSummary (apps.care_pathway), and
        # leaving these writable would let signed content be bypassed by PATCH.
        read_only_fields = [
            "legal_status_record",
            "admitted_by",
            "status",
            "discharged_at",
            "episode",
            "discharge_summary",
            "follow_up_date",
        ]

    consultant_name = serializers.SerializerMethodField()

    def get_accommodation(self, obj):
        return _accommodation(obj.bed.effective_type) if obj.bed_id else None

    def get_bed_nights(self, obj):
        from .accommodation import stay_summary

        return stay_summary(obj)

    patient_citramac_number = serializers.CharField(
        source="patient.citramac_number", read_only=True
    )

    # Owner decision 2026-10-07 (docs/15 §4): the legal basis of an admission is
    # captured when the admission is created. Later updates (a renewed review
    # date, consent changing) are allowed, may not blank a required field, and
    # every change is kept with before/after values by the write-audit signal
    # (apps.sysadmin_audit.signals).
    INVOLUNTARY_REQUIRED = (
        "legal_status",
        "legal_order_reference",
        "legal_order_date",
        "authorizing_professional",
    )

    # Master prompt §7A: once an admission is linked to the episode's LegalStatus,
    # that object is the single store — its category and the legacy legal fields
    # change only through the legal-status workflow (signed forms + decision).
    LEGAL_STATUS_OWNED = (
        "admission_type",
        *INVOLUNTARY_REQUIRED,
        "legal_review_due_date",
        "legal_rationale",
    )

    # Owner decision 2026-11-13: an admission made before the legal-status module
    # (no legal_status_record) keeps its free-text legal basis as recorded — read
    # only, still printed. The one exception is the review due date of a current
    # involuntary inpatient, which still has to be renewed: it can be changed (never
    # blanked), and the write-audit keeps every before/after.
    LEGACY_FROZEN = (*LEGAL_STATUS_OWNED, "oversight_notes")

    def _check_legacy_legal(self, attrs):
        admission = self.instance
        frozen = {}
        for field in self.LEGACY_FROZEN:
            if field not in attrs or attrs[field] == getattr(admission, field):
                continue
            if field == "legal_review_due_date" and (
                admission.admission_type == "INVOLUNTARY" and admission.status == "ADMITTED"
            ):
                if not attrs[field]:
                    frozen[field] = (
                        "The review due date of an involuntary admission can't be removed."
                    )
                continue
            frozen[field] = (
                "Recorded before the legal-status module and kept as recorded; it can't be changed."
            )
        if frozen:
            raise serializers.ValidationError(frozen)

    def validate(self, attrs):
        # Who the admission is about, and the encounter it is, never change:
        # moving it would carry its legal status and record to another client.
        if self.instance is not None:
            for field in ("patient", "encounter"):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError(
                        {field: "This can't be changed on an existing admission."}
                    )
        else:
            encounter = attrs.get("encounter")
            if encounter is not None and encounter.patient_id != attrs["patient"].pk:
                raise serializers.ValidationError(
                    {"encounter": "That encounter belongs to another client."}
                )
        if self.instance is not None and self.instance.legal_status_record_id:
            owned = {
                field: "Set by the client's legal admission status — use Legal & consent."
                for field in self.LEGAL_STATUS_OWNED
                if field in attrs and attrs[field] != getattr(self.instance, field)
            }
            if owned:
                raise serializers.ValidationError(owned)
        elif self.instance is not None:
            self._check_legacy_legal(attrs)
        if self.instance is not None:
            merged = {
                field: attrs.get(field, getattr(self.instance, field))
                for field in ("admission_type", "consent_status", *self.INVOLUNTARY_REQUIRED)
            }
            if merged["admission_type"] == "INVOLUNTARY":
                blanked = {
                    field: "Required for an involuntary admission."
                    for field in self.INVOLUNTARY_REQUIRED
                    if field in attrs and not attrs[field]
                }
                if blanked:
                    raise serializers.ValidationError(blanked)
            elif "consent_status" in attrs and not attrs["consent_status"]:
                raise serializers.ValidationError(
                    {"consent_status": "Record the consent status for a voluntary admission."}
                )
            return attrs
        # Owner decision 2026-10-22 ("legal status first"): a new admission's legal
        # basis is the client's Active legal admission status — the single store
        # (guide.md §5). Voluntary: the signed application and the admitting
        # officer's decision; involuntary: the application, the signed medical
        # recommendation(s) and the decision. No free-text legal basis at create.
        from apps.care_pathway.legal_models import LegalStatus
        from apps.care_pathway.services import open_episode_for

        patient = attrs.get("patient")
        episode = open_episode_for(patient) if patient else None
        ls = LegalStatus.objects.filter(episode=episode).first() if episode else None
        if ls is None or ls.status != "ACTIVE":
            raise serializers.ValidationError(
                {
                    "legal_status_record": "Complete the client's legal admission status first — "
                    "a signed application and the admitting officer's decision (and, for an "
                    "involuntary admission, the signed medical recommendation)."
                }
            )
        requested = attrs.get("admission_type")
        if requested and requested != ls.category:
            raise serializers.ValidationError(
                {
                    "admission_type": f"The client's legal status is {ls.get_category_display().lower()}."
                }
            )
        for field in self.LEGAL_STATUS_OWNED:
            attrs.pop(field, None)
        attrs["admission_type"] = ls.category
        attrs["legal_status_record"] = ls
        if ls.category == "VOLUNTARY" and not attrs.get("consent_status"):
            # The signed voluntary application is the client's consent to admission.
            attrs["consent_status"] = "OBTAINED"
            attrs.setdefault("consent_at", ls.decision_at)
        return attrs

    def get_consultant_name(self, obj):
        if not obj.consultant_id:
            return ""
        user = obj.consultant
        return f"{user.first_name} {user.last_name}".strip() or user.email

    def get_patient_name(self, obj):
        return obj.patient.get_full_name() if obj.patient_id else ""

    def get_bed_label(self, obj):
        return f"{obj.bed.ward.name} / Bed {obj.bed.bed_number}" if obj.bed_id else ""


class MedicationAdministrationSerializer(serializers.ModelSerializer):
    class Meta:
        model = MedicationAdministration
        fields = [
            "id",
            "admission",
            "prescription_item",
            "scheduled_time",
            "status",
            "administered_by",
            "administered_at",
            "notes",
            "early_dose_reason",
        ]
        read_only_fields = ["status", "administered_by", "administered_at", "early_dose_reason"]
        # The ward MAR records doses against an admission; clinic depots have their own route.
        extra_kwargs = {"admission": {"required": True, "allow_null": False}}

    def validate(self, attrs):
        item = attrs.get("prescription_item")
        admission = attrs.get("admission")
        if item is not None and admission is not None:
            from apps.care_pathway.interventions import admission_orders

            if not admission_orders(admission).filter(pk=item.pk).exists():
                raise serializers.ValidationError(
                    {"prescription_item": "This order is not on this admission's MAR."}
                )
            # The order's flags decide the witness and PRN checks at recording.
            attrs["is_prn"] = item.is_prn
            attrs["controlled_drug"] = item.controlled_drug
        return attrs


class NursingNoteSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = NursingNote
        fields = ["id", "admission", "author", "author_name", "shift", "note", "recorded_at"]
        read_only_fields = ["author", "recorded_at"]

    def get_author_name(self, obj):
        user = obj.author
        if not user:
            return ""
        return f"{user.first_name} {user.last_name}".strip() or user.email
