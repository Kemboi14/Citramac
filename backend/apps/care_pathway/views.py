"""
Care pathway API — docs/15-CLINICAL-WORKSPACE-V3.md. Every screen of the
approved 2026-10-07 clinical workspace mockup reads and writes through here.
"""

import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Func, Q, Value
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.client_registry.models import (
    AllergyRecord,
    Appointment,
    Attachment,
    ConsentRecord,
    Patient,
)
from apps.clinical_encounter.models import DiagnosisCode
from apps.ipd_ward.models import Admission, Bed
from apps.sysadmin_audit.audit import log_view, write_event
from apps.sysadmin_audit.models import AuditLogEntry
from apps.triage.models import VitalSigns
from config.errors import error_response

from . import (
    against_advice,
    episode_scope,
    ews,
    facility_time,
    findings,
    instruments,
)
from . import intake as intake_service
from . import (
    intake_schema,
    services,
    tools,
    triage_rules,
    triage_v4,
    triage_v5,
)
from .access import clinical_only
from .interventions import is_clinical_staff
from .models import (
    PRIORITY_ORDER,
    BillingService,
    CarePlan,
    CarePlanActivity,
    CareTask,
    ClinicalAlert,
    ConsentTemplate,
    DischargeSummary,
    EpisodeOfCare,
    IntakeAssessment,
    LocalValueSet,
    MedicationHistoryEntry,
    OutcomeScore,
    TriageAssessment,
    TriageEncounter,
)
from .serializers import (
    BillingServiceSerializer,
    CarePlanActivitySerializer,
    CarePlanSerializer,
    CareTaskSerializer,
    IntakeAssessmentSerializer,
    InterventionRecordSerializer,
    MedicationHistorySerializer,
    OutcomeScoreSerializer,
)
from .services import EFFECTIVE_STATUS_LABELS, user_display


def _patient(pk):
    """The client's record. A temporary record merged into an identified client
    opens that client (Patient.link replaced-by): the old emergency number
    still reaches the person, and nothing is written to the merged stub."""
    from apps.client_registry.identity import current_record

    return current_record(get_object_or_404(Patient, pk=pk))


def _triage(pk):
    return get_object_or_404(
        TriageEncounter.objects.select_related("patient", "episode", "encounter"), pk=pk
    )


def _iso(value):
    return value.isoformat() if value else None


def _is_org_admin(user):
    from apps.accounts.access import is_org_admin

    return user.is_superuser or is_org_admin(user)


# ── Terminology ──


class ValueSetsView(APIView):
    """GET care/valuesets/?ids=a,b — the served drop-down lists ($expand)."""

    def get(self, request):
        ids = [i for i in (request.query_params.get("ids") or "").split(",") if i]
        valuesets = LocalValueSet.objects.prefetch_related("concepts")
        if ids:
            valuesets = valuesets.filter(id__in=ids)
        from . import facility_settings

        out = {
            vs.id: {
                "title": vs.title,
                "version": vs.version,
                "concepts": [
                    {"code": c.code, "display": c.display} for c in vs.concepts.all() if c.active
                ],
            }
            for vs in valuesets
        }
        org = getattr(request.user, "organization", None)
        location = out.get(facility_settings.LOCATION_SET)
        if location is not None and org is not None:
            # Meeting 2026-12-18 (item 33): the facility's own waiting areas.
            location["concepts"] = [
                {"code": a["code"], "display": a["display"]}
                for a in facility_settings.waiting_areas(org)
            ]
        return Response(out)


class FacilitySettingsView(APIView):
    """GET / PUT care/facility-settings/ — the organisation's waiting areas and
    default patient category (facility_settings.py). PUT by its Org Admin."""

    def get(self, request):
        from . import facility_settings

        org = request.user.organization
        return Response(facility_settings.payload(org, _is_org_admin(request.user)))

    def put(self, request):
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry

        from . import facility_settings

        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change these settings.")
        org = request.user.organization
        fields = []
        before = {
            "waiting_areas": facility_settings.waiting_areas(org, include_hidden=True),
            "default_patient_category": org.default_patient_category,
        }
        if "waiting_areas" in request.data:
            org.waiting_areas = facility_settings.clean_waiting_areas(
                request.data["waiting_areas"], previous=org.waiting_areas
            )
            fields.append("waiting_areas")
        if "default_patient_category" in request.data:
            org.default_patient_category = facility_settings.clean_default_category(
                request.data["default_patient_category"]
            )
            fields.append("default_patient_category")
        if fields:
            org.facility_settings_changed_by = f"{user_display(request.user)} (Org Admin)"
            org.facility_settings_changed_at = timezone.now()
            org.save(
                update_fields=[
                    *fields,
                    "facility_settings_changed_by",
                    "facility_settings_changed_at",
                    "updated_at",
                ]
            )
            write_event(
                org.id,
                AuditLogEntry.ACTION_UPDATE,
                "Organization",
                org.id,
                {
                    "event": "FACILITY_SETTINGS_CHANGED",
                    "fields": fields,
                    # Organisational configuration, no client data: the values
                    # themselves, so a rename or hide can be traced.
                    "changes": {
                        "waiting_areas": {
                            "from": before["waiting_areas"],
                            "to": facility_settings.waiting_areas(org, include_hidden=True),
                        },
                        "default_patient_category": {
                            "from": before["default_patient_category"],
                            "to": org.default_patient_category,
                        },
                    },
                },
            )
        return Response(facility_settings.payload(org, True))


# ── Registration (doc 15 §1.4) ──


def _emergency_arrival(patient):
    """What the desk recorded when a temporary record arrived — what the person
    resolving identity works from. Registration details, not clinical content."""
    from apps.client_registry.models import EmergencyContact

    if patient.identity_status == Patient.IDENTITY_IDENTIFIED:
        return None
    arrival = (
        TriageEncounter.objects.filter(patient=patient)
        .order_by("arrival_at")
        .values("arrival_at", "found_location", "arrival_referral_info", "identification_notes")
        .first()
    )
    brought_by = patient.emergency_contacts.filter(
        contact_role=EmergencyContact.ROLE_BROUGHT_BY
    ).first()
    return {
        "arrival_at": _iso(arrival["arrival_at"]) if arrival else None,
        "found_location": arrival["found_location"] if arrival else "",
        "arrival_referral_info": arrival["arrival_referral_info"] if arrival else "",
        "identification_notes": arrival["identification_notes"] if arrival else "",
        "brought_by": (
            {
                "name": brought_by.name,
                "relationship": brought_by.relationship,
                "phone": brought_by.phone,
            }
            if brought_by
            else None
        ),
    }


def _registration_row(patient):
    """Registration details only — Front Desk never sees clinical content."""
    from apps.client_registry.addressing import current_addresses

    allergies = ", ".join(
        patient.allergy_records.exclude(verification_status="REFUTED").values_list(
            "substance", flat=True
        )
    )
    next_of_kin = patient.next_of_kin
    return {
        "id": str(patient.id),
        "name": patient.get_full_name(),
        "identity_status": patient.identity_status,
        "identity_label": (
            patient.get_identity_status_display()
            if patient.identity_status != Patient.IDENTITY_IDENTIFIED
            else ""
        ),
        "identity_description": patient.identity_description,
        "citramac_number": patient.citramac_number,
        "first_name": patient.first_name,
        "middle_other_names": patient.middle_other_names,
        "last_name": patient.last_name,
        "preferred_name": patient.preferred_name,
        "pronouns": patient.pronouns,
        "date_of_birth": _iso(patient.date_of_birth),
        "estimated_age": patient.estimated_age,
        "age": patient.age_years,
        "sex": patient.gender,
        "phone": patient.contact_phone,
        # Whether the client is in care now (an open episode) — administrative,
        # so Front Desk can start a new episode for a returning client.
        "in_care": EpisodeOfCare.objects.filter(
            patient=patient, status__in=EpisodeOfCare.OPEN_STATUSES
        ).exists(),
        "next_of_kin": next_of_kin.name if next_of_kin else "",
        "next_of_kin_relationship": next_of_kin.relationship if next_of_kin else "",
        "next_of_kin_relationship_detail": next_of_kin.relationship_detail if next_of_kin else "",
        "next_of_kin_is_guardian": bool(next_of_kin and next_of_kin.is_guardian),
        "guardian_legal_status": next_of_kin.guardian_legal_status if next_of_kin else "",
        "next_of_kin_may_be_informed": bool(next_of_kin and next_of_kin.may_be_informed),
        "next_of_kin_is_power_of_attorney": bool(next_of_kin and next_of_kin.is_power_of_attorney),
        "next_of_kin_phone": next_of_kin.phone if next_of_kin else "",
        "next_of_kin_poa_verified": bool(next_of_kin and next_of_kin.power_of_attorney_verified_at),
        "next_of_kin_poa_attachment_id": (
            str(next_of_kin.power_of_attorney_attachment_id)
            if next_of_kin and next_of_kin.power_of_attorney_attachment_id
            else ""
        ),
        "next_of_kin_poa_verified_at": (
            _iso(next_of_kin.power_of_attorney_verified_at) if next_of_kin else None
        ),
        "next_of_kin_poa_verified_by": (
            user_display(next_of_kin.power_of_attorney_verified_by)
            if next_of_kin and next_of_kin.power_of_attorney_verified_by_id
            else ""
        ),
        "next_of_kin_poa_attachment_name": (
            next_of_kin.power_of_attorney_attachment.file.name.rsplit("/", 1)[-1]
            if next_of_kin and next_of_kin.power_of_attorney_attachment_id
            else ""
        ),
        "referral_source": patient.referral_source,
        # A temporary record awaiting identity resolution.
        "is_temporary": patient.identity_status != Patient.IDENTITY_IDENTIFIED,
        "emergency_arrival": _emergency_arrival(patient),
        "marital_status": patient.marital_status,
        "employment_status": patient.employment_status,
        "occupation": patient.occupation,
        "living_with_disability": patient.living_with_disability,
        "disability_details": patient.disability_details,
        "address": patient.address,
        "address_format": patient.address_format,
        **{field: getattr(patient, field) for field in services.ADDRESS_FIELDS},
        "address_line_2": patient.address_line_2,
        "address_city": patient.address_city,
        "county": patient.county,
        "address_region": patient.address_region,
        "address_postal_code": patient.address_postal_code,
        "address_country": patient.address_country,
        "addresses": current_addresses(patient),
        "id_document_type": patient.id_document_type,
        "id_document_number": patient.id_document_number or patient.national_id,
        "preferred_language": patient.preferred_language,
        "interpreter": patient.interpreter,
        "allergy_status": patient.allergy_status,
        "allergy_details": allergies,
        "payer": patient.payer,
        "insurer": str(patient.insurer_id) if patient.insurer_id else "",
        "insurer_name": patient.insurer.name if patient.insurer_id else "",
        "identifiers": [
            {"kind": i.kind, "value": i.value, "superseded": bool(i.superseded_at)}
            for i in patient.identifiers.all()
        ],
    }


# A phone number compared on its digits, without the 0 / 254 prefix, so
# "0712 345 678", "+254712345678" and "712345678" are the same number.
_PHONE_PREFIX = re.compile(r"^(?:254|0)")
_PHONE_MIN_DIGITS = 6


def _phone_core(text):
    digits = re.sub(r"\D", "", text)
    return _PHONE_PREFIX.sub("", digits) if len(digits) >= _PHONE_MIN_DIGITS else ""


def _search_term(term):
    """One word of the search, against every registration field."""
    match = (
        Q(identifiers__value__iexact=term)
        | Q(first_name__icontains=term)
        | Q(last_name__icontains=term)
        | Q(middle_other_names__icontains=term)
        | Q(preferred_name__icontains=term)
        | Q(identity_description__icontains=term)
        | Q(contact_phone__icontains=term)
        | Q(national_id__icontains=term)
        | Q(id_document_number__icontains=term)
        | Q(citramac_number__icontains=term)
        | Q(uhid_number__icontains=term)
    )
    core = _phone_core(term)
    return match | Q(phone_digits__contains=core) if core else match


class RegistrationSearchView(APIView):
    """Find an existing client from Registration: name (any words, any order),
    phone in any format, national ID, document number, CITRAMAC / UHID number
    or a registry identifier. Every word must match some field; the whole query
    also matches an identifier exactly. Registration details only."""

    def get(self, request):
        q = " ".join((request.query_params.get("q") or "").split())
        if not q:
            return Response({"results": []})
        words = Q()
        for term in q.split(" "):
            words &= _search_term(term)
        whole = Q(identifiers__value__iexact=q) | Q(national_id__iexact=q)
        core = _phone_core(q)
        if core:
            whole |= Q(phone_digits__contains=core)
        patients = (
            Patient.objects.filter(archived_at__isnull=True, merged_into__isnull=True)
            .annotate(
                phone_digits=Func(
                    F("contact_phone"),
                    Value(r"\D"),
                    Value(""),
                    Value("g"),
                    function="regexp_replace",
                )
            )
            .filter(words | whole)
            .select_related("next_of_kin")
            .distinct()
            .order_by("-registered_at")[:6]
        )
        return Response({"results": [_registration_row(p) for p in patients]})


class AddressConfigurationView(APIView):
    def get(self, request):
        from apps.client_registry.addressing import address_configuration

        return Response(address_configuration())


class RegistrationNewEpisodeView(APIView):
    """POST {client_request_id}: a returning client arrives — open a new episode
    of care and its triage straight from Registration search, without editing
    their details (owner, 2026-12-03). Front Desk may do it; the answer carries
    no clinical content. If the client is already in care, their open triage is
    returned (or a new arrival opened in that episode)."""

    def post(self, request, patient_id):
        patient = _patient(patient_id)
        had_open = EpisodeOfCare.objects.filter(
            patient=patient, status__in=EpisodeOfCare.OPEN_STATUSES
        ).exists()
        te = services.start_new_triage(
            request.user, patient, request.data.get("client_request_id"), at_registration=True
        )
        return Response(
            {
                "triage_encounter_id": str(te.id),
                "patient_id": str(patient.id),
                "episode_started": not had_open,
                "open_triage": is_clinical_staff(request.user),
            },
            status=status.HTTP_201_CREATED,
        )


class DuplicateCheckView(APIView):
    """Pre-submit duplicate check: exact identifier hits and probable matches.
    Registration details only, so Front Desk may call it. With
    `exclude_patient_id` (a temporary record being identified) only identified
    clients are offered — the records it can be merged into."""

    def post(self, request):
        from apps.client_registry import identity as identity_service

        data = request.data
        kind = identity_service.DOCUMENT_KIND.get(data.get("id_document_type"))
        identifiers = {}
        if kind and data.get("id_document_number"):
            identifiers[kind] = str(data["id_document_number"]).strip()
        if data.get("unhcr_number"):
            identifiers["UNHCR"] = str(data["unhcr_number"]).strip()
        if data.get("sha_member_number"):
            identifiers["SHA_MEMBER"] = str(data["sha_member_number"]).strip()
        matches = identity_service.find_duplicates(
            request.user.organization_id,
            identifiers=identifiers,
            last_name=services._names_from(data)[2],
            date_of_birth=data.get("date_of_birth") or None,
            gender=data.get("sex") or "",
            phone=data.get("phone") or "",
            exclude_patient_id=data.get("exclude_patient_id") or None,
        )
        if data.get("exclude_patient_id"):
            matches = [
                m for m in matches if m["patient"].identity_status == Patient.IDENTITY_IDENTIFIED
            ]
        return Response(
            {
                "matches": [
                    {
                        "match": item["match"],
                        "reason": item["reason"],
                        "client": _registration_row(item["patient"]),
                    }
                    for item in matches
                    if item["visible"]
                ],
                # Exact identifier matches at a branch this user can't see:
                # where, and nothing about the person (2026-12-03).
                # The identifier the clerk typed is echoed back so they can
                # quote it to bring the client in (bring-to-branch).
                "elsewhere": [
                    {
                        **identity_service.registered_elsewhere(item),
                        "reason": item["reason"],
                        "identifier_value": identifiers.get(item.get("kind"), ""),
                    }
                    for item in matches
                    if not item["visible"]
                ],
            }
        )


class BringIntoBranchView(APIView):
    """Bring a client registered at another branch into the working branch,
    by an exact identifier and a reason (2026-12-03). Returns their
    registration row, now visible here."""

    def post(self, request):
        from apps.client_registry import identity as identity_service

        patient = identity_service.bring_into_branch(
            request.user,
            request.data.get("kind") or "",
            request.data.get("value") or "",
            request.data.get("reason") or "",
        )
        return Response(_registration_row(patient), status=status.HTTP_200_OK)


