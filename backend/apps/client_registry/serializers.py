from django.conf import settings
from django.db import transaction
from rest_framework import serializers

from .models import (
    AllergyRecord,
    Appointment,
    Attachment,
    ConsentRecord,
    EmergencyContact,
    ErasureRequest,
    InsuranceCoverage,
    Patient,
    PatientAddress,
)


class ConsentRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConsentRecord
        fields = [
            "id",
            "patient",
            "consent_type",
            "granted",
            "decision",
            "purpose",
            "valid_until",
            "consent_text_version",
            "consent_text_snapshot",
            "captured_by",
            "captured_at",
        ]
        read_only_fields = ["patient", "captured_by", "captured_at"]


class ErasureRequestSerializer(serializers.ModelSerializer):
    is_fully_approved = serializers.BooleanField(read_only=True)

    class Meta:
        model = ErasureRequest
        fields = [
            "id",
            "patient",
            "requested_by",
            "reason",
            "status",
            "org_admin_approved_by",
            "org_admin_approved_at",
            "compliance_officer_approved_by",
            "compliance_officer_approved_at",
            "rejection_reason",
            "retention_conflict_detail",
            "completed_at",
            "is_fully_approved",
            "created_at",
        ]
        read_only_fields = [
            "requested_by",
            "status",
            "org_admin_approved_by",
            "org_admin_approved_at",
            "compliance_officer_approved_by",
            "compliance_officer_approved_at",
            "rejection_reason",
            "retention_conflict_detail",
            "completed_at",
            "created_at",
        ]


class EmergencyContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmergencyContact
        fields = ["id", "patient", "name", "relationship", "phone", "email", "address"]
        read_only_fields = ["patient"]


class AllergyRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = AllergyRecord
        fields = [
            "id",
            "patient",
            "substance",
            "reaction",
            "severity",
            "noted_at",
            "verification_status",
            "source",
            "allergy_type",
            "clinical_status",
        ]
        read_only_fields = ["patient"]


class InsuranceCoverageSerializer(serializers.ModelSerializer):
    class Meta:
        model = InsuranceCoverage
        fields = [
            "id",
            "patient",
            "scheme_type",
            "policy_number",
            "corporate_account",
            "sha_verified",
            "sha_member_status",
            "sha_premium_compliant",
            "sha_last_checked_at",
        ]
        read_only_fields = [
            "patient",
            "sha_verified",
            "sha_member_status",
            "sha_premium_compliant",
            "sha_last_checked_at",
        ]


class AttachmentSerializer(serializers.ModelSerializer):
    patient_name = serializers.SerializerMethodField()
    uploaded_by_name = serializers.SerializerMethodField()
    file_size = serializers.SerializerMethodField()
    # The file is never exposed by its storage URL: it is opened through
    # attachments/<id>/preview/ and copied through …/download/ (attachment_access).
    file = serializers.FileField(write_only=True)
    name = serializers.SerializerMethodField()
    content_type = serializers.SerializerMethodField()
    legal_document = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = [
            "id",
            "patient",
            "patient_name",
            "admission",
            "file",
            "file_size",
            "classification",
            "category",
            "document_type",
            "document_date",
            "tags",
            "is_favorite",
            "doc_status",
            "description",
            "uploaded_by",
            "uploaded_by_name",
            "uploaded_at",
            "name",
            "content_type",
            "legal_document",
            "access",
        ]
        read_only_fields = ["uploaded_by", "uploaded_at"]

    # Fixed once uploaded: whose document it is, the admission it belongs to,
    # and the file itself (a signed statutory copy is evidenced by its SHA-256,
    # guide.md 2026-11-19). A wrong file is archived and the right one uploaded.
    FIXED_ON_UPDATE = ("patient", "admission", "file")

    def update(self, instance, validated_data):
        changed = [
            f
            for f in self.FIXED_ON_UPDATE
            if f in validated_data
            and (
                f == "file"
                or getattr(instance, f"{f}_id")
                != getattr(validated_data[f], "pk", validated_data[f])
            )
        ]
        if changed:
            raise serializers.ValidationError(
                {f: "This can't be changed once uploaded." for f in changed}
            )
        if instance.legal_document_id:
            # A signed statutory copy is removed only by its uploader or an Org
            # Admin with a reason (legal_copies.remove), and keeps its name.
            locked = [
                f
                for f in validated_data
                if f not in ("is_favorite", "tags")
                and validated_data[f] != getattr(instance, f, None)
            ]
            if locked:
                raise serializers.ValidationError(
                    {
                        f: "A signed statutory copy can't be changed here; remove it from the "
                        "admission with a reason."
                        for f in locked
                    }
                )
        return super().update(instance, validated_data)

    def get_name(self, obj):
        from .attachment_access import display_name

        return display_name(obj)

    def get_content_type(self, obj):
        from .attachment_access import content_type

        return content_type(obj)

    def get_legal_document(self, obj):
        return str(obj.legal_document_id) if obj.legal_document_id else None

    def get_access(self, obj):
        from .attachment_access import state

        request = self.context.get("request")
        return state(obj, request.user) if request else None

    def validate(self, attrs):
        # `admission` is an optional convenience link (Admission's
        # "Attachments & handover" step) — never let it point at a
        # different patient's admission than the one the file is actually
        # being filed under, cross-tenant or not.
        admission = attrs.get("admission")
        patient = attrs.get("patient") or getattr(self.instance, "patient", None)
        if admission is not None and patient is not None and admission.patient_id != patient.id:
            raise serializers.ValidationError(
                {"admission": "Admission does not belong to the selected patient."}
            )
        return attrs

    def validate_file(self, value):
        """
        Previously unbounded — any authenticated clinician could upload a
        file of any size to patient storage. Caps at the same ceiling as the
        ingress's `proxy-body-size` (infra/k8s/base/ingress.yaml) and the
        platform logo (apps.tenancy.views.LOGO_MAX_SIZE_BYTES) so a scanned
        clinical document or lab report has real headroom.
        """
        if value.size > settings.UPLOAD_MAX_SIZE_BYTES:
            max_mb = settings.UPLOAD_MAX_SIZE_BYTES // (1024 * 1024)
            raise serializers.ValidationError(f"File must be {max_mb}MB or smaller.")
        # Previews are served inline, so only types the viewer renders safely
        # (never HTML or SVG) are taken.
        from apps.accounts.practitioner_profile import file_type_problem

        problem = file_type_problem(value)
        if problem:
            raise serializers.ValidationError(problem)
        return value

    def get_patient_name(self, obj):
        return obj.patient.get_full_name() if obj.patient_id else ""

    def get_uploaded_by_name(self, obj):
        return obj.uploaded_by.get_full_name() if obj.uploaded_by_id else ""

    def get_file_size(self, obj):
        try:
            return obj.file.size
        except (ValueError, OSError):
            return None


class PatientAddressSerializer(serializers.ModelSerializer):
    country_code = serializers.CharField(required=False, allow_blank=True)
    country_name = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = PatientAddress
        fields = [
            "id",
            "purpose",
            "format",
            "po_box_number",
            "street_name",
            "street_number",
            "unit",
            "building_name",
            "city",
            "county",
            "region",
            "postal_code",
            "country_code",
            "country_name",
        ]
        read_only_fields = ["id"]


class PatientListSerializer(serializers.ModelSerializer):
    """Matches the AppSheet reference table columns — docs/03-DESIGN-SYSTEM.md §3.5."""

    age = serializers.IntegerField(source="age_years", read_only=True)
    doctors_name = serializers.SerializerMethodField()

    class Meta:
        model = Patient
        fields = [
            "id",
            "first_name",
            "last_name",
            "middle_other_names",
            "photo",
            "uhid_number",
            "citramac_number",
            "upi",
            "national_id",
            "gender",
            "date_of_birth",
            "age",
            "registered_at",
            "doctors_name",
            "allergy_status",
            "nationality",
            "marital_status",
            "patient_category",
            "contact_phone",
            "contact_email",
            "archived_at",
            "legal_hold",
        ]
        read_only_fields = ["archived_at", "legal_hold"]

    def get_doctors_name(self, obj):
        return obj.doctor.get_full_name() if obj.doctor_id else ""