class RegistrationView(APIView):
    def post(self, request):
        te = services.register_arrival(request.user, request.data)
        # Opening the encounter starts triage under the viewer, so only
        # clinical staff are sent there; front desk returns to the worklist.
        return Response(
            {
                "triage_encounter_id": str(te.id),
                "patient_id": str(te.patient_id),
                "open_triage": is_clinical_staff(request.user),
            },
            status=status.HTTP_201_CREATED,
        )


class RegistrationDetailsView(APIView):
    """One client's registration details: read them into the Registration form,
    and correct them in place without opening a triage encounter."""

    def get(self, request, patient_id):
        patient = _patient(patient_id)
        log_view(patient)
        return Response(_registration_row(patient))

    def patch(self, request, patient_id):
        patient = services.update_registration(request.user, _patient(patient_id), request.data)
        patient.refresh_from_db()
        return Response(_registration_row(patient))


class PowerOfAttorneyVerificationView(APIView):
    @transaction.atomic
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        contact = patient.next_of_kin
        if contact is None:
            raise ValidationError({"next_of_kin": "Add a next of kin before recording POA."})

        verified = request.data.get("verified")
        changed = False
        if verified in (True, "true", "True", "1", 1):
            if not contact.is_power_of_attorney:
                raise ValidationError(
                    {
                        "next_of_kin": "Record that this next of kin holds power of attorney "
                        "before verifying it."
                    }
                )
            try:
                attachment_id = uuid.UUID(str(request.data.get("attachment_id") or ""))
            except ValueError:
                attachment_id = None
            attachment = (
                attachment_id
                and Attachment.objects.filter(
                    pk=attachment_id,
                    patient=patient,
                    organization_id=patient.organization_id,
                    category="OTHER",
                    document_type__iexact="Power of Attorney",
                    doc_status="ACTIVE",
                ).first()
            )
            if attachment is None:
                raise ValidationError(
                    {
                        "attachment_id": "Upload an active Power of Attorney document "
                        "to this client's record first."
                    }
                )
            if (
                contact.power_of_attorney_attachment_id != attachment.pk
                or contact.power_of_attorney_verified_at is None
            ):
                contact.power_of_attorney_attachment = attachment
                contact.power_of_attorney_verified_at = timezone.now()
                contact.power_of_attorney_verified_by = request.user
                contact.save(
                    update_fields=[
                        "power_of_attorney_attachment",
                        "power_of_attorney_verified_at",
                        "power_of_attorney_verified_by",
                        "updated_at",
                    ]
                )
                changed = True
        elif verified in (False, "false", "False", "0", 0):
            if contact.power_of_attorney_attachment_id or contact.power_of_attorney_verified_at:
                contact.power_of_attorney_attachment = None
                contact.power_of_attorney_verified_at = None
                contact.power_of_attorney_verified_by = None
                contact.save(
                    update_fields=[
                        "power_of_attorney_attachment",
                        "power_of_attorney_verified_at",
                        "power_of_attorney_verified_by",
                        "updated_at",
                    ]
                )
                changed = True
        else:
            raise ValidationError({"verified": "Choose whether the POA instrument is verified."})

        if changed:
            write_event(
                patient.organization_id,
                AuditLogEntry.ACTION_UPDATE,
                "client_registry.emergencycontact",
                contact.pk,
                {
                    "power_of_attorney_verified": bool(contact.power_of_attorney_verified_at),
                    "attachment_id": (
                        str(contact.power_of_attorney_attachment_id)
                        if contact.power_of_attorney_attachment_id
                        else None
                    ),
                },
            )
        patient.refresh_from_db()
        return Response(_registration_row(patient))


class ResolveIdentityView(APIView):
    def post(self, request, patient_id):
        patient = get_object_or_404(Patient, pk=patient_id)
        if patient.merged_into_id:
            raise ValidationError({"detail": "This temporary record has already been merged."})
        patient = services.resolve_identity(request.user, patient, request.data)
        patient.refresh_from_db()  # typed values (dates) for the row, not request strings
        return Response(_registration_row(patient))


def _merge_row(merge, user):
    from apps.client_registry.identity import may_unmerge

    reversal = getattr(merge, "reversal", None)
    return {
        "id": str(merge.id),
        "temporary": {
            "id": str(merge.temporary_id),
            "citramac_number": merge.temporary.citramac_number,
            "description": merge.temporary.identity_description,
        },
        "surviving": {
            "id": str(merge.surviving_id),
            "name": merge.surviving.get_full_name(),
            "citramac_number": merge.surviving.citramac_number,
        },
        "merged_by": user_display(merge.merged_by),
        "merged_at": _iso(merge.merged_at),
        "reason": merge.reason,
        "records_moved": len(merge.moved_rows),
        "reversed": (
            {
                "by": user_display(reversal.reversed_by),
                "at": _iso(reversal.reversed_at),
                "reason": reversal.reason,
                "not_restored": len(reversal.not_restored),
            }
            if reversal
            else None
        ),
        "can_reverse": reversal is None and may_unmerge(user),
    }


class PatientMergesView(APIView):
    """Merges into or out of this record (apps.client_registry PatientMerge)."""

    def get(self, request, patient_id):
        from apps.client_registry.models import PatientMerge

        patient = get_object_or_404(Patient, pk=patient_id)
        merges = PatientMerge.objects.filter(
            Q(temporary=patient) | Q(surviving=patient)
        ).select_related("temporary", "surviving", "merged_by", "reversal__reversed_by")
        return Response({"results": [_merge_row(m, request.user) for m in merges]})


class ReverseMergeView(APIView):
    """Org Admin: put a wrong merge back — every row it moved returns to the
    temporary record (apps.client_registry.identity.unmerge_patients)."""

    def post(self, request, merge_id):
        from apps.client_registry import identity as identity_service
        from apps.client_registry.models import PatientMerge

        merge = get_object_or_404(PatientMerge, pk=merge_id)
        identity_service.unmerge_patients(request.user, merge, request.data.get("reason"))
        merge = PatientMerge.objects.select_related(
            "temporary", "surviving", "merged_by", "reversal__reversed_by"
        ).get(pk=merge.pk)
        return Response(_merge_row(merge, request.user))


# ── Triage (doc 15 §1.5–§1.7) ──


def _worklist_row(item):
    te = item["te"]
    patient = te.patient
    return {
        "id": str(te.id),
        "patient_id": str(patient.id),
        "name": patient.get_full_name(),
        "citramac_number": patient.citramac_number,
        "mrn": patient.uhid_number,
        "setting": "INPATIENT" if services.current_admission(patient) else "OUTPATIENT",
        "status": item["status"],
        "status_label": EFFECTIVE_STATUS_LABELS[item["status"]],
        "due_at": _iso(item["due_at"]),
        "is_overdue": item["is_overdue"],
        "recheck_overdue": item.get("recheck_overdue", False),
        "wait_minutes": item["wait_minutes"],
        "visit_number": te.visit_number,
        "triage_version": te.triage_version,
        "last_triaged_at": _iso(te.last_triaged_at),
        "priority": te.priority,
    }


def _evaluate(answers, labels, te=None):
    """Each answer set is evaluated by the rule set of its schema: v5, v4, or
    (anything else) the v3 rules (triage_rules.py). With the triage encounter,
    a v5 evaluation also lists the recommended assessments still pending."""
    from . import priority_actions
    from .triage_sign_v4 import _plan, signing_tasks

    if triage_v5.is_v5(answers):
        from . import approved_assessments

        result = triage_v5.evaluate(answers, labels, approved_assessments.names())
        cleaned = triage_v5.clean_answers(answers)
        result["signing_tasks"] = signing_tasks(cleaned, labels, triage_v5, te)
        # The answers signing will ask for, as they stand now, so the form can stop
        # a step from being left with one unanswered and point at it.
        result["required_missing"] = [
            {"key": key, "message": message}
            for message, key in triage_v5.required_problems(cleaned)
        ]
        if te is not None:
            result["pending_recommendations"] = priority_actions.pending_recommendations(
                te,
                result.get("recommended_actions") or [],
                labels,
                _plan(cleaned, labels, triage_v5, te),
            )
        return result
    if triage_v4.is_v4(answers):
        result = triage_v4.evaluate(answers, labels)
        result["signing_tasks"] = signing_tasks(
            triage_v4.clean_answers(answers), labels, triage_v4, te
        )
        return result
    return triage_rules.evaluate(answers, labels)


class TriageWorklistView(APIView):
    def get(self, request):
        items = services.triage_worklist()
        return Response(
            {
                "results": [_worklist_row(i) for i in items],
                "overdue_count": sum(1 for i in items if i["is_overdue"]),
            }
        )


def _assessment_payload(assessment):
    if assessment is None:
        return None
    return {
        "id": str(assessment.id),
        "version": assessment.version,
        "status": assessment.status,
        "answers": assessment.answers,
        "findings": assessment.findings,
        "alerts": assessment.alerts,
        "recommendation": assessment.recommendation,
        "recommendation_reasons": assessment.recommendation_reasons,
        "final_priority": assessment.final_priority,
        "decision": assessment.decision,
        "override_reason": assessment.override_reason,
        "retriage_reason": assessment.retriage_reason,
        "rules_version": assessment.rules_version,
        "tasks": assessment.tasks_snapshot,
        "draft_saved_at": _iso(assessment.draft_saved_at),
        "signed_at": _iso(assessment.signed_at),
        "signed_by": user_display(assessment.signed_by),
    }


def _recheck_payload(recheck):
    if recheck is None:
        return None
    return {
        "id": str(recheck.id),
        "version": recheck.version,
        "status": recheck.status,
        "change_since_last_check": recheck.change_since_last_check,
        "distress_behaviour": recheck.distress_behaviour,
        "observations": recheck.observations,
        "note": recheck.note,
        "draft_saved_at": _iso(recheck.draft_saved_at),
        "signed_at": _iso(recheck.signed_at),
        "signed_by": user_display(recheck.signed_by),
    }