class PatientDetailSerializer(serializers.ModelSerializer):
    age = serializers.IntegerField(source="age_years", read_only=True)
    emergency_contacts = EmergencyContactSerializer(many=True, read_only=True)
    allergy_records = AllergyRecordSerializer(many=True, read_only=True)
    insurance_coverages = InsuranceCoverageSerializer(many=True, read_only=True)
    addresses = PatientAddressSerializer(
        many=True,
        required=False,
        source="current_addresses",
    )
    doctor_name = serializers.SerializerMethodField()
    registered_by_name = serializers.SerializerMethodField()

    def get_doctor_name(self, obj):
        return obj.doctor.get_full_name() if obj.doctor_id else ""

    def get_registered_by_name(self, obj):
        return obj.registered_by.get_full_name() if obj.registered_by_id else ""

    class Meta:
        model = Patient
        fields = [
            "id",
            "upi",
            "uhid_number",
            "citramac_number",
            "first_name",
            "last_name",
            "middle_other_names",
            "photo",
            "gender",
            "date_of_birth",
            "age",
            "marital_status",
            "nationality",
            "occupation",
            "employment_status",
            "living_with_disability",
            "disability_details",
            "national_id",
            "passport_number",
            "contact_phone",
            "contact_email",
            "address",
            "address_line_2",
            "address_city",
            "county",
            "address_region",
            "address_postal_code",
            "address_country",
            "address_format",
            "addresses",
            "next_of_kin",
            "allergy_status",
            "doctor",
            "doctor_name",
            "registered_at",
            "registered_by",
            "registered_by_name",
            "referral_source",
            "referral_mode",
            "referral_date",
            "patient_category",
            "insurer_details",
            "consent_data_sharing",
            "consent_captured_at",
            "emergency_contacts",
            "allergy_records",
            "insurance_coverages",
            "archived_at",
            "archive_reason",
            "legal_hold",
            "identity_status",
            "identity_description",
            "identity_confirmed_at",
            "preferred_name",
            "pronouns",
            "estimated_age",
            "id_document_type",
            "id_document_number",
            "preferred_language",
            "interpreter",
            "payer",
            "insurer",
        ]
        read_only_fields = [
            "identity_confirmed_at",
            "citramac_number",
            "registered_at",
            "registered_by",
            "archived_at",
            "archive_reason",
            "legal_hold",
        ]

    # Each of these has its own audited flow once the client exists: allergy
    # status (the allergy review, which unlocks prescribing), identity (resolve
    # or merge), national identifiers (verified identifier slices), and consent
    # (ConsentRecord against the facility's wording). A plain PATCH must not
    # change them.
    PROTECTED_ON_UPDATE = (
        "allergy_status",
        "identity_status",
        "upi",
        "uhid_number",
        "consent_data_sharing",
        "consent_captured_at",
    )

    @transaction.atomic
    def update(self, instance, validated_data):
        changed = [
            f
            for f in self.PROTECTED_ON_UPDATE
            if f in validated_data and validated_data[f] != getattr(instance, f)
        ]
        if changed:
            raise serializers.ValidationError(
                {
                    f: "This is changed through its own workflow, not by editing the record."
                    for f in changed
                }
            )
        addresses = validated_data.pop("current_addresses", serializers.empty)
        legacy_fields = {
            field: validated_data.pop(field)
            for field in (
                "address",
                "address_line_2",
                "address_city",
                "county",
                "address_region",
                "address_postal_code",
                "address_country",
                "address_format",
            )
            if field in validated_data
        }
        patient = super().update(instance, validated_data)
        if addresses is not serializers.empty:
            self._apply_addresses(patient, {"addresses": addresses}, require_residential=True)
        elif legacy_fields:
            self._apply_addresses(patient, legacy_fields)
        return patient

    @transaction.atomic
    def create(self, validated_data):
        addresses = validated_data.pop("current_addresses", serializers.empty)
        legacy_fields = {
            field: validated_data.pop(field)
            for field in (
                "address",
                "address_line_2",
                "address_city",
                "county",
                "address_region",
                "address_postal_code",
                "address_country",
                "address_format",
            )
            if field in validated_data
        }
        patient = super().create(validated_data)
        if addresses is not serializers.empty:
            self._apply_addresses(patient, {"addresses": addresses}, require_residential=True)
        elif legacy_fields:
            self._apply_addresses(patient, legacy_fields)
        return patient

    @staticmethod
    def _apply_addresses(patient, payload, *, require_residential=False):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from .addressing import apply_patient_addresses

        try:
            apply_patient_addresses(patient, payload, require_residential=require_residential)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc

    def validate(self, attrs):
        # Name, sex and date of birth became optional at model level for the
        # unidentified / unknown-identity registration tiers (docs/15 §1.4).
        # An identified client created through this endpoint still needs them.
        if self.instance is None:
            identity = attrs.get("identity_status", Patient.IDENTITY_IDENTIFIED)
            if identity == Patient.IDENTITY_IDENTIFIED:
                missing = {
                    field: "This field is required."
                    for field in ("first_name", "last_name", "gender", "date_of_birth")
                    if not attrs.get(field)
                }
                if missing:
                    raise serializers.ValidationError(missing)
        return attrs

    def validate_photo(self, value):
        if value and value.size > settings.AVATAR_MAX_SIZE_BYTES:
            max_mb = settings.AVATAR_MAX_SIZE_BYTES // (1024 * 1024)
            raise serializers.ValidationError(f"Client photo must be {max_mb}MB or smaller.")
        return value