class TriageEncounterView(APIView):
    """Everything the triage / re-check screen needs in one call."""

    @clinical_only()
    def get(self, request, pk):
        te = _triage(pk)
        log_view(te)
        draft = services.current_triage_draft(te)
        signed = te.assessments.filter(status="COMPLETED").first()
        labels = services.concept_labels()
        answers = draft.answers if draft else {}
        editable = te.status in (TriageEncounter.STATUS_AWAITING, TriageEncounter.STATUS_IN_TRIAGE)
        # New and in-progress triages use the v5 rule set (a draft started on v4
        # opens on v5: what the two share is kept, v4-only answers are not); a
        # signed record keeps the rule set it was signed under (the screen reads
        # its stored result).
        record = signed.answers if signed else answers
        if editable:
            rules = triage_v5
        elif triage_v5.is_v5(record):
            rules = triage_v5
        elif triage_v4.is_v4(record):
            rules = triage_v4
        else:
            rules = None
        if rules is not None:
            answers = {**rules.DEFAULT_ANSWERS, **answers, "schema": rules.SCHEMA}
        return Response(
            {
                "id": str(te.id),
                "patient_id": str(te.patient_id),
                "episode_id": str(te.episode_id),
                "status": te.effective_status,
                "status_label": EFFECTIVE_STATUS_LABELS[te.effective_status],
                "visit_number": te.visit_number,
                "arrival_at": _iso(te.arrival_at),
                "due_at": _iso(te.due_at),
                "wait_minutes": max(0, int((timezone.now() - te.arrival_at).total_seconds() // 60)),
                "presenting_concern": te.presenting_concern,
                "referral_source": te.referral_source,
                "priority": te.priority,
                "triage_version": te.triage_version,
                "last_triaged_at": _iso(te.last_triaged_at),
                "last_triaged_by": user_display(te.last_triaged_by),
                "next_recheck_at": _iso(te.next_recheck_at),
                "triage_started_at": _iso(te.triage_started_at),
                "clinician": user_display(request.user),
                "tenant_location": request.user.organization.name,
                "defaults": rules.DEFAULT_ANSWERS if rules else triage_rules.DEFAULT_ANSWERS,
                "schema": rules.SCHEMA if rules else "v3",
                "draft": _assessment_payload(draft),
                "signed": _assessment_payload(signed),
                "evaluation": _evaluate(answers, labels, te),
                "tasks": CareTaskSerializer(
                    te.tasks.select_related("care_plan_activity"), many=True
                ).data,
                "recheck_draft": _recheck_payload(services.current_recheck_draft(te)),
                "rechecks": [_recheck_payload(r) for r in te.rechecks.filter(status="COMPLETED")],
                # Every signed version of this triage, newest first (a re-triage is a
                # new version; the earlier one is kept exactly as signed).
                "versions": [
                    {
                        "id": str(a.id),
                        "version": a.version,
                        "final_priority": a.final_priority,
                        "signed_at": _iso(a.signed_at),
                        "signed_by": user_display(a.signed_by),
                        "retriage_reason": a.retriage_reason,
                    }
                    for a in te.assessments.filter(status="COMPLETED").select_related("signed_by")
                ],
                "retriage_reason": te.retriage_reason,
            }
        )


class TriageStartView(APIView):
    @clinical_only()
    def post(self, request, pk):
        te = services.start_triage(_triage(pk), request.user)
        return Response({"status": te.effective_status})


class TriageDraftView(APIView):
    @clinical_only()
    def put(self, request, pk):
        te = _triage(pk)
        answers = request.data.get("answers") or {}
        draft = services.save_triage_draft(te, request.user, answers)
        return Response(
            {
                "draft_saved_at": _iso(draft.draft_saved_at),
                "evaluation": _evaluate(answers, services.concept_labels(), te),
            }
        )


class TriageFacilityLookupView(APIView):
    """Section H referral, in or out: the facility's official name from the DHA
    Facility Registry by FR code. When the registry can't be reached the
    clinician types the name, and the screen says it was not verified."""

    def get(self, request, pk):
        from apps.dha_interop import registries

        te = _triage(pk)
        fr_code = request.query_params.get("fr_code")
        try:
            found = registries.lookup_facility(te.organization_id, fr_code)
        except registries.RegistryError as exc:
            return error_response(
                "registry_refused",
                exc.message,
                # A missing code is the clinician's to fix; anything else is the registry.
                http_status=(
                    status.HTTP_400_BAD_REQUEST
                    if exc.field
                    else status.HTTP_503_SERVICE_UNAVAILABLE
                ),
                fields={exc.field: [exc.message]} if exc.field else None,
            )
        return Response({"match": found})


class TriageEvaluateView(APIView):
    def post(self, request, pk):
        te = _triage(pk)
        return Response(_evaluate(request.data.get("answers") or {}, services.concept_labels(), te))


class TriageSignView(APIView):
    @clinical_only()
    def post(self, request, pk):
        te = _triage(pk)
        assessment = services.sign_triage(te, request.user, request.data)
        return Response(_assessment_payload(assessment), status=status.HTTP_201_CREATED)


class TaskOwnersView(APIView):
    """The drop-down every triage task is assigned from: named clinical staff.
    `?triage=<id>` narrows it to staff who can open that triage's branch."""

    def get(self, request):
        from . import task_assignees, triage_care_plan

        te = _triage(request.query_params["triage"]) if request.query_params.get("triage") else None
        payload = {"people": task_assignees.people(request.user.organization_id, te)}
        if te is not None:
            # Section N: who may lead each action that needs a scope of practice.
            payload["lead_scope"] = triage_care_plan.lead_scope(te)
        return Response(payload)


class TriageTasksView(APIView):
    """Section N "Register as tasks". Each ticked action names one or more
    clinical staff (`assignees`, the first is the lead; a single `assignee` is
    still accepted). Everyone named gets their own Task (owner decision
    2026-12-01). An action with a care-plan home records the lead as its
    responsible clinician and the others as taking part (triage_care_plan)."""

    @clinical_only()
    def post(self, request, pk):
        from . import task_assignees, task_notify, triage_care_plan, triage_psychiatric_review

        te = _triage(pk)
        rows = request.data.get("tasks")
        if not isinstance(rows, list) or not rows:
            return Response(
                {"tasks": "Tick at least one action and assign each one to a named person."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        task_status = request.data.get("status") or "INITIATED"
        if task_status not in ("INITIATED", "PENDING"):
            # A registered task is work still to do; whoever does it marks it done.
            return Response(
                {"status": "A new task is not started or in progress, never already done."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        labels = services.concept_labels()
        scopes = triage_care_plan.lead_scope(te)
        planned = []
        for row in rows:
            code = (row or {}).get("action") if isinstance(row, dict) else None
            label = labels.get(("triage-action", code))
            if not label:
                return Response(
                    {"tasks": "One of the actions is not a triage action."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raw_detail = row.get("detail")
            if raw_detail is not None and not isinstance(raw_detail, str):
                return Response(
                    {"tasks": "Action detail must be text."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            detail = (raw_detail or "").strip()
            if detail and code != "other":
                return Response(
                    {"tasks": "Only the Other action accepts a description."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if request.data.get("schema") == "v5" and code == "other" and not detail:
                return Response(
                    {"tasks": "Describe the other action before registering it."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            wanted = row.get("assignees")
            if wanted is None:
                wanted = [row.get("assignee")]
            if not isinstance(wanted, list) or not wanted:
                return Response(
                    {"tasks": f"Assign “{label}” to a named person from the list."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(wanted) > task_assignees.MAX_PER_ACTION:
                return Response(
                    {
                        "tasks": f"Assign “{label}” to at most "
                        f"{task_assignees.MAX_PER_ACTION} people."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            people = []
            for raw in dict.fromkeys(str(w or "").strip() for w in wanted):
                person = task_assignees.resolve(te.organization_id, te, raw)
                if person is None:
                    return Response(
                        {"tasks": f"Assign “{label}” to named people from the list."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                people.append(person)
            problem = triage_care_plan.lead_error(te, code, people[0]["id"], label, scopes)
            if problem:
                return Response({"tasks": problem}, status=status.HTTP_400_BAD_REQUEST)
            planned.append((code, label, people, detail))

        def plain_task(code, label, person, detail):
            return CareTask.objects.create(
                organization_id=te.organization_id,
                patient=te.patient,
                triage_encounter=te,
                action_code=code,
                action_label=label,
                action_detail=detail,
                owner=person["name"][:150],
                assignee_id=person["id"],
                status=task_status,
                created_by=request.user,
            )

        created = []
        groups = []
        with transaction.atomic():
            for code, label, people, detail in planned:
                lead, *others = people
                if code == triage_psychiatric_review.ACTION_CODE:
                    # One coded-outcome review per triage, held by the lead; the
                    # others get ordinary tasks for the same action.
                    lead_task, was_created = triage_psychiatric_review.register(
                        te, request.user, lead, task_status, label
                    )
                else:
                    lead_task, was_created = plain_task(code, label, lead, detail), True
                other_tasks = [plain_task(code, label, p, detail) for p in others]
                if was_created:
                    created.append(lead_task)
                created += other_tasks
                groups.append((lead_task, other_tasks))
            triage_care_plan.link_registered_tasks(te, groups, request.user)
        by_person = {}
        for task in created:
            by_person.setdefault(str(task.assignee_id), []).append(task)
        for assignee_id, tasks in by_person.items():
            task_notify.tasks_assigned(te, tasks, request.user, assignee_id=assignee_id)
        return Response(
            CareTaskSerializer(te.tasks.select_related("care_plan_activity"), many=True).data,
            status=status.HTTP_201_CREATED,
        )


class CareTaskView(APIView):
    def patch(self, request, pk):
        from . import psychiatric_review, triage_psychiatric_review

        task = get_object_or_404(CareTask, pk=pk)
        # A cancelled task ended with its episode (episode_close.py); it is
        # never reopened, and only an episode's close cancels a task.
        if task.status == "CANCELLED":
            raise ValidationError(
                {"status": "This task was cancelled when its episode ended and cannot change."}
            )
        if request.data.get("status") == "CANCELLED":
            raise ValidationError({"status": "A task is cancelled only when its episode ends."})
        if task.focus_type == psychiatric_review.FOCUS:
            # A psychiatric review is completed with its outcome, never by a bare status.
            from apps.accounts.access import has_permission

            if not has_permission(request.user, "clinical.care.record"):
                raise PermissionDenied("Only clinical staff record a psychiatric review outcome.")
            if request.data.get("status") != "COMPLETED":
                raise ValidationError({"status": "Record the outcome to complete this review."})
            psychiatric_review.complete(
                task, request.user, request.data.get("outcome"), request.data.get("outcome_note")
            )
            return Response(CareTaskSerializer(task).data)
        if task.focus_type == triage_psychiatric_review.FOCUS:
            from apps.accounts.access import has_permission

            if not has_permission(request.user, "clinical.care.record"):
                raise PermissionDenied("Only clinical staff can update a psychiatric review task.")
            triage_psychiatric_review.set_status(task, request.user, request.data.get("status"))
            return Response(CareTaskSerializer(task).data)
        from . import psychiatric_review_request

        if task.focus_type == psychiatric_review_request.FOCUS:
            raise ValidationError(
                {"status": "Use the psychiatric review inbox to start or complete this task."}
            )
        from . import allergy_review, legal_status, medical_review

        if task.focus_type == allergy_review.FOCUS:
            # Done by confirming, refuting or resolving the allergy, so the record
            # and the review never disagree.
            raise ValidationError(
                {"status": "Confirm or refute the suspected allergy on the Allergies page."}
            )
        if task.focus_type == medical_review.RE_REVIEW_FOCUS:
            raise ValidationError({"status": "Sign the medical review to complete this task."})
        if task.focus_type == legal_status.TASK_FOCUS:
            # Legal-status tasks are completed through Legal & consent, which
            # writes the LegalStatus event; a bare status change would skip it.
            raise ValidationError(
                {"status": "Complete this task from the client's Legal & consent view."}
            )
        serializer = CareTaskSerializer(task, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        done = serializer.validated_data.get("status", task.status) == "COMPLETED"
        if done and task.status != "COMPLETED":
            serializer.save(completed_at=timezone.now(), completed_by=request.user)
        elif not done and task.status == "COMPLETED":
            serializer.save(completed_at=None, completed_by=None)
        else:
            serializer.save()
        return Response(serializer.data)


class IntakeRiskTaskFhirView(APIView):
    """Read-time FHIR R4 representation of a signed intake follow-up Task."""

    @clinical_only()
    def get(self, request, pk):
        from . import intake_risk_tasks

        task = get_object_or_404(
            CareTask.objects.select_related(
                "patient",
                "episode",
                "encounter",
                "triage_encounter",
                "created_by",
                "care_plan_activity",
                "intake_assessment",
            ),
            pk=pk,
            intake_assessment__status=IntakeAssessment.STATUS_SIGNED,
        )
        log_view(task)
        return Response(intake_risk_tasks.fhir_task_bundle(task))


class PsychiatricReviewRequestStartView(APIView):
    def post(self, request, pk):
        from . import psychiatric_review_request

        task = get_object_or_404(
            CareTask.objects.select_related("patient", "created_by", "assignee"),
            pk=pk,
            focus_type=psychiatric_review_request.FOCUS,
        )
        return Response(
            psychiatric_review_request.row(psychiatric_review_request.start(task, request.user))
        )


class PsychiatricReviewRequestCompleteView(APIView):
    def post(self, request, pk):
        from . import psychiatric_review_request

        task = get_object_or_404(
            CareTask.objects.select_related("patient", "created_by", "assignee"),
            pk=pk,
            focus_type=psychiatric_review_request.FOCUS,
        )
        updated = psychiatric_review_request.complete(
            task,
            request.user,
            request.data.get("outcome"),
            request.data.get("outcome_note", ""),
        )
        return Response(psychiatric_review_request.row(updated))


class TriageRecheckDraftView(APIView):
    def put(self, request, pk):
        draft = services.save_recheck_draft(_triage(pk), request.user, request.data)
        return Response(_recheck_payload(draft))


class TriageRecheckSignView(APIView):
    @clinical_only()
    def post(self, request, pk):
        recheck = services.sign_recheck(_triage(pk), request.user, request.data)
        return Response(_recheck_payload(recheck), status=status.HTTP_201_CREATED)


class TriageFullRetriageView(APIView):
    @clinical_only()
    def post(self, request, pk):
        te = services.request_full_retriage(_triage(pk), request.data.get("reason", ""))
        return Response({"status": te.effective_status})


class TriageFhirView(APIView):
    @clinical_only()
    def get(self, request, pk):
        from apps.sysadmin_audit.audit import write_entry
        from apps.sysadmin_audit.models import AuditLogEntry

        from .fhir import build_triage_bundle

        triage = _triage(pk)
        bundle = build_triage_bundle(triage)
        write_entry(triage, AuditLogEntry.ACTION_VIEW, {"output": "fhir"})
        return Response(bundle)


class OpenPsychiatryReviewView(APIView):
    @clinical_only()
    def post(self, request, pk):
        te = services.open_psychiatry_review(_triage(pk), request.user)
        return Response(
            {
                "patient_id": str(te.patient_id),
                "psychiatry_encounter_id": str(te.psychiatry_encounter_id),
            }
        )


# ── Psychiatry queue & documents (doc 15 §1.8, §1.14) ──


class PsychiatryQueueView(APIView):
    @clinical_only()
    def get(self, request):
        from django.conf import settings

        from . import psychiatric_review, triage_psychiatric_review
        from .triage_queue import responsible

        targets = getattr(settings, "SEEN_BY_CLINICIAN_TARGET_MINUTES", None) or {}
        now = timezone.now()
        rows = []
        queue = list(services.psychiatry_queue())
        for te in queue:
            owner, team = responsible(te)
            waited = (
                int((now - te.arrival_at).total_seconds() // 60)
                if not te.psychiatry_review_started_at
                else None
            )
            target = targets.get(te.priority)
            rows.append(
                {
                    "wait_minutes": waited,
                    "target_minutes": target,
                    "over_target": bool(
                        waited is not None and target is not None and waited > target
                    ),
                    "id": str(te.id),
                    "patient_id": str(te.patient_id),
                    "name": te.patient.get_full_name(),
                    "citramac_number": te.patient.citramac_number,
                    "mrn": te.patient.uhid_number,
                    "priority": te.priority,
                    "presenting_concern": te.presenting_concern,
                    "signed_at": _iso(te.last_triaged_at),
                    "signed_by": user_display(te.last_triaged_by),
                    "review_started_at": _iso(te.psychiatry_review_started_at),
                    "withdrawal_review": psychiatric_review.row(psychiatric_review.for_triage(te)),
                    "triage_review": psychiatric_review.row(
                        triage_psychiatric_review.for_triage(te)
                    ),
                    "age": te.patient.age_years,
                    "sex": te.patient.gender,
                    "alerts": list(
                        ClinicalAlert.objects.filter(
                            patient=te.patient, status="ACTIVE"
                        ).values_list("label", flat=True)
                    ),
                    "owner": (
                        {"id": str(owner.pk), "name": user_display(owner)} if owner else None
                    ),
                    "team": team,
                }
            )
        # The queue shows identifiable clinical detail for many clients: each
        # listed client's record read is audited, as a single-client read is.
        for patient in {te.patient_id: te.patient for te in queue}.values():
            log_view(patient)
        return Response({"results": rows})


class PsychiatryModuleClientsView(APIView):
    """The psychiatrist's caseload: clients suggested for review or with a signed intake."""

    def get(self, request):
        if not is_clinical_staff(request.user):
            raise PermissionDenied("Only clinical staff can open the psychiatry module.")
        from . import psychiatry_module

        return Response({"results": psychiatry_module.candidates()})


class PsychiatryWorkspaceView(APIView):
    """POST opens (or resumes) the assessment; PUT saves the draft."""

    def _check(self, request):
        if not is_clinical_staff(request.user):
            raise PermissionDenied("Only clinical staff can open the psychiatry module.")

    def post(self, request, patient_id):
        self._check(request)
        from . import psychiatry_module

        return Response(psychiatry_module.open_workspace(_patient(patient_id), request.user))

    def put(self, request, patient_id):
        self._check(request)
        from . import psychiatry_module

        return Response(
            psychiatry_module.save_workspace(_patient(patient_id), request.user, request.data)
        )


def _psychiatry_plan_schedule(patient, plan):
    from . import intervention_catalogue

    activities = (
        list(plan.activities.exclude(decision="DECLINED").order_by("created_at")) if plan else []
    )
    activity_ids = [activity.pk for activity in activities]
    sessions = (
        Appointment.objects.filter(
            patient=patient,
            care_plan_activity_id__in=activity_ids,
            status="SCHEDULED",
            scheduled_for__gte=timezone.now(),
        )
        .select_related("care_plan_activity", "provider")
        .order_by("scheduled_for")
    )
    return {
        "plan": (
            {
                "id": str(plan.pk),
                "goals": plan.goals,
                "confirmed": plan.versions.exists(),
                "activities": [
                    {
                        "id": str(activity.pk),
                        "action_key": activity.action_key,
                        "title": activity.title,
                        "goal": activity.goal,
                        "module": activity.module,
                        "status": activity.status,
                        "status_display": activity.get_status_display(),
                        "created_at": _iso(activity.created_at),
                        "created_by": services.user_display(activity.created_by),
                        "due_at": _iso(activity.due_at),
                        "open_module": next(
                            iter(intervention_catalogue.modules_for_activity(activity)), ""
                        ),
                        "deliveries": [
                            {
                                "id": str(record.pk),
                                "performed_at": _iso(record.performed_at),
                                "provider": services.user_display(record.provider),
                                "intervention": record.intervention,
                                "module": record.module,
                                "completes_activity": record.completes_activity,
                            }
                            for record in activity.interventions.filter(voided_at__isnull=True)
                            .select_related("provider")
                            .order_by("-performed_at")
                        ],
                        "available_to_psychiatry": (
                            "psychiatry" in intervention_catalogue.modules_for_activity(activity)
                        ),
                    }
                    for activity in activities
                ],
            }
            if plan
            else None
        ),
        "scheduled_sessions": [
            {
                "id": str(appointment.pk),
                "care_plan_activity_id": str(appointment.care_plan_activity_id),
                "activity_title": appointment.care_plan_activity.title,
                "scheduled_for": _iso(appointment.scheduled_for),
                "duration_minutes": appointment.duration_minutes,
                "mode": appointment.mode,
                "status": appointment.status,
                "notes": appointment.notes,
                "provider_name": user_display(appointment.provider),
            }
            for appointment in sessions
        ],
    }


class PsychiatryPlanScheduleView(APIView):
    """Read the existing current-episode plan and schedule its psychiatry action."""

    def _check(self, request):
        if not is_clinical_staff(request.user):
            raise PermissionDenied("Only clinical staff can schedule a psychiatric review.")

    def get(self, request, patient_id):
        self._check(request)
        patient = _patient(patient_id)
        episode = services.open_episode_for(patient)
        plan = (
            CarePlan.objects.filter(patient=patient, episode=episode).first() if episode else None
        )
        return Response(_psychiatry_plan_schedule(patient, plan))

    @transaction.atomic
    def post(self, request, patient_id):
        self._check(request)
        patient = _patient(patient_id)
        episode = services.open_episode_for(patient)
        if episode is None:
            raise ValidationError({"care_plan_activity": "The client has no open episode of care."})
        plan = CarePlan.objects.select_for_update().filter(patient=patient, episode=episode).first()
        if plan is None:
            raise ValidationError({"care_plan_activity": "The client has no current care plan."})

        request_id = str(request.data.get("client_request_id") or "").strip()
        if not request_id or len(request_id) > 64:
            raise ValidationError({"client_request_id": "A stable request id is required."})
        existing = Appointment.objects.filter(
            organization=request.user.organization, client_request_id=request_id
        ).first()
        if existing:
            if existing.patient_id != patient.pk or str(existing.care_plan_activity_id) != str(
                request.data.get("care_plan_activity") or ""
            ):
                raise ValidationError({"client_request_id": "That request id is already in use."})
            if existing.status != "SCHEDULED" or existing.scheduled_for <= timezone.now():
                raise ValidationError(
                    {
                        "client_request_id": (
                            "That request already belongs to a session that is no longer upcoming. "
                            "Refresh before scheduling again."
                        )
                    }
                )
            return Response(_psychiatry_plan_schedule(patient, plan))

        activity = get_object_or_404(
            CarePlanActivity.objects.select_for_update(),
            pk=request.data.get("care_plan_activity"),
            care_plan=plan,
            status="PLANNED",
        )
        from . import intervention_catalogue

        if "psychiatry" not in intervention_catalogue.modules_for_activity(activity):
            raise ValidationError(
                {"care_plan_activity": "Choose a planned action assigned to Psychiatry."}
            )
        if Appointment.objects.filter(
            care_plan_activity=activity,
            status="SCHEDULED",
            scheduled_for__gte=timezone.now(),
        ).exists():
            raise ValidationError(
                {"care_plan_activity": "A future session is already scheduled for this action."}
            )

        notes = request.data.get("notes") or ""
        if not isinstance(notes, str) or len(notes) > 500:
            raise ValidationError(
                {"notes": "Use a brief scheduling note of at most 500 characters."}
            )
        duration = request.data.get("duration_minutes") or 30
        try:
            duration = int(duration)
        except (TypeError, ValueError):
            raise ValidationError({"duration_minutes": "Enter a valid session length."}) from None
        if duration < 5 or duration > 240:
            raise ValidationError({"duration_minutes": "Session length must be 5 to 240 minutes."})
        from django.utils.dateparse import parse_datetime

        from . import facility_time

        scheduled_for = request.data.get("scheduled_for")
        parsed_at = parse_datetime(scheduled_for) if isinstance(scheduled_for, str) else None
        if parsed_at is None:
            raise ValidationError({"scheduled_for": "Enter a valid session date and time."})
        scheduled_at = facility_time.make_local_aware(parsed_at)
        if scheduled_at <= timezone.now():
            raise ValidationError({"scheduled_for": "Choose a future date and time."})

        appointment = services.book_follow_up(
            request.user,
            patient,
            {
                "reason": "CARE_PLAN_REVIEW",
                "appointment_type": "Psychiatry review",
                "scheduled_for": scheduled_at.isoformat(),
                "provider": str(request.user.pk),
                "mode": request.data.get("mode") or "IN_PERSON",
                "duration_minutes": duration,
                "notes": notes.strip(),
                "client_request_id": request_id,
            },
            episode=episode,
            origin="CARE_PLAN",
        )
        appointment.care_plan_activity = activity
        appointment.save(update_fields=["care_plan_activity", "updated_at"])
        from apps.sysadmin_audit.audit import write_entry
        from apps.sysadmin_audit.models import AuditLogEntry

        write_entry(
            appointment,
            AuditLogEntry.ACTION_CREATE,
            {"care_plan_activity": str(activity.pk), "reason": appointment.reason},
        )
        return Response(_psychiatry_plan_schedule(patient, plan), status=status.HTTP_201_CREATED)


# Psychotherapy sessions this endpoint books: served `appointment-type` codes. Group
# psychotherapy is booked through the group programme, never here.
PSYCHOTHERAPY_APPOINTMENT_TYPES = ("Individual psychotherapy", "Family psychotherapy")


# Days between sessions for a care-plan frequency; others give no suggestion.
FREQUENCY_DAYS = {"DAILY": 1, "SEVERAL_WEEKLY": 3, "WEEKLY": 7, "FORTNIGHTLY": 14, "MONTHLY": 28}


def _suggested_next(patient, activities, sessions):
    """When no session is booked, the next one the care plan calls for: the
    therapy action's frequency counted from the last session, at the same time
    of day. None when something is booked, the course is complete, or the plan
    sets no regular frequency."""
    from datetime import timedelta

    from apps.mhp_program.models import PsychotherapySession

    if sessions.exists():
        return None
    activity = next(
        (
            a
            for a in activities
            if a.action_key in ("therapy", "family")
            and a.status != "COMPLETED"
            and a.frequency in FREQUENCY_DAYS
        ),
        None,
    )
    if activity is None:
        return None
    done = PsychotherapySession.objects.filter(
        patient=patient, extra__activity=str(activity.pk)
    ).exclude(psy_note__status="DRAFT")
    if activity.planned_sessions and done.count() >= activity.planned_sessions:
        return None
    last = done.order_by("-session_date").values_list("session_date", flat=True).first()
    now = timezone.now()
    at = (last or now) + timedelta(days=FREQUENCY_DAYS[activity.frequency])
    while at < now:
        at += timedelta(days=FREQUENCY_DAYS[activity.frequency])
    labels = services.concept_labels()
    return {
        "scheduled_for": _iso(at.replace(second=0, microsecond=0)),
        "care_plan_activity_id": str(activity.pk),
        "reason": labels.get(("care-plan-frequency", activity.frequency), activity.frequency)
        + " in the care plan"
        + (
            f" · session {done.count() + 1} of {activity.planned_sessions}"
            if activity.planned_sessions
            else ""
        ),
    }


def _psychotherapy_plan_schedule(patient, plan, episode=None):
    from django.db.models import Q

    from . import intervention_catalogue

    activities = (
        list(plan.activities.exclude(decision="DECLINED").order_by("created_at")) if plan else []
    )
    activity_ids = [activity.pk for activity in activities]
    # A session booked without a planned action is still a booked session: list it by
    # its episode and psychotherapy appointment type.
    labels = services.concept_labels()
    type_labels = [
        labels.get(("appointment-type", code), code) for code in PSYCHOTHERAPY_APPOINTMENT_TYPES
    ]
    linked = Q(care_plan_activity_id__in=activity_ids)
    if episode is not None:
        linked |= Q(
            care_plan_activity__isnull=True,
            episode=episode,
            appointment_type__in=type_labels,
        )
    sessions = (
        Appointment.objects.filter(
            linked,
            patient=patient,
            status="SCHEDULED",
            scheduled_for__gte=timezone.now(),
        )
        .select_related("care_plan_activity", "provider")
        .order_by("scheduled_for")
    )
    # The plan's live goals are the goal rows; the free-text field is the
    # pre-structured plan's and only stands in when there are none.
    goal_rows = (
        list(
            plan.goal_rows.filter(ended_at__isnull=True)
            .order_by("created_at")
            .values_list("description", flat=True)
        )
        if plan
        else []
    )
    return {
        "suggested_next": _suggested_next(patient, activities, sessions),
        "plan": (
            {
                "id": str(plan.pk),
                "goals": "\n".join(goal_rows) or plan.goals,
                "confirmed": plan.versions.exists(),
                "activities": [
                    {
                        "id": str(activity.pk),
                        "action_key": activity.action_key,
                        "title": activity.title,
                        "goal": activity.goal,
                        "module": activity.module,
                        "status": activity.status,
                        "status_display": activity.get_status_display(),
                        "available_to_psychotherapy": (
                            bool(
                                set(intervention_catalogue.PSYCHOTHERAPY_MODULES)
                                & set(intervention_catalogue.modules_for_activity(activity))
                            )
                        ),
                    }
                    for activity in activities
                ],
            }
            if plan
            else None
        ),
        "scheduled_sessions": [
            {
                "id": str(appointment.pk),
                "care_plan_activity_id": (
                    str(appointment.care_plan_activity_id)
                    if appointment.care_plan_activity_id
                    else None
                ),
                "activity_title": (
                    appointment.care_plan_activity.title
                    if appointment.care_plan_activity_id
                    else appointment.appointment_type
                ),
                "appointment_type": appointment.appointment_type,
                "scheduled_for": _iso(appointment.scheduled_for),
                "duration_minutes": appointment.duration_minutes,
                "mode": appointment.mode,
                "status": appointment.status,
                "notes": appointment.notes,
                "provider_name": user_display(appointment.provider),
            }
            for appointment in sessions
        ],
    }


class PsychotherapyPlanScheduleView(APIView):
    def _check(self, request):
        if not is_clinical_staff(request.user):
            raise PermissionDenied("Only clinical staff can schedule a psychotherapy session.")

    def get(self, request, patient_id):
        self._check(request)
        patient = _patient(patient_id)
        episode = services.open_episode_for(patient)
        plan = (
            CarePlan.objects.filter(patient=patient, episode=episode).first() if episode else None
        )
        return Response(_psychotherapy_plan_schedule(patient, plan, episode))

    @transaction.atomic
    def post(self, request, patient_id):
        self._check(request)
        patient = _patient(patient_id)
        episode = services.open_episode_for(patient)
        if episode is None:
            raise ValidationError({"care_plan_activity": "The client has no open episode of care."})
        plan = CarePlan.objects.select_for_update().filter(patient=patient, episode=episode).first()
        if plan is None:
            raise ValidationError({"care_plan_activity": "The client has no current care plan."})

        request_id = str(request.data.get("client_request_id") or "").strip()
        if not request_id or len(request_id) > 64:
            raise ValidationError({"client_request_id": "A stable request id is required."})
        existing = Appointment.objects.filter(
            organization=request.user.organization, client_request_id=request_id
        ).first()
        if existing:
            if existing.patient_id != patient.pk or str(
                existing.care_plan_activity_id or ""
            ) != str(request.data.get("care_plan_activity") or ""):
                raise ValidationError({"client_request_id": "That request id is already in use."})
            if existing.status != "SCHEDULED" or existing.scheduled_for <= timezone.now():
                raise ValidationError(
                    {
                        "client_request_id": (
                            "That request already belongs to a session that is no longer upcoming. "
                            "Refresh before scheduling again."
                        )
                    }
                )
            return Response(_psychotherapy_plan_schedule(patient, plan, episode))

        appointment_type = request.data.get("appointment_type") or "Individual psychotherapy"
        if appointment_type not in PSYCHOTHERAPY_APPOINTMENT_TYPES:
            raise ValidationError(
                {"appointment_type": "Choose individual or family psychotherapy."}
            )

        activity = None
        requested_activity = request.data.get("care_plan_activity")
        if requested_activity:
            if plan is None:
                raise ValidationError(
                    {"care_plan_activity": "The client has no current care plan."}
                )
            activity = get_object_or_404(
                CarePlanActivity.objects.select_for_update(),
                pk=requested_activity,
                care_plan=plan,
                status="PLANNED",
            )
            from . import intervention_catalogue

            if not set(intervention_catalogue.PSYCHOTHERAPY_MODULES) & set(
                intervention_catalogue.modules_for_activity(activity)
            ):
                raise ValidationError(
                    {"care_plan_activity": "Choose a planned action assigned to Psychotherapy."}
                )
            if Appointment.objects.filter(
                care_plan_activity=activity,
                status="SCHEDULED",
                scheduled_for__gte=timezone.now(),
            ).exists():
                raise ValidationError(
                    {"care_plan_activity": "A future session is already scheduled for this action."}
                )

        notes = request.data.get("notes") or ""
        if not isinstance(notes, str) or len(notes) > 500:
            raise ValidationError(
                {"notes": "Use a brief scheduling note of at most 500 characters."}
            )
        duration = request.data.get("duration_minutes") or 30
        try:
            duration = int(duration)
        except (TypeError, ValueError):
            raise ValidationError({"duration_minutes": "Enter a valid session length."}) from None
        if duration < 5 or duration > 240:
            raise ValidationError({"duration_minutes": "Session length must be 5 to 240 minutes."})
        from django.utils.dateparse import parse_datetime

        from . import facility_time

        scheduled_for = request.data.get("scheduled_for")
        parsed_at = parse_datetime(scheduled_for) if isinstance(scheduled_for, str) else None
        if parsed_at is None:
            raise ValidationError({"scheduled_for": "Enter a valid session date and time."})
        scheduled_at = facility_time.make_local_aware(parsed_at)
        if scheduled_at <= timezone.now():
            raise ValidationError({"scheduled_for": "Choose a future date and time."})

        appointment = services.book_follow_up(
            request.user,
            patient,
            {
                "reason": "CARE_PLAN_REVIEW",
                "appointment_type": appointment_type,
                "scheduled_for": scheduled_at.isoformat(),
                "provider": str(request.user.pk),
                "mode": request.data.get("mode") or "IN_PERSON",
                "duration_minutes": duration,
                "notes": notes.strip(),
                "client_request_id": request_id,
            },
            episode=episode,
            origin="CARE_PLAN",
        )
        if activity is not None:
            appointment.care_plan_activity = activity
            appointment.save(update_fields=["care_plan_activity", "updated_at"])
        from apps.sysadmin_audit.audit import write_entry
        from apps.sysadmin_audit.models import AuditLogEntry

        write_entry(
            appointment,
            AuditLogEntry.ACTION_CREATE,
            {
                "care_plan_activity": str(activity.pk) if activity is not None else "",
                "appointment_type": appointment.appointment_type,
                "reason": appointment.reason,
            },
        )
        return Response(
            _psychotherapy_plan_schedule(patient, plan, episode), status=status.HTTP_201_CREATED
        )


class PsychiatrySignView(APIView):
    def post(self, request, patient_id):
        if not is_clinical_staff(request.user):
            raise PermissionDenied("Only clinical staff can sign a psychiatric assessment.")
        from . import psychiatry_module

        return Response(
            psychiatry_module.sign_workspace(_patient(patient_id), request.user, request.data)
        )


class SignedDocumentsView(APIView):
    def get(self, request):
        assessments = (
            TriageAssessment.objects.filter(status="COMPLETED")
            .select_related("triage_encounter__patient", "signed_by")
            .order_by("-signed_at")
        )
        patient = request.query_params.get("patient")
        if patient:
            assessments = assessments.filter(triage_encounter__patient_id=patient)
        return Response(
            {
                "results": [
                    {
                        "id": str(a.id),
                        "document": "Signed triage assessment",
                        "triage_encounter_id": str(a.triage_encounter_id),
                        "patient_id": str(a.triage_encounter.patient_id),
                        "name": a.triage_encounter.patient.get_full_name(),
                        "citramac_number": a.triage_encounter.patient.citramac_number,
                        "mrn": a.triage_encounter.patient.uhid_number,
                        "priority": a.final_priority,
                        "version": a.version,
                        "signed_at": _iso(a.signed_at),
                        "signed_by": user_display(a.signed_by),
                    }
                    for a in assessments
                ]
            }
        )


class SignedAssessmentView(APIView):
    def get(self, request, pk):
        assessment = get_object_or_404(
            TriageAssessment.objects.select_related("triage_encounter__patient", "signed_by"),
            pk=pk,
            status="COMPLETED",
        )
        log_view(assessment)
        payload = _assessment_payload(assessment)
        payload["patient_id"] = str(assessment.triage_encounter.patient_id)
        payload["name"] = assessment.triage_encounter.patient.get_full_name()
        payload["labels"] = {
            f"{vs}:{code}": display for (vs, code), display in services.concept_labels().items()
        }
        return Response(payload)


# ── Client record (doc 15 §1.2, §1.9, §1.17) ──


class ClientTriagesView(APIView):
    """Every triage for the client, newest arrival first: one entry per arrival,
    with its current signed version, how many versions and re-checks it has,
    and whether a triage is in progress. Read-only; the triage itself opens
    at care/triage/<id>/ (audited there). This list read is audited by the
    client-record middleware like any care/clients/<id>/ read."""

    def get(self, request, patient_id):
        patient = _patient(patient_id)
        rows = []
        encounters = (
            episode_scope.in_current_episode(
                TriageEncounter.objects.filter(patient=patient), patient
            )
            .prefetch_related("assessments", "rechecks")
            .order_by("-arrival_at")
        )
        for te in encounters:
            signed = [a for a in te.assessments.all() if a.status == "COMPLETED"]
            signed.sort(key=lambda a: a.version, reverse=True)
            current = signed[0] if signed else None
            draft = next((a for a in te.assessments.all() if a.status == "IN_PROGRESS"), None)
            rows.append(
                {
                    "id": str(te.id),
                    "arrival_at": _iso(te.arrival_at),
                    "status": te.effective_status,
                    "status_label": EFFECTIVE_STATUS_LABELS[te.effective_status],
                    "presenting_concern": te.presenting_concern,
                    "priority": current.final_priority if current else te.priority,
                    "signed_at": _iso(current.signed_at) if current else None,
                    "signed_by": user_display(current.signed_by) if current else "",
                    "versions": len(signed),
                    "rechecks": sum(1 for r in te.rechecks.all() if r.status == "COMPLETED"),
                    "in_progress": (
                        draft is not None and te.status != TriageEncounter.STATUS_ENDED_UNSIGNED
                    )
                    or te.status
                    in (TriageEncounter.STATUS_AWAITING, TriageEncounter.STATUS_IN_TRIAGE),
                    # Nothing recorded yet: the button reads "Start", not "Continue".
                    "started": draft is not None
                    or bool(signed)
                    or te.status != TriageEncounter.STATUS_AWAITING,
                }
            )
        return Response({"results": rows})

    @clinical_only()
    def post(self, request, patient_id):
        """New triage for this client (a new arrival), without re-registering."""
        te = services.start_new_triage(
            request.user, _patient(patient_id), request.data.get("client_request_id")
        )
        return Response({"id": str(te.id)}, status=status.HTTP_201_CREATED)


class ClientTriageEndView(APIView):
    """POST {reason}: stop one of the client's triages that was never signed."""

    @clinical_only()
    def post(self, request, patient_id, triage_id):
        patient = _patient(patient_id)
        te = TriageEncounter.objects.filter(pk=triage_id, patient=patient).first()
        if te is None:
            from django.http import Http404

            raise Http404
        services.end_unsigned_triage(request.user, te, request.data.get("reason"))
        return Response({"id": str(te.id), "status": "ENDED_UNSIGNED"})


class ClientPriorityActionsView(APIView):
    """Priority Clinical Actions (meeting 2026-12-18): the client's open tasks raised
    by triage, each with the screen it is done on (priority_actions.py)."""

    @clinical_only()
    def get(self, request, patient_id):
        from . import priority_actions

        patient = _patient(patient_id)
        log_view(patient)
        return Response({"results": priority_actions.items(patient)})


class ClientBannerView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        log_view(patient)
        banner = services.banner_for(
            patient,
            include_journey=request.query_params.get("journey") == "true",
        )
        if not is_clinical_staff(request.user):
            # The diagnosis is a clinical read (2026-12-03, audit finding 1).
            banner["diagnosis"] = None
        if str(patient.pk) != str(patient_id):
            # Opened by a merged temporary record's id: the page moves to the client.
            banner["opened_as"] = str(patient_id)
        return Response(banner)


def banner_version(patient):
    """An opaque fingerprint of the banner, so an open page can tell that
    something changed without reading the record again."""
    import hashlib
    import json

    payload = json.dumps(services.banner_for(patient), sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class ClientBannerVersionView(APIView):
    """GET care/clients/<id>/banner/version/ — {"version"} only, no record content.
    The page polls it and reloads the banner (an audited read) when it changes.
    Listed in sysadmin_audit.middleware.NOT_RECORD_READS for that reason."""

    def get(self, request, patient_id):
        return Response({"version": banner_version(_patient(patient_id))})


class ClientCareTeamView(APIView):
    """GET care/clients/<id>/care-team/ — the care coordinator and care team.
    PUT {coordinator: user id | null} sets the coordinator; POST {user, role}
    adds a team member; DELETE {membership} ends one (care_team.py)."""

    def get(self, request, patient_id):
        from . import care_team

        return Response(care_team.care_team_for(request.user, _patient(patient_id)))

    def put(self, request, patient_id):
        from . import care_team

        patient = _patient(patient_id)
        care_team.set_coordinator(request.user, patient, request.data.get("coordinator"))
        return Response(care_team.care_team_for(request.user, patient))

    def post(self, request, patient_id):
        from . import care_team

        patient = _patient(patient_id)
        care_team.add_member(
            request.user, patient, request.data.get("user"), request.data.get("role")
        )
        return Response(
            care_team.care_team_for(request.user, patient), status=status.HTTP_201_CREATED
        )

    def delete(self, request, patient_id):
        from . import care_team

        patient = _patient(patient_id)
        care_team.end_member(request.user, patient, request.data.get("membership"))
        return Response(care_team.care_team_for(request.user, patient))


class ClientTimelineView(APIView):
    def get(self, request, patient_id):
        from django.utils.dateparse import parse_datetime

        patient = _patient(patient_id)
        events = services.client_timeline(patient)
        # The current episode only (an episode stands alone, 2026-12-03); an
        # ended one is read in its episode record.
        episode = episode_scope.current_episode(patient)
        if episode is not None:

            def inside(value):
                at = parse_datetime(value) if isinstance(value, str) else value
                return (
                    at is not None
                    and at >= episode.period_start
                    and (episode.period_end is None or at <= episode.period_end)
                )

            events = [e for e in events if inside(e.get("at"))]
        return Response({"results": events})


def _vital_row(v):
    return {
        "id": str(v.id),
        "recorded_at": _iso(v.recorded_at),
        "systolic_bp": v.systolic_bp,
        "diastolic_bp": v.diastolic_bp,
        "heart_rate": v.heart_rate,
        "respiratory_rate": v.respiratory_rate,
        "temperature_c": str(v.temperature_c) if v.temperature_c is not None else None,
        "spo2": v.spo2,
        "blood_glucose_mmol": (
            str(v.blood_glucose_mmol) if v.blood_glucose_mmol is not None else None
        ),
        "consciousness": v.consciousness,
        "supplemental_o2": v.supplemental_o2,
        "ews": ews.from_vital(v),
        "recorded_by": user_display(v.recorded_by),
    }


class ClientVitalsView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        vitals = episode_scope.in_current_episode(
            VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
        ).order_by("recorded_at")
        return Response({"results": [_vital_row(v) for v in vitals]})


class ClientSnapshotView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        signed = services.latest_signed_triage(patient)
        assessment = signed.assessments.filter(status="COMPLETED").first() if signed else None
        latest_vitals = (
            episode_scope.in_current_episode(
                VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
            )
            .order_by("-recorded_at")
            .first()
        )
        next_appointment = (
            episode_scope.in_current_episode(
                Appointment.objects.filter(
                    patient=patient, scheduled_for__gte=timezone.now(), status="SCHEDULED"
                ),
                patient,
            )
            .order_by("scheduled_for")
            .first()
        )
        plan = services.current_or_latest_episode(patient)
        activities = []
        if plan and hasattr(plan, "care_plan"):
            activities = CarePlanActivitySerializer(
                plan.care_plan.activities.exclude(decision="DECLINED"), many=True
            ).data
        diagnoses = episode_scope.in_current_episode(
            DiagnosisCode.objects.filter(encounter__patient=patient, status="ACTIVE"),
            patient,
            "encounter__episode",
        ).select_related("icd11_code")
        scores = episode_scope.in_current_episode(
            OutcomeScore.objects.filter(patient=patient), patient
        ).order_by("-recorded_at")
        latest_scores = {}
        for score in scores:
            latest_scores.setdefault(score.instrument, OutcomeScoreSerializer(score).data)
        return Response(
            {
                "presenting_concern": signed.presenting_concern if signed else "",
                "triage": _assessment_payload(assessment),
                "diagnoses": [
                    {
                        "id": str(d.id),
                        "code": d.shown_code,
                        "description": d.shown_label,
                        "is_primary": d.is_primary,
                    }
                    for d in diagnoses
                ],
                "latest_vitals": _vital_row(latest_vitals) if latest_vitals else None,
                "next_appointment": (
                    {
                        "scheduled_for": _iso(next_appointment.scheduled_for),
                        "appointment_type": next_appointment.appointment_type,
                    }
                    if next_appointment
                    else None
                ),
                "care_plan_activities": activities,
                "latest_scores": latest_scores,
                "episode": services.episode_summary(patient),
                "alerts": [
                    _alert_row(a)
                    for a in ClinicalAlert.objects.filter(patient=patient).select_related(
                        "raised_by", "resolved_by"
                    )
                ],
            }
        )


def _alert_row(alert):
    """An alert follows the client to every branch, so a risk is never hidden
    from the clinician in front of them (2026-12-03). An alert raised at a
    branch this request can't see shows its title, status and dates only:
    not who raised or resolved it."""
    from apps.tenancy.context import get_branch_scope

    scope = get_branch_scope()
    elsewhere = (
        scope is not None and alert.branch_id is not None and str(alert.branch_id) not in scope
    )
    return {
        "id": str(alert.id),
        "code": alert.alert_code,
        "label": alert.label,
        "status": alert.status,
        "raised_at": _iso(alert.raised_at),
        "raised_by": "" if elsewhere else user_display(alert.raised_by),
        "resolved_at": _iso(alert.resolved_at),
        "resolved_by": "" if elsewhere else user_display(alert.resolved_by),
        "raised_elsewhere": elsewhere,
    }


class ClientAttentionView(APIView):
    """Live risk register and outstanding items for one client (derived, not stored)."""

    def get(self, request, patient_id):
        from . import attention

        patient = _patient(patient_id)
        return Response(
            {"alerts": attention.active_alerts(patient), "items": attention.patient_items(patient)}
        )


class MyTasksView(APIView):
    def get(self, request):
        from . import attention

        return Response({"results": attention.my_tasks(request.user)})


def _ai_consent(patient):
    """AI-assisted note processing consent: offered only where the organisation
    has psychotherapy AI turned on; the wording is the facility's own."""
    from apps.client_registry.consent import current_record

    from . import psy_ai

    record = current_record(patient, psy_ai.AI_CONSENT)
    template = ConsentTemplate.objects.filter(consent_type=psy_ai.AI_CONSENT, active=True).first()
    return {
        "offered": psy_ai.org_enabled(patient.organization),
        "template": _template_payload(template),
        "decision": record.decision if record else "NOT_ASKED",
        "captured_at": _iso(record.captured_at) if record else None,
        "captured_by": user_display(record.captured_by) if record else "",
        "consent_text_version": record.consent_text_version if record else "",
    }


def _appointment_messages(patient):
    """The client's agreement to SMS / email about their appointments, per
    channel, with the facility's wording and the contact details on file."""
    from apps.client_registry.consent import APPOINTMENT_TYPES, appointment_wording, current_record

    channels = {}
    for channel, consent_type in APPOINTMENT_TYPES.items():
        record = current_record(patient, consent_type)
        channels[channel] = {
            "decision": record.decision if record else "NOT_ASKED",
            "captured_at": _iso(record.captured_at) if record else None,
            "captured_by": user_display(record.captured_by) if record else "",
            "consent_text_version": record.consent_text_version if record else "",
        }
    return {
        "template": _template_payload(appointment_wording()),
        "sms": channels["sms"],
        "email": channels["email"],
        "contact_phone": patient.contact_phone,
        "contact_email": patient.contact_email,
    }


class ApprovedAssessmentsView(APIView):
    """The organisation's approved assessments (approved_assessments.py). GET
    for anyone in the organisation; PUT by its Org Admin, with the clinical
    lead named and the attestation given."""

    def get(self, request):
        from . import approved_assessments

        return Response(approved_assessments.payload(_is_org_admin(request.user)))

    def put(self, request):
        from . import approved_assessments

        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can approve assessments.")
        approved_assessments.approve(
            request.user,
            request.data.get("purpose"),
            request.data.get("instrument"),
            clinical_lead=request.data.get("clinical_lead"),
            attest=request.data.get("attest"),
            confirm=request.data.get("confirm"),
        )
        return Response(approved_assessments.payload(True))


class PsychotherapyAssistSettingsView(APIView):
    """The organisation's psychotherapy AI / dictation switches. GET for anyone
    in the organisation; PUT by its Org Admin, only for capabilities Super
    Admin has allowed, and turning one on needs the data-protection attestation."""

    def _payload(self, org):
        from . import psy_ai

        return {
            "ai_platform_available": psy_ai.enabled(),
            "ai_allowed": org.psy_ai_allowed,
            "ai_enabled": org.psy_ai_enabled,
            "dictation_platform_available": bool(
                getattr(settings, "PSYCHOTHERAPY_DICTATION_ENABLED", False)
            ),
            "dictation_allowed": org.psy_dictation_allowed,
            "dictation_enabled": org.psy_dictation_enabled,
            "changed_by": org.psy_assist_changed_by,
            "changed_at": _iso(org.psy_assist_changed_at),
            "can_edit": _is_org_admin(self.request.user),
        }

    def get(self, request):
        return Response(self._payload(request.user.organization))

    def put(self, request):
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change these settings.")
        org = request.user.organization
        changes = {}
        for key, allowed in (
            ("ai_enabled", org.psy_ai_allowed),
            ("dictation_enabled", org.psy_dictation_allowed),
        ):
            if key not in request.data:
                continue
            value = bool(request.data[key])
            if value and not allowed:
                return Response(
                    {key: "Not allowed for this organisation — ask the platform Super Admin."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            changes[f"psy_{key}"] = value
        turning_on = any(v and not getattr(org, k) for k, v in changes.items())
        if turning_on and request.data.get("attest") is not True:
            return Response(
                {"attest": "Confirm the organisation's data-protection review approves this."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if changes:
            for field, value in changes.items():
                setattr(org, field, value)
            org.psy_assist_changed_by = f"{user_display(request.user)} (Org Admin)"
            org.psy_assist_changed_at = timezone.now()
            org.save(
                update_fields=[
                    *changes,
                    "psy_assist_changed_by",
                    "psy_assist_changed_at",
                    "updated_at",
                ]
            )
        return Response(self._payload(org))


class ClientLegalView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        consents = ConsentRecord.objects.filter(patient=patient).order_by("-captured_at")
        admissions = episode_scope.in_current_episode(
            Admission.objects.filter(patient=patient), patient
        ).order_by("-admitted_at")
        template = ConsentTemplate.objects.filter(
            consent_type="DATA_SHARING_HIE", active=True
        ).first()
        return Response(
            {
                "active_consent_template": _template_payload(template),
                "current_consent": {
                    "granted": patient.consent_data_sharing,
                    "captured_at": _iso(patient.consent_captured_at),
                },
                "ai_consent": _ai_consent(patient),
                "appointment_messages": _appointment_messages(patient),
                "data_sharing_consent": [
                    {
                        "id": str(c.id),
                        "consent_type": c.get_consent_type_display(),
                        "granted": c.granted,
                        "consent_text_version": c.consent_text_version,
                        "captured_at": _iso(c.captured_at),
                        "captured_by": user_display(c.captured_by),
                    }
                    for c in consents
                ],
                "admissions": [
                    {
                        "id": str(a.id),
                        "admitted_at": _iso(a.admitted_at),
                        "status": a.get_status_display(),
                        "admission_type": a.admission_type,
                        "admission_type_label": a.get_admission_type_display(),
                        # Legal status first: the basis lives in the legal admission status.
                        "legal_status_linked": bool(a.legal_status_record_id),
                        "consent_status": (
                            a.get_consent_status_display() if a.consent_status else ""
                        ),
                        "capacity_assessed": a.capacity_assessed,
                        "consent_at": _iso(a.consent_at),
                        "legal_status": a.legal_status,
                        "legal_order_reference": a.legal_order_reference,
                        "legal_order_date": _iso(a.legal_order_date),
                        "legal_review_due_date": _iso(a.legal_review_due_date),
                        "authorizing_professional": a.authorizing_professional,
                        "next_of_kin_notification": a.get_next_of_kin_notification_display(),
                        "next_of_kin_notification_code": a.next_of_kin_notification,
                        "consent_status_code": a.consent_status,
                        "consent_notes": a.consent_notes,
                        "legal_rationale": a.legal_rationale,
                        "oversight_notes": a.oversight_notes,
                        "next_of_kin_notes": a.next_of_kin_notes,
                    }
                    for a in admissions
                ],
            }
        )


class ClientIntakeSummariesView(APIView):
    """Every signed intake for the client, newest first, each as titled sections of
    label / answer (the client report's rendering, restricted fields withheld
    unless the reader may see them). Read-only; audited as a client-record read."""

    @clinical_only()
    def get(self, request, patient_id):
        from . import client_report
        from . import intake as intake_module

        patient = _patient(patient_id)
        labels = services.concept_labels()
        restricted = intake_module.can_view_restricted(request.user)
        intakes = (
            intake_module.episode_intakes(patient)
            .filter(status=IntakeAssessment.STATUS_SIGNED)
            .select_related("author", "signed_by")
            .order_by("-signed_at")
        )
        return Response(
            {"results": [client_report._intake_one(i, labels, restricted) for i in intakes]}
        )


class ClientIntakeView(APIView):
    @clinical_only()
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        intakes = intake_service.episode_intakes(patient).select_related("author")
        for intake in intakes[:1]:
            log_view(intake)
        return Response(
            {
                "results": IntakeAssessmentSerializer(
                    intakes, many=True, context={"request": request}
                ).data
            }
        )

    # No POST: an intake is drafted and signed section by section
    # (care/clients/<id>/intake/draft/ and …/sign/), which checks what is
    # outstanding, reviews carried findings and raises the withdrawal review.
    # The one-shot signed save that skipped all three was removed 2026-11-08.


class IntakeSchemaView(APIView):
    """GET care/intake/schema/ — the served section schema."""

    def get(self, request):
        return Response(intake_schema.served_schema())


def _draft_payload(draft, request):
    from . import intake_risk_tasks

    data = IntakeAssessmentSerializer(draft, context={"request": request}).data
    data["section_overview"] = intake_service.section_overview(draft)
    data["outstanding_now"] = intake_service.outstanding_items(draft)
    data["edit_reason"] = draft.edit_reason
    data["risk_action_tasks"] = intake_risk_tasks.task_rows(draft)
    # A draft cloned from the signed version on opening (autosave may touch it)
    # counts as edited only once its content differs from what was signed; until
    # then the screen shows the signed summary.
    signed = intake_service.latest_signed(draft.patient, draft.episode)
    data["edited"] = draft.status == IntakeAssessment.STATUS_DRAFT and (
        signed is None
        or (draft.sections or {}) != (signed.sections or {})
        or (draft.section_state or {}) != (signed.section_state or {})
    )
    return data


class ClientIntakeDraftView(APIView):
    """GET opens (or creates) the editable draft; PUT autosaves it."""

    @clinical_only()
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        draft = intake_service.open_draft(patient, request.user)
        log_view(draft)
        return Response(_draft_payload(draft, request))

    @clinical_only()
    def put(self, request, patient_id):
        patient = _patient(patient_id)
        draft = intake_service.current_draft(patient)
        if draft is None:
            raise ValidationError({"detail": "There is no draft to save — open the intake first."})
        draft = intake_service.save_draft(draft, request.user, request.data)
        return Response(_draft_payload(draft, request))


class IntakeTaskAssigneesView(APIView):
    """Named, branch-eligible assignees for follow-ups selected in an intake."""

    @clinical_only()
    def get(self, request, patient_id):
        from . import intake_risk_tasks

        patient = _patient(patient_id)
        draft = intake_service.current_draft(patient)
        if draft is None:
            raise ValidationError({"detail": "Open the intake before assigning follow-up tasks."})
        raw_actions = request.query_params.get("actions")
        action_codes = raw_actions.split(",") if raw_actions is not None else None
        return Response(
            {"actions": intake_risk_tasks.assignment_options(draft, action_codes=action_codes)}
        )


class ClientIntakeSignView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        draft = intake_service.current_draft(patient)
        if draft is None:
            raise ValidationError({"detail": "There is no draft to sign."})
        draft = intake_service.sign_intake(
            draft, request.user, request.data.get("completeness"), request.data
        )
        return Response(_draft_payload(draft, request))


class ClientIntakeEditReasonView(APIView):
    """POST {reason}: why the signed intake is being edited (the next version)."""

    @clinical_only()
    def post(self, request, patient_id):
        draft = intake_service.set_edit_reason(_patient(patient_id), request.data.get("reason"))
        return Response(_draft_payload(draft, request))


class ClientMedicationHistoryView(APIView):
    """The shared structured medication list (one store for intake, MAR, discharge)."""

    @clinical_only()
    def get(self, request, patient_id):
        rows = MedicationHistoryEntry.objects.filter(
            patient_id=patient_id, superseded_at__isnull=True
        )
        return Response({"results": MedicationHistorySerializer(rows, many=True).data})

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        serializer = MedicationHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(
            organization=request.user.organization, patient=patient, recorded_by=request.user
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


def _allergy_payload(patient, user=None):
    from . import allergies

    return allergies.payload(patient, user)


class ClientAllergyView(APIView):
    """Allergy status + records for the intake section; one store (AllergyRecord).
    GET the record; POST adds a reaction; PUT sets status / source of information,
    or `confirm: true` for "Confirm — unchanged" (INT-06)."""

    @clinical_only()
    def get(self, request, patient_id):
        return Response(_allergy_payload(_patient(patient_id), request.user))

    @clinical_only()
    def post(self, request, patient_id):
        from . import allergies

        return Response(
            allergies.add_record(_patient(patient_id), request.user, request.data),
            status=status.HTTP_201_CREATED,
        )

    @clinical_only()
    def put(self, request, patient_id):
        from . import allergies

        return Response(allergies.update_status(_patient(patient_id), request.user, request.data))


class AllergyVerifyView(APIView):
    """A clinician confirms (or refutes) a client-reported allergy; PATCH edits a
    record's type / severity / reaction or resolves / refutes it (never deletes)."""

    @clinical_only()
    def patch(self, request, pk):
        from . import allergies

        record = get_object_or_404(
            AllergyRecord,
            pk=pk,
            organization_id=request.user.organization_id,
        )
        return Response(allergies.update_record(record, request.user, request.data))

    @clinical_only()
    def post(self, request, pk):
        record = get_object_or_404(
            AllergyRecord,
            pk=pk,
            organization_id=request.user.organization_id,
        )
        verdict = request.data.get("verification_status")
        if verdict not in ("CONFIRMED", "REFUTED"):
            raise ValidationError({"verification_status": "Use CONFIRMED or REFUTED."})
        from . import allergy_review

        allergy_review.verify(record, request.user, verdict)
        return Response(_allergy_payload(record.patient, request.user))


class AllergyReferView(APIView):
    """The reviewer of a suspected allergy isn't sure and refers the client on."""

    @clinical_only()
    def post(self, request, pk):
        from . import allergy_review

        record = get_object_or_404(
            AllergyRecord,
            pk=pk,
            organization_id=request.user.organization_id,
        )
        allergy_review.refer(record, request.user, request.data)
        return Response(_allergy_payload(record.patient, request.user))


class AllergyReviewersView(APIView):
    """Named clinicians at the client's branch who can be given a suspected-allergy review."""

    @clinical_only()
    def get(self, request, patient_id):
        from . import allergy_review

        return Response({"people": allergy_review.reviewers(_patient(patient_id))})


class MedicationHistoryEntryView(APIView):
    @transaction.atomic
    @clinical_only()
    def put(self, request, pk):
        """Revise an entry without overwriting its prior clinical assertion."""
        entry = get_object_or_404(MedicationHistoryEntry, pk=pk)
        if entry.superseded_at is not None:
            raise ValidationError({"detail": "This medication entry has already been superseded."})

        serializer = MedicationHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        revised = serializer.save(
            organization=entry.organization,
            patient=entry.patient,
            episode=entry.episode,
            recorded_by=request.user,
        )
        entry.superseded_at = timezone.now()
        entry.save(update_fields=["superseded_at", "updated_at"])
        return Response(
            MedicationHistorySerializer(revised).data,
            status=status.HTTP_201_CREATED,
        )

    @clinical_only()
    def delete(self, request, pk):
        """Retire — never delete — an entry (kept for the record)."""
        entry = get_object_or_404(MedicationHistoryEntry, pk=pk)
        entry.superseded_at = timezone.now()
        entry.save(update_fields=["superseded_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ClientOutcomesView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        episode = services.current_or_latest_episode(patient)
        scores = episode_scope.in_current_episode(
            OutcomeScore.objects.filter(patient=patient), patient, episode=episode
        )
        return Response(
            {
                "results": OutcomeScoreSerializer(scores, many=True).data,
                "summary": tools.outcome_summary(patient, episode),
            }
        )


class InstrumentsView(APIView):
    """GET care/instruments/ — served definitions (items, options, bands, approval)."""

    def get(self, request):
        return Response(
            {
                "results": instruments.served(),
                "ews": {"version": ews.VERSION, "approval": ews.APPROVAL},
            }
        )


class ClientToolsView(APIView):
    def get(self, request, patient_id):
        return Response({"results": tools.overview(_patient(patient_id))})


class ToolDecisionView(APIView):
    @clinical_only()
    def post(self, request, patient_id, tool):
        patient = _patient(patient_id)
        tools.decide(
            patient, request.user, tool, request.data.get("status"), request.data.get("reason", "")
        )
        return Response({"results": tools.overview(patient)}, status=status.HTTP_201_CREATED)


class ClientFindingsView(APIView):
    """The shared clinical finding store (findings.py): the current finding per
    domain with its source, time and recorder, and (with ?key=) its history."""

    def get(self, request, patient_id):
        patient = _patient(patient_id)
        log_view(patient)
        key = request.query_params.get("key")
        if key:
            return Response(
                {"results": [findings.payload(f) for f in findings.history(patient, key)]}
            )
        return Response({"results": [findings.payload(f) for f in findings.current(patient)]})


class ClientFindingReviewView(APIView):
    """Confirm a finding unchanged, or update it — a new version; the previous
    value stays in the history."""

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        data = request.data
        stage = str(data.get("stage") or "INTAKE").upper()[:20]
        finding = findings.review(
            patient,
            str(data.get("key") or ""),
            request.user,
            action=data.get("action"),
            stage=stage,
            status=data.get("status"),
            note=data.get("note", ""),
        )
        return Response(findings.payload(finding), status=status.HTTP_201_CREATED)


class ClientAssessmentsView(APIView):
    """Record one completed assessment (items or total) — stored once in
    OutcomeScore and shared by Intake, Care Plan and Outcomes."""

    @clinical_only()
    def post(self, request, patient_id):
        patient = _patient(patient_id)
        data = request.data
        score = tools.record_assessment(
            patient,
            request.user,
            data.get("instrument"),
            answers=data.get("answers"),
            total=data.get("total"),
            positive=data.get("positive"),
            context=data.get("context") or "",
            note=data.get("note") or "",
            detail=data.get("detail"),
            timepoint=data.get("timepoint") or "",
            assessed_at=data.get("assessed_at") or None,
        )
        if (data.get("context") or "") == "WITHDRAWAL":
            from . import withdrawal

            withdrawal.score_recorded(patient, request.user, score.instrument)
        return Response(OutcomeScoreSerializer(score).data, status=status.HTTP_201_CREATED)


class ClientWithdrawalCompleteView(APIView):
    """POST {note?}: withdrawal management for this client is complete."""

    @clinical_only()
    def post(self, request, patient_id):
        from . import withdrawal

        record = withdrawal.complete_management(
            _patient(patient_id), request.user, request.data.get("note") or ""
        )
        return Response({"id": str(record.pk)}, status=status.HTTP_201_CREATED)


class ClientWithdrawalView(APIView):
    """GET: withdrawal-chart status per scale. POST: an 'unable to score' attempt."""

    def get(self, request, patient_id):
        from . import withdrawal

        patient = _patient(patient_id)
        return Response(
            {
                "scales": withdrawal.overview(patient),
                "recommended": withdrawal.recommended_scale(patient),
                "substance": withdrawal.substance_display(patient),
                "benzodiazepine": withdrawal.is_benzodiazepine(patient),
                "management": withdrawal.management_state(patient),
            }
        )

    @clinical_only()
    def post(self, request, patient_id):
        from . import withdrawal

        attempt = withdrawal.record_attempt(
            _patient(patient_id),
            request.user,
            request.data.get("instrument"),
            request.data.get("reason"),
        )
        return Response({"id": str(attempt.pk)}, status=status.HTTP_201_CREATED)


class ClientCarePlanView(APIView):
    def _payload(self, patient, plan):
        data = CarePlanSerializer(plan).data
        data.update(services.care_plan_suggestions(patient, plan))
        return data

    def get(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.get_or_create_care_plan(patient, request.user)
        return Response(self._payload(patient, plan))

    @clinical_only()
    def put(self, request, patient_id):
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        serializer = CarePlanSerializer(plan, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(self._payload(patient, plan))


def _refuse_activity_status(data):
    """An action's status follows its deliveries (Interventions) and the care-plan
    decision, never a direct edit (guide.md 2026-11-18, 2026-11-20)."""
    if "status" in data:
        raise ValidationError(
            {"status": "An action is started and completed by recording its delivery."}
        )


class ClientCarePlanActivitiesView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        _refuse_activity_status(request.data)
        patient = _patient(patient_id)
        plan = services.writable_care_plan(patient, request.user)
        serializer = CarePlanActivitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(
            organization=request.user.organization, care_plan=plan, created_by=request.user
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class CarePlanActivityView(APIView):
    @clinical_only()
    def patch(self, request, pk):
        _refuse_activity_status(request.data)
        activity = get_object_or_404(CarePlanActivity, pk=pk)
        from . import care_plan_delivery

        if activity.care_plan.episode.status not in EpisodeOfCare.OPEN_STATUSES:
            raise services.StateConflict(
                "This care plan's episode has ended, so the plan can no longer be changed."
            )
        if care_plan_delivery.is_signed(activity):
            raise ValidationError(
                {
                    "detail": "This action is in a signed plan. Change it through the plan's next version."
                }
            )
        serializer = CarePlanActivitySerializer(activity, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ClientInterventionsView(APIView):
    def get(self, request, patient_id):
        patient = _patient(patient_id)
        records = episode_scope.in_current_episode(
            patient.interventions.all(), patient
        ).select_related("activity", "provider", "billing_service")
        return Response({"results": InterventionRecordSerializer(records, many=True).data})

    def post(self, request, patient_id):
        patient = _patient(patient_id)
        serializer = InterventionRecordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        activity = serializer.validated_data.get("activity")
        if activity and activity.care_plan.patient_id != patient.id:
            raise PermissionDenied("That care plan action belongs to a different client.")
        # The clinician chose the action here (or "Not linked" on purpose), so
        # the delivery is not linked for them.
        record = services.record_intervention(
            request.user,
            patient,
            {**serializer.validated_data, "auto_link": False},
            activity=activity,
        )
        return Response(InterventionRecordSerializer(record).data, status=status.HTTP_201_CREATED)


class ClientBillingView(APIView):
    def get(self, request, patient_id):
        return Response(services.billing_overview(_patient(patient_id)))


# ── Billing & tariff (doc 15 §1.15) ──


class BillingOverviewView(APIView):
    def get(self, request):
        return Response(services.billing_overview())


class BillingServicesView(APIView):
    def get(self, request):
        services = BillingService.objects.all().prefetch_related("payer_codes__insurer")
        return Response(BillingServiceSerializer(services, many=True).data)

    def post(self, request):
        """A tariff line the Org Admin writes (a service not in the catalogue)."""
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change the facility tariff.")
        from . import tariff

        service = tariff.create_line(request.user.organization, request.data)
        return Response(BillingServiceSerializer(service).data, status=201)


class BillingServiceView(APIView):
    def patch(self, request, pk):
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change the facility tariff.")
        from . import tariff

        service = get_object_or_404(BillingService, pk=pk)
        data = request.data.copy()
        payer_rates = data.pop("payer_rates", None)
        with transaction.atomic():
            serializer = BillingServiceSerializer(service, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            if payer_rates is not None:
                tariff.set_payer_rates(service, payer_rates)
        service.refresh_from_db()
        return Response(BillingServiceSerializer(service).data)


class TariffCatalogueView(APIView):
    """Org Admin → Service Tariff → Add from catalogue (guide.md 2026-11-26)."""

    def get(self, request):
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change the facility tariff.")
        from . import tariff

        return Response(tariff.catalogue_for(request.user.organization_id))

    def post(self, request):
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can change the facility tariff.")
        from . import tariff

        added = tariff.add_from_catalogue(request.user.organization, request.data.get("items"))
        return Response(BillingServiceSerializer(added, many=True).data, status=201)


# ── Dashboard, outpatients, reports (doc 15 §1.3, §1.11, §1.16) ──


def _red_orange_count():
    count = 0
    seen = set()
    for episode in (
        EpisodeOfCare.objects.filter(status__in=EpisodeOfCare.OPEN_STATUSES)
        .select_related("patient")
        .order_by("-period_start")
    ):
        if episode.patient_id in seen:
            continue
        seen.add(episode.patient_id)
        triage = services.latest_signed_triage(episode.patient, episode)
        if triage and triage.priority in ("RED", "ORANGE"):
            count += 1
    return count


def _my_work(user, bounds):
    """The signed-in clinician's own work (owner decision 2026-11-05): their
    clients (caseload), appointments today where they are the clinician, and
    RED / ORANGE among their clients. Their tasks and decisions are counted by
    the page from `care/my-tasks/`, which it loads anyway for the charts, so the
    task list is built once per dashboard load, not twice."""
    from apps.client_registry.views import caseload_patients

    from . import care_plan_delivery

    clients = list(caseload_patients(user))
    at_risk = []
    for patient in clients:
        triage = services.latest_signed_triage(patient)
        if triage and triage.priority in ("RED", "ORANGE"):
            at_risk.append(
                {
                    "patient_id": str(patient.id),
                    "name": patient.get_full_name(),
                    "priority": triage.priority,
                }
            )
    at_risk.sort(key=lambda r: (r["priority"] != "RED", r["name"]))
    return {
        "clients": len(clients),
        "interventions": care_plan_delivery.my_intervention_counts(user),
        "appointments_today": _todays_appointments(bounds, provider=user),
        "red_orange": at_risk,
    }


def _todays_appointments(bounds, provider=None):
    """Today's appointments (only this clinician's, when `provider` is given), in
    time order, with what was sent to the client about each
    (apps.client_registry.appointment_messages)."""
    from apps.client_registry import appointment_messages

    appointments = Appointment.objects.filter(
        scheduled_for__gte=bounds[0], scheduled_for__lt=bounds[1]
    ).exclude(status="CANCELLED")
    if provider is not None:
        appointments = appointments.filter(provider=provider)
    rows = []
    for a in appointments.select_related("patient", "provider").order_by("scheduled_for")[:50]:
        rows.append(
            {
                "id": str(a.id),
                "patient_id": str(a.patient_id),
                "patient": a.patient.get_full_name(),
                "scheduled_for": _iso(a.scheduled_for),
                "appointment_type": a.appointment_type,
                "mode": a.get_mode_display(),
                "status": a.status,
                "status_label": a.get_status_display(),
                "provider": a.provider.get_full_name() if a.provider_id else "",
                "messages": appointment_messages.status(a),
            }
        )
    return rows


class DashboardView(APIView):
    def get(self, request):
        from apps.client_registry.views import CaseloadView

        from . import group_programme

        now = timezone.now()
        today = facility_time.local_date(now)
        today_bounds = facility_time.day_bounds(today)
        week_start = today - timedelta(days=today.weekday())
        patients = Patient.objects.filter(archived_at__isnull=True)
        admitted_ids = set(
            Admission.objects.filter(status__in=services.CURRENT_ADMISSION_STATUSES).values_list(
                "patient_id", flat=True
            )
        )
        total = patients.count()
        inpatients = len(admitted_ids)
        # In care as an outpatient: an open episode and not admitted (not "everyone
        # ever registered minus inpatients", which counted discharged clients too).
        in_care_ids = set(
            EpisodeOfCare.objects.filter(
                status__in=EpisodeOfCare.OPEN_STATUSES, patient__archived_at__isnull=True
            ).values_list("patient_id", flat=True)
        )
        outpatients = len(in_care_ids - admitted_ids)
        beds_available = Bed.objects.filter(status="AVAILABLE").count()
        worklist = services.triage_worklist()
        caseload = CaseloadView().get(request).data["results"]
        follow_ups = services.follow_up_overview("upcoming", now)["counts"]
        return Response(
            {
                "total_clients": total,
                "new_this_week": patients.filter(
                    registered_at__gte=facility_time.combine_local(week_start)
                ).count(),
                "inpatients": inpatients,
                "beds_available": beds_available,
                "outpatients": outpatients,
                # New today among those outpatients — the same group as the number above.
                "outpatients_new_today": patients.filter(
                    registered_at__gte=today_bounds[0],
                    registered_at__lt=today_bounds[1],
                    id__in=in_care_ids - admitted_ids,
                ).count(),
                "red_orange": _red_orange_count(),
                "triage_due": len(worklist),
                "triage_overdue": sum(1 for item in worklist if item["is_overdue"]),
                "psychiatry_queued": len(services.psychiatry_queue()),
                "caseload_count": len(caseload),
                "appointments_today": Appointment.objects.filter(
                    scheduled_for__gte=today_bounds[0], scheduled_for__lt=today_bounds[1]
                )
                .exclude(status="CANCELLED")
                .count(),
                "follow_ups_overdue": follow_ups["overdue"],
                "discharged_without_follow_up": follow_ups["unbooked"],
                **group_programme.dashboard_counts(),
                # Enough for a few pages on the dashboard (10 a page).
                "recent_activity": services.recent_activity(limit=40),
                "triage_arrivals": [_worklist_row(i) for i in worklist[:5]],
                "todays_appointments": _todays_appointments(today_bounds),
                "mine": _my_work(request.user, today_bounds),
                "generated_at": _iso(now),
            }
        )


OVERVIEW_ROWS = [
    ("clients_in_care", "Clients in care (an open episode)"),
    ("awaiting_triage", "Awaiting triage"),
    ("rechecks_due", "Triage re-checks due"),
    ("triages_signed_today", "Triages signed today"),
    ("inpatients", "Inpatients"),
    ("occupied_beds", "Occupied beds"),
    ("total_beds", "Total beds"),
    ("appointments_today", "Appointments today"),
]


def operational_overview():
    """The figures as they stand now (or today), within the request's tenant and
    branch scope."""
    today_bounds = facility_time.day_bounds(facility_time.local_date())
    worklist = services.triage_worklist()
    in_care = set(
        EpisodeOfCare.objects.filter(
            status__in=EpisodeOfCare.OPEN_STATUSES, patient__archived_at__isnull=True
        ).values_list("patient_id", flat=True)
    )
    latest_priority = {}
    for episode in (
        EpisodeOfCare.objects.filter(
            status__in=EpisodeOfCare.OPEN_STATUSES,
            patient_id__in=in_care,
        )
        .select_related("patient")
        .order_by("-period_start")
    ):
        if episode.patient_id in latest_priority:
            continue
        triage = services.latest_signed_triage(episode.patient, episode)
        if triage:
            latest_priority[episode.patient_id] = triage.priority
    priorities = list(latest_priority.values())
    beds = Bed.objects.all()
    return {
        "clients_in_care": len(in_care),
        "awaiting_triage": sum(1 for i in worklist if i["status"] != "RECHECK_DUE"),
        "rechecks_due": sum(1 for i in worklist if i["status"] == "RECHECK_DUE"),
        "triages_signed_today": TriageAssessment.objects.filter(
            status="COMPLETED",
            signed_at__gte=today_bounds[0],
            signed_at__lt=today_bounds[1],
            triage_encounter__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
        ).count(),
        "inpatients": Admission.objects.filter(
            status__in=services.CURRENT_ADMISSION_STATUSES
        ).count(),
        "occupied_beds": beds.filter(status="OCCUPIED").count(),
        "total_beds": beds.count(),
        "appointments_today": Appointment.objects.filter(
            scheduled_for__gte=today_bounds[0], scheduled_for__lt=today_bounds[1]
        )
        .exclude(status="CANCELLED")
        .count(),
        "priority_distribution": [
            {"priority": p, "count": priorities.count(p)}
            for p in sorted(PRIORITY_ORDER, key=PRIORITY_ORDER.get)
        ],
    }


class ReportsView(APIView):
    """Operational overview: figures as they stand now (or today). The
    period-based clinical counts are the Clinical Report (clinical_report.py)."""

    def get(self, request):
        return Response(operational_overview())


class ReportsPrintView(APIView):
    """The Operational overview as a file: preview, `?output=pdf`, `?output=xlsx`
    or `?output=csv` (apps.documents.tabular). Counts only; every download is a
    VIEW entry in the audit log, naming the format."""

    def get(self, request):
        from apps.documents import printing, tabular
        from apps.sysadmin_audit.audit import write_event
        from apps.sysadmin_audit.models import AuditLogEntry
        from apps.tenancy.context import get_active_branch_id
        from apps.tenancy.models import Branch

        data = operational_overview()
        organization = request.user.organization
        branch_id = get_active_branch_id()
        branch = Branch.objects.filter(pk=branch_id).first() if branch_id else None
        now = timezone.now()
        as_at = facility_time.local_format(now, "%d %b %Y %H:%M")
        scope = branch.name if branch else "All branches you can open"
        report = tabular.TabularReport(
            title="Operational overview",
            filename=printing.safe_filename(
                "operational-overview", branch.name if branch else "", facility_time.local_date()
            ),
            about=[
                ("Organisation", organization.name),
                ("Branch", scope),
                ("As at", as_at),
                ("Compiled by", user_display(request.user)),
            ],
            sheets=[
                tabular.Sheet(
                    "Overview",
                    ["Branch", "As at", "Figure", "Value"],
                    [[scope, as_at, label, data[key]] for key, label in OVERVIEW_ROWS],
                ),
                tabular.Sheet(
                    "Triage priority",
                    ["Branch", "As at", "Latest triage priority", "Clients in care"],
                    [
                        [scope, as_at, row["priority"], row["count"]]
                        for row in data["priority_distribution"]
                    ],
                ),
            ],
            notes=[
                "Figures as they stand at the time shown; the period counts are the "
                "Clinical Report.",
                "Each client in care is counted once, by their latest signed triage.",
            ],
        )
        write_event(
            organization.id,
            AuditLogEntry.ACTION_VIEW,
            "care_pathway.operationaloverview",
            branch.id if branch else "all",
            {"output": tabular.output_label(request)},
        )
        spreadsheet = tabular.wanted(request)
        if spreadsheet:
            return tabular.respond(report, spreadsheet)
        return tabular.render_pdf_table(
            request,
            report,
            printing.letterhead(organization, branch or printing.default_branch(organization)),
            meta=[("As at", as_at), ("Branch", scope)],
            end_meta=f"Compiled {as_at} by {user_display(request.user)}.",
        )


# ── Legal & consent, alerts, chart thresholds (docs/15 §1.9, §1.2) ──


def _template_payload(template):
    if template is None:
        return None
    return {
        "id": str(template.id),
        "consent_type": template.consent_type,
        "version": template.version,
        "text": template.text,
        "active": template.active,
        "created_at": _iso(template.created_at),
        "created_by": user_display(template.created_by),
    }


class ConsentTemplatesView(APIView):
    """GET all versions; POST a new version (Org Admin), which becomes the
    active wording and retires the previous one."""

    def get(self, request):
        return Response(
            {
                "results": [_template_payload(t) for t in ConsentTemplate.objects.all()],
                # Every wording a facility can set, including each consent document's.
                "types": [
                    {"type": code, "label": label}
                    for code, label in ConsentTemplate.CONSENT_TYPE_CHOICES
                ],
            }
        )

    def post(self, request):
        if not _is_org_admin(request.user):
            raise PermissionDenied("Only an Org Admin can set the facility's consent wording.")
        consent_type = request.data.get("consent_type") or "DATA_SHARING_HIE"
        version = (request.data.get("version") or "").strip()
        text = (request.data.get("text") or "").strip()
        errors = {}
        if consent_type not in dict(ConsentTemplate.CONSENT_TYPE_CHOICES):
            errors["consent_type"] = "Unknown consent type."
        if not version:
            errors["version"] = "Give this wording a version label."
        if not text:
            errors["text"] = "Enter the consent wording."
        if ConsentTemplate.objects.filter(consent_type=consent_type, version=version).exists():
            errors["version"] = "That version label is already used."
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        ConsentTemplate.objects.filter(consent_type=consent_type, active=True).update(active=False)
        template = ConsentTemplate.objects.create(
            organization=request.user.organization,
            consent_type=consent_type,
            version=version,
            text=text,
            created_by=request.user,
        )
        return Response(_template_payload(template), status=status.HTTP_201_CREATED)


CLIENT_CONSENT_TYPES = (
    "DATA_SHARING_HIE",
    "AI_NOTE_PROCESSING",
    "APPOINTMENT_SMS",
    "APPOINTMENT_EMAIL",
)
# Consent types whose wording is held under another template type.
TEMPLATE_FOR = {
    "APPOINTMENT_SMS": "APPOINTMENT_MESSAGES",
    "APPOINTMENT_EMAIL": "APPOINTMENT_MESSAGES",
}


class ClientConsentView(APIView):
    """POST {granted, consent_type?} — capture or withdraw a client consent
    (HIE data sharing by default, or AI-assisted note processing) against the
    facility's active wording, snapshotted into the immutable ConsentRecord."""

    def post(self, request, patient_id):
        from apps.client_registry.consent import capture_consent

        patient = _patient(patient_id)
        if "granted" not in request.data:
            return Response({"granted": "Required."}, status=status.HTTP_400_BAD_REQUEST)
        consent_type = request.data.get("consent_type") or "DATA_SHARING_HIE"
        if consent_type not in CLIENT_CONSENT_TYPES:
            return Response(
                {"consent_type": "Unknown consent type."}, status=status.HTTP_400_BAD_REQUEST
            )
        template = ConsentTemplate.objects.filter(
            consent_type=TEMPLATE_FOR.get(consent_type, consent_type), active=True
        ).first()
        if template is None:
            return Response(
                {
                    "detail": "No consent wording is configured for this facility. An Org "
                    "Admin must set it before consent can be recorded."
                },
                status=status.HTTP_409_CONFLICT,
            )
        record = capture_consent(
            patient,
            request.user,
            bool(request.data["granted"]),
            template.version,
            template.text,
            consent_type=consent_type,
        )
        return Response(
            {
                "id": str(record.id),
                "granted": record.granted,
                "consent_text_version": record.consent_text_version,
                "captured_at": _iso(record.captured_at),
            },
            status=status.HTTP_201_CREATED,
        )


class ResolveAlertView(APIView):
    @clinical_only()
    def post(self, request, pk):
        alert = get_object_or_404(ClinicalAlert, pk=pk)
        if alert.status != "RESOLVED":
            alert.status = "RESOLVED"
            alert.resolved_at = timezone.now()
            alert.resolved_by = request.user
            alert.save(update_fields=["status", "resolved_at", "resolved_by", "updated_at"])
        return Response({"id": str(alert.id), "status": alert.status})


class TriageThresholdsView(APIView):
    """The approved vital-sign thresholds, so charts can draw them."""

    def get(self, request):
        return Response(
            {
                "rules_version": triage_rules.RULES_VERSION,
                "vital_thresholds": triage_rules.VITAL_THRESHOLDS,
                "recheck_interval_minutes": triage_rules.RECHECK_INTERVAL_MINUTES,
                "triage_target_minutes": triage_rules.TRIAGE_TARGET_MINUTES,
            }
        )


# ── Follow-up (docs/17-DISCHARGE-AND-FOLLOW-UP.md) ──


def _uuid_or_404(value):
    import uuid

    from django.http import Http404

    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise Http404 from exc


class FollowUpsView(APIView):
    """GET care/follow-ups/?bucket=upcoming|overdue|missed|unbooked; POST books one."""

    def get(self, request):
        bucket = request.query_params.get("bucket", "upcoming")
        if bucket not in services.FOLLOW_UP_BUCKETS:
            from rest_framework.exceptions import ValidationError

            raise ValidationError(
                {"bucket": f"Use one of {', '.join(services.FOLLOW_UP_BUCKETS)}."}
            )
        return Response(services.follow_up_overview(bucket))

    def post(self, request):
        admission = None
        origin = "MANUAL"
        if request.data.get("admission"):
            admission = get_object_or_404(
                Admission.objects.select_related("patient", "episode"),
                pk=_uuid_or_404(request.data["admission"]),
            )
            patient = admission.patient
            origin = "DISCHARGE"
        else:
            patient = _patient(_uuid_or_404(request.data.get("patient")))
        appointment = services.book_follow_up(
            request.user,
            patient,
            request.data,
            episode=admission.episode if admission else None,
            admission=admission,
            origin=origin,
        )
        return Response(
            services._follow_up_row(appointment, services.concept_labels()),
            status=status.HTTP_201_CREATED,
        )


# ── Discharge planning (docs/17-DISCHARGE-AND-FOLLOW-UP.md) ──


def _admission(pk):
    return get_object_or_404(
        Admission.objects.select_related(
            "patient", "bed__ward", "encounter", "episode", "consultant"
        ),
        pk=pk,
    )


def _require_full_access(user, admission, summary=None):
    if not services.can_view_discharge_in_full(user, admission, summary):
        raise PermissionDenied(
            "Discharge content is confidential to the care team. Ask the care team or an Org Admin."
        )


def _discharge_payload(user, admission):
    latest = services.latest_discharge(admission)
    full = services.can_view_discharge_in_full(user, admission, latest)
    if latest and full:
        log_view(latest)
    return {
        "admission": {
            "id": str(admission.id),
            "patient_id": str(admission.patient_id),
            "patient_name": admission.patient.get_full_name(),
            "citramac_number": admission.patient.citramac_number,
            "bed_label": f"{admission.bed.ward.name} · Bed {admission.bed.bed_number}",
            "admission_type": admission.admission_type,
            "admitted_at": admission.admitted_at.isoformat(),
            "status": admission.status,
            "discharged_at": _iso(admission.discharged_at),
            "consultant_name": user_display(admission.consultant),
            "legacy_summary": admission.discharge_summary if full else "",
        },
        "restricted": not full,
        "summary": services.serialize_discharge(latest, full) if latest else None,
        "context": services.discharge_context(admission) if full else None,
        # The client's acknowledgement of leaving against advice (2026-11-26).
        "against_advice": against_advice.status(admission) if full else None,
        "versions": [
            {
                "id": str(v.id),
                "version": v.version,
                "status": v.status,
                "signed_at": _iso(v.signed_at),
                "signed_by_name": user_display(v.signed_by),
            }
            for v in DischargeSummary.objects.filter(admission=admission).order_by("-version")
        ],
    }


class DischargeWorklistView(APIView):
    """GET care/discharges/ — current inpatients and the last 30 days of discharges."""

    def get(self, request):
        return Response(services.discharge_worklist())


class AdmissionDischargeView(APIView):
    """GET the discharge form's data; PUT saves the draft."""

    def get(self, request, pk):
        return Response(_discharge_payload(request.user, _admission(pk)))

    def put(self, request, pk):
        admission = _admission(pk)
        _require_full_access(request.user, admission, services.latest_discharge(admission))
        services.save_discharge_draft(admission, request.user, request.data)
        return Response(_discharge_payload(request.user, admission))


class AdmissionDischargeSignView(APIView):
    """POST — sign the discharge and discharge the client (or sign an amendment)."""

    def post(self, request, pk):
        admission = _admission(pk)
        _require_full_access(request.user, admission, services.latest_discharge(admission))
        services.sign_discharge(admission, request.user, request.data)
        return Response(_discharge_payload(request.user, _admission(pk)))


class AdmissionAgainstAdviceView(APIView):
    """POST care/admissions/<id>/against-advice/ — the client's acknowledgement of
    leaving against medical advice: drawn, or unable / refused with the reason,
    witnessed. Never a condition of the discharge."""

    @clinical_only()
    def post(self, request, pk):
        admission = _admission(pk)
        _require_full_access(request.user, admission, services.latest_discharge(admission))
        against_advice.record(admission, request.user, request.data)
        return Response(_discharge_payload(request.user, admission), status=status.HTTP_201_CREATED)


class DischargeAmendView(APIView):
    """POST care/discharges/<id>/amend/ — start a new version of a signed summary."""

    def post(self, request, pk):
        summary = get_object_or_404(DischargeSummary.objects.select_related("admission"), pk=pk)
        admission = _admission(summary.admission_id)
        _require_full_access(request.user, admission, summary)
        services.amend_discharge(summary, request.user)
        return Response(_discharge_payload(request.user, admission), status=status.HTTP_201_CREATED)


class DischargeFhirView(APIView):
    """GET care/discharges/<id>/fhir/ — the signed summary as a FHIR document Bundle."""

    def get(self, request, pk):
        from .fhir import build_discharge_bundle

        summary = get_object_or_404(
            DischargeSummary.objects.select_related("admission__patient"), pk=pk
        )
        _require_full_access(request.user, summary.admission, summary)
        if summary.status != "COMPLETED":
            from .services import StateConflict

            raise StateConflict("Only a signed discharge summary can be exported.")
        log_view(summary)
        return Response(build_discharge_bundle(summary))


# ── proposals, capacity, consent, notes, episode outcome ──


def _proposal_row(p):
    return {
        "id": str(p.pk),
        "source": p.source,
        "row": p.row,
        "option": p.option,
        "status": p.status,
        "reason": p.reason,
        "created_at": _iso(p.created_at),
        "decided_at": _iso(p.decided_at),
        "decided_by": user_display(p.decided_by),
    }


class ClientProposalsView(APIView):
    def get(self, request, patient_id):
        from .models import RiskProposal

        patient = _patient(patient_id)
        rows = episode_scope.in_current_episode(
            RiskProposal.objects.filter(patient=patient), patient
        )
        return Response({"results": [_proposal_row(p) for p in rows]})


class ProposalDecisionView(APIView):
    @clinical_only()
    def post(self, request, pk):
        from . import records
        from .models import RiskProposal

        proposal = get_object_or_404(RiskProposal, pk=pk)
        records.decide_proposal(
            proposal, request.user, request.data.get("action"), request.data.get("reason") or ""
        )
        return Response(_proposal_row(proposal))


def _capacity_row(a):
    return {
        "id": str(a.pk),
        "decision": a.decision,
        "other_decision": a.other_decision,
        "understand": a.understand,
        "retain": a.retain,
        "weigh": a.weigh,
        "communicate": a.communicate,
        "outcome": a.outcome,
        "reassess_by": a.reassess_by,
        "note": a.note,
        "assessed_by": user_display(a.assessed_by),
        "assessed_at": _iso(a.assessed_at),
    }


class ClientCapacityView(APIView):
    def get(self, request, patient_id):
        from . import records
        from .models import CapacityAssessment

        patient = _patient(patient_id)
        return Response(
            {
                "current": [_capacity_row(a) for a in records.current_capacity(patient)],
                "history": [
                    _capacity_row(a)
                    for a in episode_scope.in_current_episode(
                        CapacityAssessment.objects.filter(patient=patient), patient
                    )
                ],
            }
        )

    def post(self, request, patient_id):
        from . import records

        a = records.record_capacity(_patient(patient_id), request.user, request.data)
        return Response(_capacity_row(a), status=status.HTTP_201_CREATED)


def _consent_row(c):
    from apps.documents import signatures

    from .services import concept_labels

    scope_label = concept_labels().get(("capacity-decision", c.scope), c.scope)
    if c.scope == "OTHER" and c.scope_detail:
        scope_label = f"{scope_label}: {c.scope_detail}"
    return {
        "id": str(c.pk),
        "scope": c.scope,
        "scope_label": scope_label,
        "scope_detail": c.scope_detail,
        "party": c.party,
        "method": c.method,
        "given_by_name": c.given_by_name,
        "warnings": c.warnings,
        "recorded_at": _iso(c.recorded_at),
        "recorded_by": user_display(c.recorded_by),
        "completed_at": _iso(c.completed_at),
        "open_deferred": c.party == "DEFERRED" and not c.completed_at,
        "signatures": [signatures.signature_row(r) for r in c.signatures.all()],
    }


def _require_clinical(request, what):
    if not is_clinical_staff(request.user):
        raise PermissionDenied(f"Only clinical staff can {what}.")


class ClientVisitConsentView(APIView):
    def get(self, request, patient_id):
        from .models import VisitConsent

        return Response(
            {
                "results": [
                    _consent_row(c)
                    for c in episode_scope.in_current_episode(
                        VisitConsent.objects.filter(patient=_patient(patient_id)),
                        _patient(patient_id),
                    ).prefetch_related("signatures")
                ]
            }
        )

    def post(self, request, patient_id):
        from . import records

        _require_clinical(request, "record a consent")
        c = records.record_visit_consent(_patient(patient_id), request.user, request.data)
        return Response(_consent_row(c), status=status.HTTP_201_CREATED)


class VisitConsentCompleteView(APIView):
    def post(self, request, pk):
        from . import records
        from .models import VisitConsent

        _require_clinical(request, "complete a consent")
        return Response(
            _consent_row(
                records.complete_deferred(
                    get_object_or_404(VisitConsent, pk=pk), request.user, request.data
                )
            )
        )


class VisitConsentFhirView(APIView):
    """GET one decision consent as FHIR R4 (Consent + signature Provenance)."""

    def get(self, request, pk):
        from apps.documents import consent_fhir

        from .models import VisitConsent

        _require_clinical(request, "export a consent")
        consent = get_object_or_404(VisitConsent, pk=pk)
        bundle = consent_fhir.build_visit_consent_bundle(consent)
        write_event(
            consent.organization_id,
            AuditLogEntry.ACTION_VIEW,
            "care_pathway.visitconsent",
            consent.pk,
            {"output": "fhir"},
        )
        return Response(bundle)


def _note_type_display(code):
    """Includes inactive codes, which the served value set leaves out."""
    from .models import LocalConcept

    concept = LocalConcept.objects.filter(valueset_id="note-type", code=code).first()
    return concept.display if concept else code


def _note_row(n):
    return {
        "id": str(n.pk),
        "note_type": n.note_type,
        "note_type_display": _note_type_display(n.note_type),
        "text": n.text,
        "status": n.status,
        "amends": str(n.amends_id) if n.amends_id else None,
        "author": user_display(n.author),
        # Lets the author re-open their own draft (only the author may edit or sign it).
        "author_id": str(n.author_id) if n.author_id else None,
        "created_at": _iso(n.created_at),
        "signed_at": _iso(n.signed_at),
    }


class ClientNotesView(APIView):
    def get(self, request, patient_id):
        from .models import ProgressNote

        return Response(
            {
                "results": [
                    _note_row(n)
                    for n in episode_scope.in_current_episode(
                        ProgressNote.objects.filter(patient=_patient(patient_id)),
                        _patient(patient_id),
                    )
                ]
            }
        )

    @clinical_only()
    def post(self, request, patient_id):
        from . import records
        from .models import ProgressNote

        patient = _patient(patient_id)
        data = dict(request.data)
        if request.data.get("amends"):
            # An addendum corrects a signed note about the same client only.
            data["amends"] = get_object_or_404(
                ProgressNote, pk=request.data["amends"], status="SIGNED", patient=patient
            )
        return Response(
            _note_row(records.save_note(patient, request.user, data)),
            status=status.HTTP_201_CREATED,
        )


class NoteView(APIView):
    @clinical_only()
    def put(self, request, pk):
        from . import records
        from .models import ProgressNote

        note = get_object_or_404(ProgressNote, pk=pk)
        _refuse_psychiatry_note(note)
        if note.status == "DRAFT" and note.author_id != request.user.id:
            raise PermissionDenied("Only the author can edit a draft.")
        return Response(
            _note_row(records.save_note(note.patient, request.user, request.data, note))
        )

    @clinical_only()
    def post(self, request, pk):
        from . import records
        from .models import ProgressNote

        note = get_object_or_404(ProgressNote, pk=pk)
        _refuse_psychiatry_note(note)
        return Response(_note_row(records.sign_note(note, request.user)))


def _refuse_psychiatry_note(note):
    """A psychiatric assessment is edited and signed in the psychiatry module,
    which keeps its structured data and checks it has content before signing."""
    from .psychiatry_module import NOTE_TYPE

    if note.note_type == NOTE_TYPE and note.status == "DRAFT":
        raise ValidationError({"detail": "Edit and sign this assessment in the psychiatry module."})


class ClientEpisodeOutcomeView(APIView):
    def get(self, request, patient_id):
        from .models import EpisodeOutcome

        rows = EpisodeOutcome.objects.filter(patient=_patient(patient_id)).order_by("-recorded_at")
        return Response(
            {
                "results": [
                    {
                        "episode": str(o.episode_id),
                        "outcome": o.outcome,
                        "destination": o.destination,
                        "reason": o.reason,
                        "recorded_at": _iso(o.recorded_at),
                        "by": user_display(o.recorded_by),
                    }
                    for o in rows
                ]
            }
        )

    @clinical_only()
    def post(self, request, patient_id):
        from . import records

        d = request.data
        o = records.close_episode(
            _patient(patient_id),
            request.user,
            d.get("outcome"),
            d.get("destination") or "",
            d.get("reason") or "",
        )
        return Response(
            {"episode": str(o.episode_id), "outcome": o.outcome}, status=status.HTTP_201_CREATED
        )


class ClientNewEpisodeView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        from . import records

        ep = records.start_new_episode(
            _patient(patient_id), request.user, request.data.get("presenting") or ""
        )
        return Response({"episode": str(ep.pk)}, status=status.HTTP_201_CREATED)


class ClientTherapyView(APIView):
    def get(self, request, patient_id):
        from . import therapy

        return Response(therapy.overview(_patient(patient_id), request.user))

    def post(self, request, patient_id):
        from . import therapy

        e = therapy.start_therapy(_patient(patient_id), request.user, request.data)
        return Response({"id": str(e.pk)}, status=status.HTTP_201_CREATED)


class TherapyConfidentialityView(APIView):
    def post(self, request, pk):
        from . import therapy
        from .models import TherapyEpisode

        therapy.require_deliver(request.user)
        therapy.agree_confidentiality(get_object_or_404(TherapyEpisode, pk=pk))
        return Response({"confidentiality_agreed": True})


class TherapyPlanView(APIView):
    """PATCH care/therapy/<id>/plan/ — sessions planned for the course of therapy."""

    def patch(self, request, pk):
        from . import therapy
        from .models import TherapyEpisode

        therapy.require_deliver(request.user)
        episode = therapy.set_planned_sessions(
            get_object_or_404(TherapyEpisode, pk=pk), request.data.get("planned_sessions")
        )
        return Response({"planned_sessions": episode.planned_sessions})


class ClientTherapySessionView(APIView):
    def post(self, request, patient_id):
        from . import therapy

        s = therapy.record_session(
            _patient(patient_id), request.user, request.data.get("episode"), request.data
        )
        return Response({"id": str(s.pk)}, status=status.HTTP_201_CREATED)


class ClientOatView(APIView):
    def get(self, request, patient_id):
        from .models import NaloxoneSupply, OatEnrolment

        patient = _patient(patient_id)
        return Response(
            {
                "enrolments": [
                    {
                        "id": str(o.pk),
                        "medicine": o.medicine,
                        "clinic": o.clinic,
                        "status": o.status,
                        "prescribed_dose": o.prescribed_dose,
                        "supervised_dispensing": o.supervised_dispensing,
                        "status_reason": o.status_reason,
                    }
                    for o in episode_scope.in_current_episode(
                        OatEnrolment.objects.filter(patient=patient), patient
                    )
                ],
                "naloxone": [
                    {
                        "id": str(n.pk),
                        "outcome": n.outcome,
                        "quantity": n.quantity,
                        "training_given": n.training_given,
                        "at": _iso(n.given_at),
                    }
                    for n in episode_scope.in_current_episode(
                        NaloxoneSupply.objects.filter(patient=patient), patient
                    )
                ],
            }
        )

    @clinical_only()
    def post(self, request, patient_id):
        from . import oat

        e = oat.refer(_patient(patient_id), request.user, request.data)
        return Response({"id": str(e.pk)}, status=status.HTTP_201_CREATED)


class OatStatusView(APIView):
    @clinical_only()
    def post(self, request, pk):
        from . import oat
        from .models import OatEnrolment

        d = request.data
        e = oat.update_status(
            get_object_or_404(OatEnrolment, pk=pk),
            request.user,
            d.get("status"),
            d.get("dose") or "",
            d.get("reason") or "",
            d.get("supervised_dispensing"),
        )
        return Response({"id": str(e.pk), "status": e.status})


class ClientNaloxoneView(APIView):
    @clinical_only()
    def post(self, request, patient_id):
        from . import oat

        d = request.data
        n = oat.record_naloxone(
            _patient(patient_id),
            request.user,
            d.get("outcome"),
            d.get("quantity"),
            d.get("training_given"),
        )
        return Response({"id": str(n.pk)}, status=status.HTTP_201_CREATED)


class AppointmentMissedView(APIView):
    def post(self, request, pk):
        from . import records

        appt = get_object_or_404(Appointment, pk=pk)
        records.mark_missed(appt, request.user, request.data.get("reason"))
        return Response({"status": appt.status, "missed_reason": appt.missed_reason})


class AppointmentRecontactedView(APIView):
    def post(self, request, pk):
        from . import records

        appt = records.action_missed(get_object_or_404(Appointment, pk=pk), request.user)
        return Response({"dna_actioned_at": _iso(appt.dna_actioned_at)})


class ClientLabsView(APIView):
    def get(self, request, patient_id):
        from . import labs

        return Response(labs.lab_overview(_patient(patient_id), request.user))

    @clinical_only()
    def post(self, request, patient_id):
        from . import labs

        orders = labs.place_orders(
            _patient(patient_id),
            request.user,
            request.data.get("codes") or [],
            priority=request.data.get("priority") or "routine",
            reason=request.data.get("reason") or "",
        )
        return Response({"orders": [str(o.pk) for o in orders]}, status=status.HTTP_201_CREATED)


class LabAcknowledgeView(APIView):
    def post(self, request, pk):
        from apps.lims.models import LabResult

        from . import labs

        labs.acknowledge(
            get_object_or_404(LabResult, pk=pk), request.user, request.data.get("note") or ""
        )
        return Response({"acknowledged": True})


class ClientLegalFormsView(APIView):
    def get(self, request, patient_id):
        from . import legal_forms
        from .models import LegalForm

        patient = _patient(patient_id)
        rows = episode_scope.in_current_episode(LegalForm.objects.filter(patient=patient), patient)
        return Response(
            {
                "catalogue": [
                    {"key": f["key"], "title": f["title"]} for f in legal_forms.catalogue()
                ],
                "results": [
                    {
                        "id": str(f.pk),
                        "form_key": f.form_key,
                        "status": f.status,
                        "signed_at": _iso(f.signed_at),
                        "signed_by": user_display(f.signed_by),
                    }
                    for f in rows
                ],
            }
        )

    def post(self, request, patient_id):
        from . import legal_forms

        f = legal_forms.prepare(
            _patient(patient_id),
            request.user,
            request.data.get("form_key"),
            request.data.get("content"),
        )
        return Response({"id": str(f.pk)}, status=status.HTTP_201_CREATED)


class LegalFormSignView(APIView):
    def post(self, request, pk):
        from . import legal_forms
        from .models import LegalForm

        f = legal_forms.sign(get_object_or_404(LegalForm, pk=pk), request.user)
        return Response({"id": str(f.pk), "status": f.status})


class ClientModulesView(APIView):
    def get(self, request, patient_id):
        from . import care_plan

        return Response({"recommended": care_plan.recommended_modules(_patient(patient_id))})


class WardBoardTableView(APIView):
    def get(self, request):
        from . import attention

        return Response({"results": attention.ward_board()})