# Where a manually booked appointment's work is done, by its type
# (AppointmentsPage APPOINTMENT_TYPES). `{record}` is the client's record path.
APPOINTMENT_TYPE_LINKS = {
    "psychiatry review": "{record}/interventions?module=psychiatry",
    "medication review": "{record}/interventions?module=psychiatry",
    "individual psychotherapy": "{record}/interventions?module=psychotherapy",
    "family psychotherapy": "{record}/interventions?module=family_psychotherapy",
    "group psychotherapy": "/clinical/psychotherapy/group",
    "outpatient follow-up": "{record}/follow-up",
}


def appointment_link(appointment):
    """The screen where the appointment's work is done: its care-plan action,
    the safety plan for a 72-hour contact, Follow-up for a discharge or other
    follow-up booking, else the module its type names, else the client's
    snapshot. A path only; the screen it opens applies its own access rules."""
    record = f"/clinical/clients/{appointment.patient_id}"
    activity = appointment.care_plan_activity
    if activity is not None and activity.action_key:
        return f"{record}/actions/{activity.action_key}"
    if appointment.reason == "CONTACT_72H":
        return f"{record}/interventions?module=observation_safety"
    if appointment.origin == "DISCHARGE" or appointment.reason:
        return f"{record}/follow-up"
    by_type = APPOINTMENT_TYPE_LINKS.get((appointment.appointment_type or "").strip().lower())
    return by_type.format(record=record) if by_type else f"{record}/snapshot"


class AppointmentSerializer(serializers.ModelSerializer):
    patient_name = serializers.SerializerMethodField()
    link = serializers.SerializerMethodField()
    provider_name = serializers.SerializerMethodField()
    messages = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = [
            "id",
            "patient",
            "patient_name",
            "branch",
            "provider",
            "provider_name",
            "scheduled_for",
            "duration_minutes",
            "location",
            "mode",
            "appointment_type",
            "status",
            "notes",
            "reminder_sent_at",
            "messages",
            "link",
        ]
        read_only_fields = ["reminder_sent_at"]

    def get_link(self, obj):
        return appointment_link(obj)

    def validate_branch(self, value):
        # Only a branch the booking user can see; otherwise a user limited to
        # one branch could book into (or move a client to) another.
        from apps.accounts.access import visible_branch_ids

        request = self.context.get("request")
        if value is None or request is None:
            return value
        allowed = visible_branch_ids(request.user)
        if allowed is not None and str(value.pk) not in allowed:
            raise serializers.ValidationError("You can't book appointments at that branch.")
        return value

    def get_messages(self, obj):
        """What was sent to the client about this appointment, and whether it went."""
        from .appointment_messages import status

        return status(obj) if obj.pk else []

    def get_patient_name(self, obj):
        return obj.patient.get_full_name() if obj.patient_id else ""

    def get_provider_name(self, obj):
        return obj.provider.get_full_name() if obj.provider_id else ""
