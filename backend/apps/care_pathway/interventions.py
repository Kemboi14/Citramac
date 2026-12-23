"""
Intervention modules (mockup v4 stage 5): SBAR handover, observation & safety,
observation sets (EWS), prescribing checks and structured orders, the MAR and
restrictive practice.

What is deliberately *not* here (guide.md §6): a drug formulary, interaction
rules, maximum-dose ceilings or class duplication — those need a licensed or
national source (VERIFY). The prescribing check says so in every result instead
of implying a clean bill of health. Timed monitoring schedules are
configuration (settings), not clinical advice.
"""

import uuid
from datetime import time, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission, users_with_permission
from apps.pharmacy.controlled import controlled_ids

from . import allergy_review, episode_scope
from . import ews as ews_module
from . import facility_time, mental_state
from .models import (
    ClinicalAlert,
    MedicationHistoryEntry,
    ObservationEntry,
    ObservationLevelChange,
    ObserverHandover,
    OutcomeScore,
    RestrictiveCheck,
    RestrictivePracticeEpisode,
)

# ── observation level ──
# code → (display, minutes between signed entries). VERIFY with the facility policy.
OBS_LEVELS = {
    "GENERAL_HOURLY": ("General (hourly)", 60),
    "INTERMITTENT_15": ("Intermittent (every 15 min)", 15),
    "EYESIGHT": ("Within eyesight (continuous)", 15),
    "ARMS_LENGTH": ("Within arm's length (1:1)", 15),
}
CONTINUOUS = {"EYESIGHT", "ARMS_LENGTH"}
LOCATIONS = [
    "Main waiting area",
    "Quiet room",
    "Safe (low-stimulus) room",
    "Medical bay / resus",
    "Ward bed",
    "Day room",
    "Garden / outside area",
    "Off ward (escorted)",
]
ENGAGEMENT = [
    "Engaged — talked with observer",
    "Withdrawn",
    "Agitated",
    "Asleep — breathing observed",
    "Off ward",
]


def served_observation():
    return {
        "levels": [
            {"code": c, "display": d, "interval_minutes": m} for c, (d, m) in OBS_LEVELS.items()
        ],
        "locations": LOCATIONS,
        "engagement": ENGAGEMENT,
        "max_continuous_minutes": settings.OBS_MAX_CONTINUOUS_MINUTES,
        "approval": "illustrative",  # VERIFY: facility observation policy
    }


def _latest_vitals(patient):
    """The latest observation set this episode (usually the one taken at
    triage), shown read-only so it is not asked again (meeting 2026-12-18)."""
    from . import care_plan

    ews, vital = care_plan._latest_ews(patient)
    if vital is None:
        return None
    values = {
        key: (str(getattr(vital, key)) if getattr(vital, key) is not None else None)
        for key in (
            "heart_rate",
            "systolic_bp",
            "diastolic_bp",
            "respiratory_rate",
            "temperature_c",
            "spo2",
            "blood_glucose_mmol",
            "consciousness",
        )
    }
    return {
        "at": vital.recorded_at,
        "by": _name(vital.recorded_by),
        "values": values,
        "ews": ews["label"] if ews else "",
    }


def observation_state(patient):
    now = timezone.now()
    level = episode_scope.in_current_episode(
        ObservationLevelChange.objects.filter(patient=patient), patient
    ).first()
    last_entry = episode_scope.in_current_episode(
        ObservationEntry.objects.filter(patient=patient), patient
    ).first()
    observer = episode_scope.in_current_episode(
        ObserverHandover.objects.filter(patient=patient), patient
    ).first()
    due = None
    if level:
        interval = OBS_LEVELS[level.level][1]
        base = (
            last_entry.observed_at
            if last_entry and last_entry.observed_at >= level.changed_at
            else level.changed_at
        )
        due = base + timedelta(minutes=interval)
    rotation_due = None
    if level and level.level in CONTINUOUS and observer:
        rotation_due = observer.since + timedelta(minutes=settings.OBS_MAX_CONTINUOUS_MINUTES)
    return {
        "level": (
            {
                "code": level.level,
                "display": OBS_LEVELS[level.level][0],
                "reason": level.reason,
                "since": level.changed_at,
                "by": _name(level.changed_by),
            }
            if level
            else None
        ),
        "next_entry_due": due,
        "overdue": bool(due and now > due),
        "observer": (
            {
                "name": observer.observer_name,
                "gender": observer.observer_gender,
                "since": observer.since,
            }
            if observer
            else None
        ),
        "rotation_due": rotation_due,
        "rotation_overdue": bool(rotation_due and now > rotation_due),
        "latest_vitals": _latest_vitals(patient),
        "entries": [
            {
                "id": str(e.id),
                "at": e.observed_at,
                "location": e.location,
                "engagement": e.engagement,
                "note": e.note,
                "by": _name(e.observed_by),
            }
            for e in episode_scope.in_current_episode(
                ObservationEntry.objects.filter(patient=patient), patient
            )[:20]
        ],
    }


def _name(user):
    return (user.get_full_name() or str(user)) if user else ""


def set_observation_level(patient, user, code, reason):
    if code not in OBS_LEVELS:
        raise ValidationError({"level": "Unknown observation level."})
    current = episode_scope.in_current_episode(
        ObservationLevelChange.objects.filter(patient=patient), patient
    ).first()
    if current and current.level == code:
        raise ValidationError({"level": "Level unchanged."})
    if not (reason or "").strip():
        raise ValidationError({"reason": "A reason is required."})
    return ObservationLevelChange.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        level=code,
        reason=reason.strip(),
        changed_by=user,
    )


def hand_over_observer(patient, user, name, gender=""):
    if not (name or "").strip():
        raise ValidationError({"observer_name": "Name the incoming observer."})
    return ObserverHandover.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        observer_name=name.strip(),
        observer_gender=gender or "",
        recorded_by=user,
    )


def add_observation_entry(patient, user, location, engagement, note):
    if location not in LOCATIONS:
        raise ValidationError({"location": "Choose a location."})
    note = (note or "").strip()
    if not note and not (engagement or "").startswith("Asleep"):
        raise ValidationError({"note": "Describe what you observed."})
    return ObservationEntry.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        location=location,
        engagement=engagement or "",
        note=note or engagement,
        observed_by=user,
    )


# ── observation sets (vital signs) ──
# (hard min, hard max, soft min, soft max) — values outside "hard" are impossible
# and refused; outside "soft" the entry is accepted with a warning to re-check.
VITAL_RANGES = {
    "heart_rate": ("Heart rate", "bpm", 20, 300, 40, 150),
    "systolic_bp": ("Systolic BP", "mmHg", 40, 300, 80, 200),
    "diastolic_bp": ("Diastolic BP", "mmHg", 20, 200, 40, 120),
    "respiratory_rate": ("Respiratory rate", "/min", 4, 70, 8, 30),
    "temperature_c": ("Temperature", "°C", 30, 44, 35, 39.5),
    "spo2": ("SpO₂", "%", 50, 100, 88, 100),
    "blood_glucose_mmol": ("Glucose", "mmol/L", 0.5, 50, 3, 20),
}
NOT_MEASURED_REASONS = [
    "Declined",
    "Too agitated / unsafe to measure",
    "Equipment unavailable",
    "Not clinically indicated now",
]


@transaction.atomic
def record_observation_set(patient, user, data):
    from apps.triage.models import VitalSigns

    from . import services

    values, warnings = {}, []
    skipped = data.get("not_measured") or {}
    for field, (label, unit, hmin, hmax, smin, smax) in VITAL_RANGES.items():
        raw = data.get(field)
        if raw in (None, ""):
            continue
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValidationError({field: f"{label}: enter a number only."}) from None
        if not hmin <= number <= hmax:
            raise ValidationError(
                {field: f"{label}: not a possible value — check ({hmin}–{hmax} {unit})."}
            )
        if not smin <= number <= smax:
            warnings.append(
                f"{label} {number:g} {unit} is unusual — confirm it was measured correctly."
            )
        values[field] = number
    for field, reason in skipped.items():
        if field in VITAL_RANGES and reason not in NOT_MEASURED_REASONS:
            raise ValidationError({"not_measured": f"Unknown reason for {field}."})
    consciousness = data.get("consciousness") or ""
    if consciousness not in ("", "A", "C", "V", "P", "U"):
        raise ValidationError({"consciousness": "Use A, C, V, P or U."})
    if not values and not consciousness:
        raise ValidationError({"detail": "Record at least one measurement."})
    for field in ("heart_rate", "systolic_bp", "diastolic_bp", "respiratory_rate", "spo2"):
        if field in values:
            values[field] = int(values[field])
    episode = services.get_or_open_episode(patient, user)
    encounter = services.clinical_encounter_for(patient, episode, user)
    vital = VitalSigns.objects.create(
        organization_id=patient.organization_id,
        encounter=encounter,
        recorded_by=user,
        consciousness=consciousness,
        supplemental_o2=data.get("supplemental_o2"),
        **values,
    )
    return vital, warnings, {k: v for k, v in skipped.items() if k in VITAL_RANGES}


# ── prescribing checks ──


def allergy_matches(patient, drug_name, drug=None, allergies=None):
    """(hard stops, warnings, ingredient codes) for one medicine against the
    client's recorded allergies. ``allergies`` may be passed in, already loaded,
    when many orders are checked at once (the MAR)."""
    from apps.pharmacy.models import ingredient_codes

    name = (drug_name or "").strip().lower()
    hard, warn = [], []
    ingredients = ingredient_codes(drug, patient.organization_id)
    if allergies is None:
        allergies = patient.allergy_records.exclude(verification_status="REFUTED").exclude(
            clinical_status="RESOLVED"
        )
    # INT-06: a true allergy hard-stops; an intolerance or ADR warns but does not block.
    for allergy in allergies:
        substance = allergy.substance.strip().lower()
        by_code = bool(allergy.substance_code_id) and allergy.substance_code_id in ingredients
        if by_code or (substance and (substance in name or name in substance)):
            tag = (
                "client-reported, unconfirmed"
                if allergy.verification_status == "UNCONFIRMED"
                else "confirmed"
            )
            how = "by ingredient code" if by_code else "by name"
            if allergy_review.is_suspected(allergy):
                # Suspected, not confirmed: warn, never block (owner, 2026-12-08).
                warn.append(
                    f"Suspected allergy to {allergy.substance} (not confirmed, review pending) matches {drug_name} ({how})."
                )
            elif allergy.allergy_type == "ALLERGY":
                hard.append(
                    f"Recorded allergy to {allergy.substance} ({tag}) matches {drug_name} ({how})."
                )
            else:
                warn.append(
                    f"Recorded {allergy.get_allergy_type_display().lower()} to {allergy.substance} ({tag}) matches {drug_name} ({how})."
                )
    return hard, warn, ingredients


def duplicate_orders(patient, name, drug=None, ingredients=None, replacing=None):
    """Warnings for orders in force (active or on hold) for the same medicine:
    the same name or code, or — when ingredients are recorded — a shared
    ingredient (an ingredient order and a product containing it). Orders of
    this admission and the client's outpatient orders both count; a stopped,
    completed or replaced order does not, nor the order a new one replaces
    (`replacing`) (audit 2026-12-19: only this admission's orders were
    checked, by exact name, whatever their status)."""
    from apps.clinical_encounter.models import PrescriptionItem
    from apps.pharmacy.models import ingredient_codes

    in_force = PrescriptionItem.objects.filter(
        prescription__encounter__patient=patient, status__in=("active", "on-hold")
    ).select_related("drug")
    if replacing is not None:
        in_force = in_force.exclude(pk=replacing.pk)
    admission = _current_admission(patient)
    admission_ids = (
        set(admission_orders(admission).values_list("pk", flat=True)) if admission else set()
    )
    ingredients = set(ingredients or ())
    out = []
    for item in in_force:
        same = item.drug.generic_name.strip().lower() == name or (
            drug is not None and item.drug_id == drug.pk
        )
        shared = (
            ingredients & ingredient_codes(item.drug, patient.organization_id)
            if ingredients and not same
            else set()
        )
        if not (same or shared):
            continue
        where = "during this admission" if item.pk in admission_ids else "as an outpatient order"
        held = " (on hold)" if item.status == "on-hold" else ""
        how = " — the same ingredient" if shared else ""
        out.append(
            f"Duplicate{how} — {item.drug.generic_name} is already ordered {where}{held} "
            f"({_order_text(item)})."
        )
    return out


def prescribing_checks(patient, drug_name, drug=None, replacing=None):
    """Allergy and duplicate checks, honest about what was not checked.

    An allergy matches by name (as before) or, when the allergy is coded and the
    medicine's ingredients are known, by Kenya Core ingredient code: the medicine
    is that ingredient, or the pharmacist linked it to the ingredient
    (pharmacy.ProductIngredient)."""
    name = (drug_name or "").strip().lower()
    if not name:
        raise ValidationError({"drug": "Name the medicine."})
    hard, warn, ingredients = allergy_matches(patient, drug_name, drug)
    if patient.allergy_status == "UNKNOWN":
        warn.append("Allergy status is unknown — assess before prescribing.")
    elif (
        patient.allergy_records.filter(verification_status="UNCONFIRMED")
        .exclude(suspected=True)
        .exists()
    ):
        warn.append("The allergy record is client-reported and not yet clinically confirmed.")
    for med in MedicationHistoryEntry.objects.filter(
        patient=patient, superseded_at__isnull=True, status="TAKING"
    ):
        if med.name.strip().lower() == name:
            warn.append(
                f"Duplicate — {med.name} is already on the medication list ({med.dose} {med.frequency})."
            )
    warn.extend(duplicate_orders(patient, name, drug, ingredients, replacing))
    not_checked = [
        "Drug interactions, therapeutic-class duplication, maximum daily doses, QTc and "
        "pregnancy rules were NOT checked — no licensed formulary is configured. "
        "Allergy and same-medicine / same-ingredient duplicate checks only "
        "(VERIFY: national drug index / formulary)."
    ]
    if drug is not None and not ingredients:
        not_checked.append(
            f"The ingredients of {drug_name} are not recorded, so allergies were matched by "
            "name only. A pharmacist can record them (Pharmacy → Medicine ingredients)."
        )
    uncoded = (
        patient.allergy_records.exclude(verification_status="REFUTED")
        .exclude(clinical_status="RESOLVED")
        .filter(substance_code__isnull=True)
        .count()
    )
    if uncoded:
        not_checked.append(
            f"{uncoded} recorded allerg{'y is' if uncoded == 1 else 'ies are'} not coded to an "
            "ingredient, so matched by name only."
        )
    return {"blocking": hard, "warnings": warn, "not_checked": not_checked}


# ── structured medication orders (R4 MedicationRequest) ──
ROUTE_VALUESET_ID = "medication-route"
ORDER_TYPE_VALUESET_ID = "medication-order-type"
ORDER_TYPE_VALUESET_TITLE = "Medication order type"
# A prescription is placed and signed by a prescriber; a PRN order (nurse, under
# protocol) and a telephone order must be confirmed by a senior clinician before
# a dose can be given.
ORDER_TYPES = [
    ("PRESCRIPTION", "Prescription (psychiatrist)"),
    ("PRN", "PRN (nurse, under protocol)"),
    ("TELEPHONE", "Telephone order (nurse, pending confirmation)"),
]
ROUTE_VALUESET_TITLE = "Medication route"
DOSE_UNIT_VALUESET_ID = "medication-dose-unit"
MAX_DOSE_VALUE = Decimal("100000")
# Local codes, seeded by migration 0037 and served from then on. VERIFY: mapping
# to the SNOMED CT route codes the R4 Dosage.route binding expects.
ROUTES = [
    ("ORAL", "Oral"),
    ("IM", "Intramuscular (IM)"),
    ("IV", "Intravenous (IV)"),
    ("SC", "Subcutaneous (SC)"),
    ("SL", "Sublingual"),
]
# Depot / long-acting intervals in days (R4 timing.repeat: frequency 1 per
# `period` days). The first dose is due on the order's `first_due_on`; each later
# one is due an interval after the last dose given (2026-12-09).
INTERVAL_FREQUENCIES = {
    "Weekly": 7,
    "Every 2 weeks": 14,
    "Every 3 weeks": 21,
    "Every 4 weeks": 28,
    "Every 12 weeks": 84,
}
# Frequencies the MAR can turn into dose times (FREQUENCY_SLOTS below), a single
# stat dose, which has no scheduled time and is recorded as unscheduled, and the
# depot intervals.
FREQUENCIES = [
    "Once daily",
    "Mane",
    "Nocte",
    "BD",
    "TDS",
    "QDS",
    "Stat (once)",
    *INTERVAL_FREQUENCIES,
]
MAX_COURSE_DAYS = 365
# Allergy status that locks prescribing until it is assessed.
PRESCRIBING_LOCKED = ("UNKNOWN", "")


def can_prescribe(user):
    return has_permission(user, "clinical.medication.prescribe")


def is_clinical_staff(user):
    return has_permission(user, "clinical.care.record")


def _current_admission(patient):
    from . import services

    return services.current_admission(patient)


def _order_text(item):
    if item.is_prn:
        return f"{item.dose} {item.route} PRN, max {item.prn_max_per_24h}/24 h"
    return f"{item.dose} {item.route} {item.frequency}".strip()


def _confirmation_state(item):
    """Where a telephone / PRN order stands: "" (a prescription), confirmed,
    declined (with the reason) or awaiting a senior clinician."""
    if item.order_type == "PRESCRIPTION":
        return {"state": ""}
    if item.cosigned_at:
        return {"state": "CONFIRMED"}
    pending = confirmation_request(item)
    if pending is None:
        declined = confirmation_request(item, status="DECLINED")
        if declined is not None:
            return {"state": "DECLINED", "reason": declined.decline_reason}
    # The open request, so the confirming clinician can sign or decline it.
    return {"state": "AWAITING", "request_id": str(pending.pk) if pending else ""}


def _structured_dose(data):
    """(amount, unit concept) of a structured dose, or (None, None) when none is
    given. A unit must come from the served UCUM set; an amount needs a unit."""
    unit_code = str(data.get("dose_unit") or "").strip()
    raw = data.get("dose_value")
    if not unit_code and raw in (None, ""):
        return None, None
    from .models import LocalConcept

    unit = LocalConcept.objects.filter(
        valueset_id=DOSE_UNIT_VALUESET_ID, code=unit_code, active=True
    ).first()
    if unit is None:
        raise ValidationError({"dose_unit": "Choose the dose unit."})
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        value = Decimal(0)
    if not value.is_finite() or value <= 0 or value > MAX_DOSE_VALUE:
        raise ValidationError({"dose_value": "Enter the dose amount, more than 0."})
    if value != value.quantize(Decimal("0.001")):
        raise ValidationError({"dose_value": "Give the amount to at most 3 decimal places."})
    return value, unit


def _order_row(item):
    rx = item.prescription
    return {
        "id": str(item.pk),
        "drug_code": item.drug_id,
        "drug": item.drug.generic_name,
        "drug_kind": item.drug.kind,
        "dose": item.dose,
        "dose_value": item.dose_value,
        "dose_unit": item.dose_unit,
        "route": item.route,
        "frequency": item.frequency,
        "is_prn": item.is_prn,
        "prn_max_per_24h": item.prn_max_per_24h,
        "indication": item.indication,
        "controlled_drug": item.controlled_drug,
        "order_type": item.order_type,
        "cosigned_by": _name(item.cosigned_by) if item.cosigned_by_id else "",
        "cosigned_at": item.cosigned_at,
        "authorised_by": _name(item.authorised_by) if item.authorised_by_id else "",
        "confirmation": _confirmation_state(item),
        "findings": item.check_findings,
        "allergy_override_reason": item.allergy_override_reason,
        "prescribed_by": _name(rx.prescribed_by),
        "prescribed_at": rx.prescribed_at,
        # R4 MedicationRequest.status and statusReason (medication_orders).
        "status": item.status,
        "status_reason": item.status_reason_text,
        "status_changed_by": _name(item.status_changed_by) if item.status_changed_by_id else "",
        "status_changed_at": item.status_changed_at,
        "dispense_quantity": item.dispense_quantity,
        "replaces": str(item.replaces_id or ""),
        "duration_days": item.duration_days,
        "ends_at": item.ends_at,
        "interval_days": interval_days(item),
        "first_due_on": item.first_due_on,
        "next_due_on": next_due_on(item) if item.status == "active" else None,
    }


def prescribing_state(patient, user):
    from apps.billing.gate import billing_events, order_clearance, payer_clearance
    from apps.clinical_encounter.models import PrescriptionItem

    from . import medication_orders, plan_extras
    from .models import LocalConcept

    orders = list(
        episode_scope.in_current_episode(
            PrescriptionItem.objects.filter(prescription__encounter__patient=patient),
            patient,
            "prescription__encounter__episode",
        )
        .select_related(
            "drug",
            "prescription__prescribed_by",
            "prescription__encounter__patient",
            "payment_override__overridden_by",
            "charge_item",
            "status_changed_by",
        )
        .order_by("-prescription__prescribed_at")[:20]
    )
    payer = payer_clearance(patient)
    events = billing_events(patient) if payer is None else {}
    return {
        # How this client's medicines are paid for, shown before an order is placed.
        "payment": payer
        or {
            "cleared": False,
            "basis": "SELF_PAY",
            "label": "Self-pay",
            "detail": "The client pays at Billing before the pharmacy dispenses.",
        },
        "allergy_status": patient.allergy_status,
        "allergy_text": allergy_text(patient),
        "locked": patient.allergy_status in PRESCRIBING_LOCKED,
        "can_prescribe": can_prescribe(user),
        "is_senior": plan_extras.can_cosign(user),
        "frequencies": FREQUENCIES,
        "interval_frequencies": list(INTERVAL_FREQUENCIES),
        "max_course_days": MAX_COURSE_DAYS,
        "dose_units": [
            {"code": c.code, "display": c.display}
            for c in LocalConcept.objects.filter(
                valueset_id=DOSE_UNIT_VALUESET_ID, active=True
            ).order_by("order")
        ],
        # Medicines the pharmacy marked controlled: their orders are always controlled.
        "controlled_drugs": sorted(controlled_ids(patient.organization_id)),
        # Who can be named as giving a telephone order (not yourself).
        "prescribers": [
            {"id": str(u.pk), "name": u.get_full_name() or u.email}
            for u in prescribers(patient.organization_id).exclude(pk=user.pk)
        ],
        "orders": [
            {
                **_order_row(i),
                # A senior clinician may confirm an order someone else placed.
                "can_confirm": i.status == "active" and may_confirm(i, user),
                "can_change_status": medication_orders.may_change(i, user, "stop"),
                "can_mark_error": medication_orders.may_change(i, user, "entered_in_error"),
                "dispensed": medication_orders.dispensed_quantity(i),
                "history": medication_orders.history(i),
                "payment": order_clearance(prescription_item=i, events=events),
            }
            for i in orders
        ],
        "prn_given": prn_given_recent(patient),
    }


PRN_GIVEN_DAYS = 14


def prn_given_recent(patient, now=None):
    """PRN doses given to the client in the last ``PRN_GIVEN_DAYS`` days, newest
    first, so the prescriber sees what was given under their orders: when, what,
    why and its effect. Read from the MAR (one store); R4 MedicationAdministration."""
    from apps.ipd_ward.models import MedicationAdministration

    since = (now or timezone.now()) - timedelta(days=PRN_GIVEN_DAYS)
    doses = (
        MedicationAdministration.objects.filter(
            admission__patient=patient,
            is_prn=True,
            status="ADMINISTERED",
            administered_at__gte=since,
        )
        .select_related("prescription_item__drug", "administered_by")
        .order_by("-administered_at")[:50]
    )
    return [
        {
            "id": str(e.pk),
            "order": str(e.prescription_item_id or ""),
            "drug": e.prescription_item.drug.generic_name if e.prescription_item_id else "",
            "dose": e.prescription_item.dose if e.prescription_item_id else "",
            "route": e.prescription_item.route if e.prescription_item_id else "",
            "given_at": e.administered_at,
            "given_by": _name(e.administered_by),
            "reason": e.prn_indication,
            "effect": e.effect,
            "effect_recorded_at": e.effect_recorded_at,
            "over_max_reason": e.prn_max_override_reason,
        }
        for e in doses
    ]


@transaction.atomic
def place_order(patient, user, data):
    """Every check runs before the order exists: a true allergy is a hard stop
    that needs a written override reason (and a senior co-signature when the
    prescriber is not one); warnings must be acknowledged. Payment never blocks an
    order: it is checked when the pharmacy dispenses (apps.billing.gate)."""
    from apps.clinical_encounter.models import Prescription, PrescriptionItem
    from apps.dha_interop.models import NationalDrugIndex

    from . import plan_extras, services
    from .models import LocalConcept

    request_id = str(data.get("client_request_id") or "").strip()[:64]
    if request_id:
        already = _order_for_request(patient, request_id)
        if already is not None:
            return already
    order_type = str(data.get("order_type") or "PRESCRIPTION").upper()
    if not LocalConcept.objects.filter(
        valueset_id=ORDER_TYPE_VALUESET_ID, code=order_type, active=True
    ).exists():
        raise ValidationError({"order_type": "Choose prescription, PRN or telephone order."})
    if order_type == "PRESCRIPTION" and not can_prescribe(user):
        raise PermissionDenied(
            "Only a prescriber can place a prescription — request a psychiatrist review instead."
        )
    if order_type in ("PRN", "TELEPHONE") and not is_clinical_staff(user):
        raise PermissionDenied("Only clinical staff can place a PRN or telephone order.")
    authorised_by = None
    if order_type == "TELEPHONE":
        authorised_by = (
            prescribers(patient.organization_id)
            .exclude(pk=user.pk)
            .filter(pk=data.get("authorised_by") or None)
            .first()
        )
        if authorised_by is None:
            raise ValidationError(
                {"authorised_by": "Name the prescriber who gave this order by telephone."}
            )
    from apps.accounts.practitioner_profile import require_current_licence

    require_current_licence(user)
    if patient.allergy_status in PRESCRIBING_LOCKED:
        raise ValidationError(
            {"detail": "Prescribing locked — allergy status unknown. Record it in Intake first."}
        )
    drug = NationalDrugIndex.objects.filter(pk=data.get("drug") or "").first()
    if drug is None:
        raise ValidationError({"drug": "Choose the medicine from the national drug index."})
    dose_value, dose_unit = _structured_dose(data)
    dose = (
        f"{dose_value.normalize():f} {dose_unit.display}"
        if dose_unit
        else str(data.get("dose") or "").strip()
    )
    if not dose:
        raise ValidationError({"dose": "Enter the dose."})
    route = LocalConcept.objects.filter(
        valueset_id=ROUTE_VALUESET_ID, code=data.get("route"), active=True
    ).first()
    if route is None:
        raise ValidationError({"route": "Choose the route."})
    # A PRN order is always as-needed, so it always gets the PRN checks.
    is_prn = bool(data.get("is_prn")) or order_type == "PRN"
    indication = str(data.get("indication") or "").strip()
    frequency, maximum = "", None
    if is_prn:
        try:
            maximum = int(data.get("prn_max_per_24h"))
        except (TypeError, ValueError):
            maximum = 0
        if maximum < 1:
            raise ValidationError(
                {"prn_max_per_24h": "A PRN order needs the maximum number of doses in 24 hours."}
            )
        if not indication:
            raise ValidationError({"indication": "A PRN order needs its indication."})
    else:
        frequency = str(data.get("frequency") or "")
        if frequency not in FREQUENCIES:
            raise ValidationError({"frequency": "Choose the frequency, or mark the order PRN."})
    duration_days = _course_days(data.get("duration_days"))
    if duration_days and frequency == "Stat (once)":
        raise ValidationError(
            {"duration_days": "A stat dose is given once; leave the course length blank."}
        )
    first_due_on = None
    if frequency in INTERVAL_FREQUENCIES:
        first_due_on = _first_due(data.get("first_due_on"))
    dispense_quantity = data.get("dispense_quantity")
    if dispense_quantity in (None, ""):
        dispense_quantity = None
    else:
        try:
            dispense_quantity = int(dispense_quantity)
        except (TypeError, ValueError):
            dispense_quantity = 0
        if dispense_quantity < 1:
            raise ValidationError(
                {
                    "dispense_quantity": "Quantity to dispense is a whole number of 1 or more, or blank."
                }
            )
    replaces = None
    if data.get("replaces"):
        replaces = PrescriptionItem.objects.filter(
            pk=data.get("replaces"), prescription__encounter__patient=patient
        ).first()
        if replaces is None:
            raise ValidationError({"replaces": "The order being replaced was not found."})
        if not can_prescribe(user):
            raise PermissionDenied("Only a prescriber can replace a medication order.")
    checks = prescribing_checks(patient, drug.generic_name, drug, replaces)
    if checks["warnings"] and not data.get("acknowledged_warnings"):
        raise ValidationError(
            {
                "acknowledged_warnings": "Review the warnings and confirm the order is clinically appropriate."
            }
        )
    override = str(data.get("override_reason") or "").strip()
    if checks["blocking"] and len(override) < 5:
        raise ValidationError(
            {
                "override_reason": "A recorded allergy is a hard stop. Cancel the order, or give the clinical reason for overriding it."
            }
        )
    admission = services.current_admission(patient)
    if admission and admission.encounter_id:
        encounter = admission.encounter
    else:
        encounter = services.clinical_encounter_for(
            patient, services.get_or_open_episode(patient, user), user
        )
    try:
        with transaction.atomic():
            rx = Prescription.objects.create(
                organization_id=patient.organization_id,
                encounter=encounter,
                prescribed_by=user,
                client_request_id=request_id,
            )
    except IntegrityError:
        # The same click arrived twice at once: the other request placed it.
        already = _order_for_request(patient, request_id)
        if already is None:
            raise
        return already
    item = PrescriptionItem.objects.create(
        organization_id=patient.organization_id,
        prescription=rx,
        drug=drug,
        dose=dose,
        dose_value=dose_value,
        dose_unit=dose_unit.code if dose_unit else "",
        route=route.display,
        frequency=frequency,
        is_prn=is_prn,
        prn_max_per_24h=maximum,
        indication=indication,
        # A medicine the pharmacy marked controlled is always a controlled-drug order.
        controlled_drug=bool(data.get("controlled_drug"))
        or drug.pk in controlled_ids(patient.organization_id),
        order_type=order_type,
        authorised_by=authorised_by,
        cosigned_by=user if order_type == "PRESCRIPTION" else None,
        cosigned_at=timezone.now() if order_type == "PRESCRIPTION" else None,
        allergy_check_passed=not checks["blocking"],
        check_findings=[{"level": "HARD", "text": t} for t in checks["blocking"]]
        + [{"level": "WARN", "text": t} for t in checks["warnings"]],
        allergy_override_reason=override if checks["blocking"] else "",
        dispense_quantity=dispense_quantity,
        duration_days=duration_days,
        ends_at=rx.prescribed_at + timedelta(days=duration_days) if duration_days else None,
        first_due_on=first_due_on,
    )
    if replaces is not None:
        from . import medication_orders

        medication_orders.stop_replaced(replaces, user, item)
        item.replaces = replaces
        item.save(update_fields=["replaces", "updated_at"])
    if checks["blocking"] and not plan_extras.can_cosign(user):
        plan_extras.request_cosign(
            patient,
            user,
            "PRESCRIBING_OVERRIDE",
            f"Allergy hard-stop override: {drug.generic_name} — {override}"[:300],
            subject_type="PrescriptionItem",
            subject_id=item.pk,
        )
    if order_type in ("PRN", "TELEPHONE"):
        kind = "TELEPHONE_ORDER" if order_type == "TELEPHONE" else "PRN_ORDER"
        label = (
            "Telephone order to countersign"
            if order_type == "TELEPHONE"
            else "PRN order to confirm"
        )
        plan_extras.request_cosign(
            patient,
            user,
            kind,
            f"{label}: {drug.generic_name} {dose} {route.display}",
            subject_type="PrescriptionItem",
            subject_id=item.pk,
        )
    return item


def _course_days(value):
    """The course length in whole days, 1–MAX_COURSE_DAYS, or None (no end)."""
    if value in (None, ""):
        return None
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = 0
    if not 1 <= days <= MAX_COURSE_DAYS:
        raise ValidationError(
            {
                "duration_days": f"Course length is 1 to {MAX_COURSE_DAYS} days, or blank to run until stopped."
            }
        )
    return days


def _first_due(value):
    """A depot's first due date: required, from 90 days ago (a client already on
    the depot) to a year ahead."""
    from django.utils.dateparse import parse_date

    due = parse_date(str(value or ""))
    if due is None:
        raise ValidationError(
            {"first_due_on": "A depot order needs the date its first dose is due."}
        )
    today = facility_time.local_date()
    if not today - timedelta(days=90) <= due <= today + timedelta(days=365):
        raise ValidationError(
            {"first_due_on": "The first dose is due between 90 days ago and a year from today."}
        )
    return due


def _order_for_request(patient, request_id):
    from apps.clinical_encounter.models import PrescriptionItem

    return (
        PrescriptionItem.objects.filter(
            prescription__client_request_id=request_id,
            prescription__encounter__patient=patient,
        )
        .order_by("created_at")
        .first()
    )


CONFIRMATION_KINDS = ("TELEPHONE_ORDER", "PRN_ORDER")


def prescribers(organization_id):
    from apps.accounts.access import users_with_permission

    return users_with_permission(["clinical.medication.prescribe"], organization_id).order_by(
        "first_name", "last_name"
    )


def may_confirm(item, user):
    """Who may confirm (or decline) a telephone / PRN order: never the person who
    placed it; a telephone order only the prescriber who gave it; a PRN order a
    senior clinician (`clinical.cosign`)."""
    from . import plan_extras

    if item.prescription.prescribed_by_id == user.pk:
        return False
    if item.order_type == "TELEPHONE" and item.authorised_by_id:
        return item.authorised_by_id == user.pk and can_prescribe(user)
    # A PRN order, or a telephone order placed before prescribers were named.
    return plan_extras.can_cosign(user)


def confirmation_request(item, status="REQUESTED"):
    """The co-sign request a telephone / PRN order was raised with."""
    from .models import CosignRequest

    return (
        CosignRequest.objects.filter(
            subject_type="PrescriptionItem",
            subject_id=str(item.pk),
            kind__in=CONFIRMATION_KINDS,
            **({"status": status} if status else {}),
        )
        .order_by("-created_at")
        .first()
    )


def cosign_order(item, user):
    """Confirm a telephone / PRN order so it becomes administerable. It is the
    same decision as signing its request in "Needs my decision": a senior
    clinician (`clinical.cosign`), never the person who placed the order, with a
    current licence; audited. A declined order is never confirmed."""
    from . import plan_extras

    if item.order_type == "PRESCRIPTION" or item.cosigned_at:
        return item
    from .medication_orders import require_active

    # A declined order is also stopped (apply_confirmation): say why first.
    declined = confirmation_request(item, status="DECLINED")
    if declined is not None:
        raise ValidationError({"detail": f"This order was declined: {declined.decline_reason}"})
    require_active(item, "confirmed")
    req = confirmation_request(item)
    if req is None:
        raise ValidationError({"detail": "This order has no confirmation request."})
    plan_extras.decide_cosign(req, user, "SIGN")
    item.refresh_from_db()
    return item


DECLINED_TEXT = "Declined by the prescriber"


def apply_confirmation(req, user, action, note=""):
    """Called by plan_extras.decide_cosign for a telephone / PRN order's request.
    A declined order is stopped (reason text "Declined by the prescriber", with
    the decline note), so it leaves the MAR, the depot list, pharmacy and the
    FHIR export as an active order (audit 2026-12-19)."""
    from apps.clinical_encounter.models import PrescriptionItem
    from apps.sysadmin_audit.audit import write_entry
    from apps.sysadmin_audit.models import AuditLogEntry

    item = PrescriptionItem.objects.select_for_update().filter(pk=req.subject_id).first()
    if item is None:
        raise ValidationError({"detail": "The order this request is for no longer exists."})
    if item.prescription.prescribed_by_id == user.pk:
        raise PermissionDenied("You cannot confirm an order you placed.")
    if not may_confirm(item, user):
        raise PermissionDenied(
            "Only the prescriber who gave this telephone order can confirm it."
            if item.order_type == "TELEPHONE"
            else "Only a senior clinician can confirm this order."
        )
    if action == "SIGN" and item.status != "active":
        from .medication_orders import require_active

        require_active(item, "confirmed")
    if action == "SIGN" and item.cosigned_at is None:
        item.cosigned_by, item.cosigned_at = user, timezone.now()
        item.save(update_fields=["cosigned_by", "cosigned_at", "updated_at"])
    if action == "DECLINE" and item.status in ("active", "on-hold"):
        from . import medication_orders

        # _record withdraws open confirmation requests; decide_cosign then
        # saves this one as DECLINED.
        medication_orders._record(
            item, user, "stopped", reason_text=DECLINED_TEXT, note=(note or "").strip()
        )
    write_entry(
        item,
        AuditLogEntry.ACTION_UPDATE,
        {
            "order_confirmation": "confirmed" if action == "SIGN" else "declined",
            "order_type": item.order_type,
            "cosign_request": str(req.pk),
        },
    )


# ── MAR ──
# VERIFY: the facility's drug-round times. Times are facility wall-clock times
# (settings.FACILITY_TIME_ZONE, via facility_time), not UTC.
# VERIFY: the facility's depot clinic time, as for the drug rounds.
DEPOT_DOSE_TIME = time(8, 0)
FREQUENCY_SLOTS = {
    "once daily": ["08:00"],
    "mane": ["08:00"],
    "nocte": ["22:00"],
    "bd": ["08:00", "20:00"],
    "tds": ["08:00", "14:00", "20:00"],
    "qds": ["06:00", "12:00", "18:00", "22:00"],
}


def _local(value, fmt="%Y-%m-%d %H:%M"):
    return facility_time.local_format(value, fmt)


def slot_state(entry, now=None):
    """given / declined / withheld / future / due / late / missed (mockup marSlotsToday)."""
    now = now or timezone.now()
    if entry.status == "ADMINISTERED":
        return "given"
    if entry.status == "REFUSED":
        return "declined"
    if entry.status == "WITHHELD":
        return "withheld"
    if entry.status == "MISSED":
        return "missed"
    return _time_state(entry.scheduled_time, now)


def _time_state(scheduled, now):
    diff = (now - scheduled).total_seconds() / 60
    if diff < -60:
        return "future"
    if diff <= 60:
        return "due"
    if diff <= 180:
        return "late"
    return "missed"


def admission_orders(admission):
    """Orders the MAR works from: everything prescribed for the client since
    admission, plus any order already charted on this admission's MAR."""
    from django.db.models import Q

    from apps.clinical_encounter.models import PrescriptionItem
    from apps.ipd_ward.models import MedicationAdministration

    charted = MedicationAdministration.objects.filter(
        admission=admission, prescription_item__isnull=False
    ).values("prescription_item")
    return (
        PrescriptionItem.objects.filter(
            Q(
                prescription__encounter__patient_id=admission.patient_id,
                prescription__prescribed_at__gte=admission.admitted_at,
            )
            | Q(pk__in=charted)
        )
        .select_related("drug", "prescription")
        .distinct()
        .order_by("prescription__prescribed_at")
    )


def order_chain_ids(item):
    """The order and every order it replaced. A dose change replaces the order
    (medication_orders), so doses given under the replaced orders count as
    doses of the same medicine."""
    ids, current, seen = [item.pk], item, 0
    while getattr(current, "replaces_id", None) and seen < 20:
        ids.append(current.replaces_id)
        current = type(item).objects.only("pk", "replaces_id").get(pk=current.replaces_id)
        seen += 1
    return ids


def prn_given_24h(item, now=None):
    from apps.ipd_ward.models import MedicationAdministration

    since = (now or timezone.now()) - timedelta(hours=24)
    return MedicationAdministration.objects.filter(
        prescription_item_id__in=order_chain_ids(item),
        status="ADMINISTERED",
        administered_at__gte=since,
    ).count()


STAT_FREQUENCY = "Stat (once)"


def shortest_dose_gap(item):
    """The shortest planned time between two doses of a regular order: the
    smallest gap between its round times, wrapping midnight (24 h for one a
    day). None for PRN, stat and depot orders, which have their own rules."""
    slots = FREQUENCY_SLOTS.get((item.frequency or "").strip().lower())
    if item.is_prn or not slots:
        return None
    minutes = sorted(int(h) * 60 + int(m) for h, m in (s.split(":") for s in slots))
    gaps = [b - a for a, b in pairwise(minutes)] + [minutes[0] + 1440 - minutes[-1]]
    return timedelta(minutes=min(gaps))


def _on_round(entry):
    """Whether a MAR row was charted at one of its order's round times (an
    unscheduled dose is created at the moment it is recorded)."""
    order = entry.prescription_item
    when = facility_time.local_datetime(entry.scheduled_time)
    if when.second or when.microsecond:
        return False
    slots = FREQUENCY_SLOTS.get(((order.frequency if order else "") or "").strip().lower(), [])
    return when.strftime("%H:%M") in slots


def check_dose_timing(entry, order, early_reason=""):
    """Refuse or question a dose of a non-PRN order given too soon after the
    last one (audit 2026-12-19): the unscheduled route had no check, so a stat
    or depot could be charted twice, or a regular dose given an hour after the
    round. Returns the recorded reason for an early regular dose, else "".

    - stat: once only, across the order and the orders it replaced;
    - depot: not again within 24 h (as the depot clinic, depots.py);
    - regular: an unscheduled dose, or a round dose after an unscheduled one,
      within the order's shortest gap between rounds needs a reason; so does
      a MISSED dose charted late, or a round dose no later than one given.
    PRN orders keep their written maximum per 24 h (record_administration)."""
    from apps.ipd_ward.models import MedicationAdministration

    if order.is_prn:
        return ""
    now = timezone.now()
    given = (
        MedicationAdministration.objects.filter(
            prescription_item_id__in=order_chain_ids(order), status="ADMINISTERED"
        )
        .exclude(pk=entry.pk)
        .select_related("prescription_item")
        .order_by("-administered_at")
    )
    if (order.frequency or "") == STAT_FREQUENCY:
        last = given.first()
        if last:
            raise ValidationError(
                {
                    "detail": f"This stat dose was already given at {_local(last.administered_at)}. "
                    "A further dose needs a new order."
                }
            )
        return ""
    if interval_days(order):
        last = given.filter(administered_at__gte=now - timedelta(hours=24)).first()
        if last:
            raise ValidationError(
                {"detail": f"This depot was already given at {_local(last.administered_at)}."}
            )
        return ""
    gap = shortest_dose_gap(order)
    if gap is None:
        return ""
    recent = list(given.filter(administered_at__gt=now - gap))
    if not recent:
        return ""
    if (
        entry.status != "MISSED"
        and _on_round(entry)
        and all(_on_round(e) and e.scheduled_time < entry.scheduled_time for e in recent)
    ):
        # An ordinary round after the earlier rounds, even if the last one was
        # late. A MISSED dose charted late, or an older round charted after a
        # later one, is a second dose close to the last and needs a reason.
        return ""
    reason = (early_reason or "").strip()
    if not reason:
        last = recent[0]
        raise ValidationError(
            {
                "early_reason": (
                    f"A dose of this order was given at {_local(last.administered_at)}, "
                    "less than the time between its rounds ago — check with the prescriber, "
                    "and record the reason if the dose is still given."
                )
            }
        )
    return reason[:400]


def interval_days(item):
    """A depot order's interval in days, or None for any other frequency."""
    return None if item.is_prn else INTERVAL_FREQUENCIES.get(item.frequency or "")


def next_due_on(item):
    """When a depot order's next dose is due: an interval after the last dose
    given under this order, else its first due date. None when it is not a
    depot order, or the course ends first."""
    from apps.ipd_ward.models import MedicationAdministration

    days = interval_days(item)
    if not days:
        return None
    last = (
        MedicationAdministration.objects.filter(prescription_item=item, status="ADMINISTERED")
        .order_by("-administered_at")
        .values_list("administered_at", flat=True)
        .first()
    )
    due = facility_time.local_date(last) + timedelta(days=days) if last else item.first_due_on
    if due is None or (item.ends_at and _depot_time(due) >= item.ends_at):
        return None
    return due


def _depot_time(day):
    return facility_time.combine_local(day, DEPOT_DOSE_TIME)


def slot_times(item, now=None):
    """Today's scheduled dose times for a regular order (none for PRN or stat).
    A depot has one: its due time, once the due date has come (an overdue depot
    stays until it is recorded). Nothing before the order was placed, and
    nothing at or after the end of the course."""
    if item.is_prn:
        return []
    if interval_days(item):
        due = next_due_on(item)
        return [_depot_time(due)] if due and due <= facility_time.local_date(now) else []
    day = facility_time.local_date(now)
    times = []
    for hhmm in FREQUENCY_SLOTS.get((item.frequency or "").strip().lower(), []):
        hour, minute = (int(x) for x in hhmm.split(":"))
        times.append(facility_time.combine_local(day, time(hour, minute)))
    placed = item.prescription.prescribed_at if getattr(item, "prescription_id", None) else None
    return [
        t for t in times if (not placed or t >= placed) and (not item.ends_at or t < item.ends_at)
    ]


def open_slot_times(item, now=None):
    """Dose times a nurse can still chart: today's, plus yesterday's from the
    last 24 h, so a 22:00 dose not recorded by midnight stays on the MAR as
    missed instead of disappearing (audit 2026-12-07). A depot's due time
    stays open however overdue it is."""
    now = now or timezone.now()
    if interval_days(item):
        return slot_times(item, now)
    times = slot_times(item, now) + slot_times(item, now - timedelta(days=1))
    return sorted(t for t in set(times) if t >= now - timedelta(hours=24))


def new_allergy_matches(item, allergies=None):
    """Allergy hard stops for this order that the prescriber did not already
    override when placing it: an allergy recorded after the order was placed.
    Checked again on the MAR and at dispensing (audit 2026-12-07)."""
    patient = item.prescription.encounter.patient
    blocking, _, _ = allergy_matches(patient, item.drug.generic_name, item.drug, allergies)
    overridden = {f.get("text") for f in (item.check_findings or []) if f.get("level") == "HARD"}
    return [t for t in blocking if t not in overridden]


def require_allergy_reason(item, reason):
    """A dose or dispense against a newly recorded allergy needs the clinical
    reason, as an override does when the order is placed. Returns the matches."""
    matches = new_allergy_matches(item)
    if matches and len((reason or "").strip()) < 5:
        raise ValidationError(
            {
                "allergy_override_reason": (
                    " ".join(matches)
                    + " Recorded after this order was placed — check with the prescriber, and give the reason if it is still given."
                )
            }
        )
    return matches


def _order_mar(item, entries, now, allergies=None):
    """One order on today's MAR: its dose times (charted or not yet) and, for a
    PRN, how many doses were given in the last 24 h against the written maximum."""
    by_time = {e.scheduled_time: e for e in entries if e.prescription_item_id == item.pk}
    slots = []
    # An order that is not active has no doses to give: only what was already
    # recorded today is shown (medication_orders).
    if item.status == "active":
        times = set(open_slot_times(item, now)) | {
            t for t, e in by_time.items() if e.status == "SCHEDULED"
        }
        if interval_days(item):
            # A depot given today moves its due date on; keep today's record in view.
            times |= {t for t in by_time if t >= now - timedelta(hours=24)}
    else:
        times = {t for t, e in by_time.items() if e.status != "SCHEDULED"}
    for at in sorted(times):
        entry = by_time.get(at)
        slots.append(
            {
                "time": at,
                "entry": str(entry.pk) if entry else None,
                "state": slot_state(entry, now) if entry else _time_state(at, now),
            }
        )
    given = prn_given_24h(item, now) if item.is_prn else None
    return {
        **_order_row(item),
        "allergy_alerts": (new_allergy_matches(item, allergies) if item.status == "active" else []),
        "slots": slots,
        "given_24h": given,
        "at_max": bool(item.is_prn and item.prn_max_per_24h and given >= item.prn_max_per_24h),
    }


MISSED_NOTE = "Not charted within 24 hours of its dose time."


def record_missed_doses(now=None):
    """Hourly: a regular dose time more than 24 h past with nothing charted
    leaves the MAR's open window (open_slot_times), so it is kept as a MISSED
    row instead of disappearing (audit 2026-12-19). A row still SCHEDULED past
    24 h becomes MISSED too. Depot doses stay open until recorded, and PRN and
    stat orders have no dose times. A MISSED dose can still be charted late.
    Returns how many rows were written. Cross-tenant (run by the beat task)."""
    from django.db.models import Case, F, TextField, Value, When
    from django.db.models.functions import Concat

    from apps.ipd_ward.models import Admission, MedicationAdministration

    from .services import CURRENT_ADMISSION_STATUSES

    now = now or timezone.now()
    cutoff = now - timedelta(hours=24)
    # Only a regular dose of an order still in force is missed: a PRN row is an
    # offer, a depot stays open until recorded, and a stopped order's rows are
    # not doses due. A note already on the row is kept, the reason appended.
    written = (
        MedicationAdministration.objects.filter(
            status="SCHEDULED",
            scheduled_time__lt=cutoff,
            prescription_item__isnull=False,
            prescription_item__status="active",
            prescription_item__is_prn=False,
            is_prn=False,
            admission__status__in=CURRENT_ADMISSION_STATUSES,
        )
        .exclude(prescription_item__frequency__in=list(INTERVAL_FREQUENCIES))
        .update(
            status="MISSED",
            notes=Case(
                When(notes="", then=Value(MISSED_NOTE)),
                default=Concat(F("notes"), Value("\n" + MISSED_NOTE)),
                output_field=TextField(),
            ),
            updated_at=now,
        )
    )
    for admission in Admission.objects.filter(status__in=CURRENT_ADMISSION_STATUSES):
        for item in admission_orders(admission).filter(status="active", is_prn=False):
            if interval_days(item):
                continue
            # The two days before the open window, so a sweep that did not run
            # for a while still catches up on yesterday's doses.
            times = {
                t
                for days in (1, 2)
                for t in slot_times(item, now - timedelta(days=days))
                if admission.admitted_at <= t < cutoff
            }
            if not times:
                continue
            charted = set(
                MedicationAdministration.objects.filter(
                    prescription_item=item, scheduled_time__in=times
                ).values_list("scheduled_time", flat=True)
            )
            for at in sorted(times - charted):
                MedicationAdministration.objects.create(
                    organization_id=admission.organization_id,
                    admission=admission,
                    prescription_item=item,
                    scheduled_time=at,
                    status="MISSED",
                    notes=MISSED_NOTE,
                    controlled_drug=item.controlled_drug,
                )
                written += 1
    return written


def mar_today(patient):
    from apps.ipd_ward.models import MedicationAdministration

    from . import services

    admission = services.current_admission(patient)
    if admission is None:
        return {"admission": None, "orders": [], "entries": [], "pending_effects": []}
    now = timezone.now()
    start = facility_time.combine_local(facility_time.local_date(now))
    entries = list(
        MedicationAdministration.objects.filter(
            admission=admission, scheduled_time__gte=start - timedelta(days=1)
        )
        .select_related("prescription_item__drug", "administered_by")
        .order_by("scheduled_time")
    )
    rows = [_mar_row(e, now) for e in entries]
    # Loaded once for every order's allergy re-check, not once per order.
    allergies = list(
        patient.allergy_records.exclude(verification_status="REFUTED").exclude(
            clinical_status="RESOLVED"
        )
    )
    return {
        "admission": str(admission.id),
        "orders": [
            _order_mar(item, entries, now, allergies)
            for item in admission_orders(admission).select_related(
                "prescription__prescribed_by",
                "prescription__encounter__patient",
                "cosigned_by",
                "authorised_by",
                "status_changed_by",
            )
        ],
        "entries": rows,
        "pending_effects": [
            r for r in rows if r["is_prn"] and r["status"] == "ADMINISTERED" and not r["effect"]
        ],
        # Who may witness a controlled-drug dose (the server refuses the giver).
        "witnesses": witness_choices(admission),
    }


def _mar_row(e, now):
    drug = e.prescription_item.drug.generic_name if e.prescription_item_id else ""
    return {
        "id": str(e.id),
        "order": str(e.prescription_item_id or ""),
        "drug": drug,
        "dose": e.prescription_item.dose if e.prescription_item_id else "",
        "scheduled_time": e.scheduled_time,
        "status": e.status,
        # A dose not yet recorded on an order that is no longer active is not due.
        "state": (
            "order-ended"
            if e.status == "SCHEDULED"
            and e.prescription_item_id
            and e.prescription_item.status != "active"
            else slot_state(e, now)
        ),
        "is_prn": e.is_prn,
        "prn_indication": e.prn_indication,
        "controlled_drug": e.controlled_drug,
        "witness_name": e.witness_name,
        "own_supply": e.own_supply,
        "notes": e.notes,
        "effect": e.effect,
        "administered_at": e.administered_at,
        "by": _name(e.administered_by),
        "prn_max_override_reason": e.prn_max_override_reason,
        "allergy_override_reason": e.allergy_override_reason,
        "early_dose_reason": e.early_dose_reason,
    }


def witness_choices(admission, user=None, encounter=None):
    """[{"id", "name"}] — clinical staff who can open the admission's (or, for
    a depot given in clinic, the visit's) branch and may witness a
    controlled-drug dose; never the person giving it."""
    from . import task_assignees

    branch_id = None
    if admission is not None:
        episode = getattr(admission, "episode", None)
        branch_id = (episode.branch_id if episode else None) or getattr(
            admission.encounter, "branch_id", None
        )
        organization_id = admission.organization_id
    else:
        branch_id, organization_id = encounter.branch_id, encounter.organization_id
    people = task_assignees.people_at_branch(organization_id, branch_id)
    return [p for p in people if not user or p["id"] != str(user.pk)]


def resolve_witness(admission, user, witness_id, encounter=None):
    """The witness for a controlled-drug dose: a named member of the clinical
    staff, picked from the list, who is not the person giving the dose."""
    wanted = str(witness_id or "").strip()
    if not wanted:
        raise ValidationError(
            {"witness": "A controlled drug needs a witness — choose the second clinician present."}
        )
    if wanted == str(user.pk):
        raise ValidationError({"witness": "The witness must be someone other than you."})
    if not any(p["id"] == wanted for p in witness_choices(admission, user, encounter)):
        raise ValidationError({"witness": "Choose the witness from the clinical staff list."})
    from apps.accounts.models import User

    return User.objects.get(pk=wanted)


def require_confirmed(item):
    """A telephone or PRN order is given or dispensed only once confirmed
    (2026-11-13); a declined one never is."""
    if getattr(item, "order_type", "PRESCRIPTION") != "PRESCRIPTION" and not getattr(
        item, "cosigned_at", None
    ):
        raise ValidationError(
            {
                "detail": "This order is not administerable until it is confirmed by the psychiatrist."
            }
        )


@transaction.atomic
def administer_order(admission, item, user, outcome, *, slot="", **documentation):
    """Record a dose against an order: at one of today's dose times, or — with
    no slot — as an unscheduled dose (every PRN dose, a stat dose, or a regular
    medicine given outside its round). The MAR row is created on recording."""
    from django.utils.dateparse import parse_datetime

    from apps.ipd_ward.models import MedicationAdministration

    now = timezone.now()
    # One recording per order at a time: without the lock, two recordings of the
    # same dose time both find no MAR row and each create one (a dose recorded
    # twice). The second now finds the first's row and is told it is recorded.
    item = type(item).objects.select_for_update().get(pk=item.pk)
    from .medication_orders import require_active

    require_active(item, "given")
    require_confirmed(item)
    if slot:
        when = parse_datetime(str(slot))
        if when is None:
            raise ValidationError({"slot": "Choose the dose time."})
        when = facility_time.make_local_aware(when)
        entry = MedicationAdministration.objects.filter(
            admission=admission, prescription_item=item, scheduled_time=when
        ).first()
        if entry is None and when not in open_slot_times(item, now):
            raise ValidationError(
                {"slot": "That is not one of this order's dose times in the last 24 hours."}
            )
    else:
        entry = None
        when = now
    if entry is None:
        entry = MedicationAdministration.objects.create(
            organization_id=admission.organization_id,
            admission=admission,
            prescription_item=item,
            scheduled_time=when,
            is_prn=item.is_prn,
            controlled_drug=item.controlled_drug,
        )
    return record_administration(entry, user, outcome, **documentation)


@transaction.atomic
def record_administration(
    entry,
    user,
    outcome,
    *,
    notes="",
    indication="",
    witness="",
    own_supply=False,
    override_reason="",
    allergy_override_reason="",
    early_reason="",
):
    """Given / Declined / Withheld — each with the documentation it needs.

    The dose row is locked and its status re-read, so two nurses (or a
    double-tap, or a retry) recording the same dose at once record it once; the
    second gets "already recorded". A given dose also locks its order, so two
    doses given together can't both pass the 24 h maximum or the timing check
    (check_dose_timing) on the same count. The order is locked before the dose
    row, in the same order as administer_order, so the two can't deadlock."""
    order = None
    if entry.prescription_item_id:
        order_model = type(entry)._meta.get_field("prescription_item").related_model
        order = order_model.objects.select_for_update().get(pk=entry.prescription_item_id)
    entry = type(entry).objects.select_for_update().get(pk=entry.pk)
    if entry.status not in ("SCHEDULED", "MISSED"):
        raise ValidationError({"detail": "This dose has already been recorded."})
    if order is not None:
        # The order decides the checks, whichever route created the MAR row
        # (ipd/mar/ rows were created with these flags off).
        entry.is_prn = entry.is_prn or order.is_prn
        entry.controlled_drug = entry.controlled_drug or order.controlled_drug
    if outcome == "ADMINISTERED" and order is not None:
        from .medication_orders import require_active

        require_active(order, "given")
        require_confirmed(order)
        if require_allergy_reason(order, allergy_override_reason):
            entry.allergy_override_reason = allergy_override_reason.strip()[:400]
    notes = (notes or "").strip()
    if outcome not in ("ADMINISTERED", "REFUSED", "WITHHELD"):
        raise ValidationError({"outcome": "Use ADMINISTERED, REFUSED or WITHHELD."})
    if outcome != "ADMINISTERED" and not notes:
        raise ValidationError(
            {"notes": "A reason is required when a dose is declined or withheld."}
        )
    witness_user = None
    if outcome == "ADMINISTERED":
        if entry.controlled_drug:
            witness_user = resolve_witness(entry.admission, user, witness, entry.encounter)
        if entry.is_prn and not (indication or "").strip():
            raise ValidationError({"prn_indication": "Say why the PRN dose is being given now."})
        if order:
            # The order was locked above: two doses recorded together can't
            # both pass the 24 h maximum or the timing check on the same count.
            entry.early_dose_reason = check_dose_timing(entry, order, early_reason)
        if (
            entry.is_prn
            and order
            and order.prn_max_per_24h
            and prn_given_24h(order) >= order.prn_max_per_24h
        ):
            if not (override_reason or "").strip():
                raise ValidationError(
                    {
                        "override_reason": (
                            f"The maximum of {order.prn_max_per_24h} doses in 24 h has already been given — review "
                            "with the prescriber, and record the reason if the dose is still given."
                        )
                    }
                )
            entry.prn_max_override_reason = override_reason.strip()[:400]
    entry.status = outcome
    entry.administered_by = user
    entry.administered_at = timezone.now()
    entry.notes = notes
    entry.prn_indication = (indication or entry.prn_indication).strip()
    entry.witness = witness_user
    entry.witness_name = _name(witness_user) if witness_user else ""
    entry.own_supply = bool(own_supply)
    entry.save()
    return entry


def record_effect(entry, user, effect):
    effect = (effect or "").strip()
    if not entry.is_prn or entry.status != "ADMINISTERED":
        raise ValidationError({"detail": "Only a given PRN dose has an effect to record."})
    if not effect:
        raise ValidationError({"effect": "Record the effect."})
    entry.effect = effect
    entry.effect_recorded_at = timezone.now()
    entry.save(update_fields=["effect", "effect_recorded_at", "updated_at"])
    return entry


# ── restrictive practice ──
DE_ESCALATION = [
    "Verbal de-escalation",
    "Reduced stimulation / space offered",
    "Oral PRN offered first",
    "Support person involved",
]


def _check_label(kind, minutes):
    if kind == "RAPID_TRANQUILLISATION":
        return f"{minutes} min — pulse, BP, RR, SpO₂, temp, consciousness, hydration"
    if kind == "RESTRAINT":
        return f"{minutes} min — airway, breathing, circulation, position"
    return f"Seclusion review at {minutes // 60} h (nurse + doctor)"


@transaction.atomic
def record_restrictive_episode(patient, user, data):
    kind = data.get("kind")
    if kind not in dict(RestrictivePracticeEpisode.KIND_CHOICES):
        raise ValidationError({"kind": "Choose the intervention."})
    tried = [d for d in (data.get("de_escalation") or []) if d in DE_ESCALATION]
    if not tried:
        raise ValidationError({"de_escalation": "Document the de-escalation attempted first."})
    if data.get("injury_check") not in dict(RestrictivePracticeEpisode.INJURY_CHOICES):
        raise ValidationError({"injury_check": "Record the injury check."})
    try:
        authoriser_id = uuid.UUID(str(data.get("authorised_by")))
    except ValueError:
        authoriser_id = None
    authoriser = restrictive_authorisers(patient.organization_id).filter(pk=authoriser_id).first()
    if authoriser is None:
        raise ValidationError({"authorised_by": "Name the person who authorised it."})
    debrief = data.get("client_debrief") or "PENDING"
    if debrief not in ("PENDING", "DONE"):
        raise ValidationError({"client_debrief": "Client debrief is Pending or Done."})
    start = data.get("start_at")
    if not start:
        raise ValidationError({"start_at": "Record the start time."})
    from django.utils.dateparse import parse_datetime

    start_at = parse_datetime(str(start))
    if start_at is None:
        raise ValidationError({"start_at": "Enter a valid start time."})
    if timezone.is_naive(start_at):
        start_at = facility_time.make_local_aware(start_at)
    episode = RestrictivePracticeEpisode.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        kind=kind,
        de_escalation=tried,
        authorised_by=authoriser,
        start_at=start_at,
        injury_check=data["injury_check"],
        incident_reference=(data.get("incident_reference") or "").strip(),
        staff_debrief_held=bool(data.get("staff_debrief_held")),
        recorded_by=user,
        client_debrief_at=timezone.now() if debrief == "DONE" else None,
    )
    for minutes in settings.RESTRICTIVE_CHECK_MINUTES.get(kind, []):
        RestrictiveCheck.objects.create(
            organization_id=patient.organization_id,
            episode=episode,
            label=_check_label(kind, minutes),
            due_at=start_at + timedelta(minutes=minutes),
        )
    from . import plan_extras

    if not plan_extras.can_cosign(authoriser):
        plan_extras.request_cosign(
            patient,
            user,
            "RESTRICTIVE_PRACTICE",
            f"{episode.get_kind_display()} authorised by {_name(authoriser)} from "
            f"{_local(start_at)}",
            subject_type="RestrictivePracticeEpisode",
            subject_id=episode.pk,
        )
    return episode


def restrictive_authorisers(organization_id):
    """Who may be named as authoriser: prescribers and senior (co-signing)
    clinicians. One who is not senior triggers a co-signature request."""
    return users_with_permission(
        ["clinical.medication.prescribe", "clinical.cosign"], organization_id
    )


def complete_check(check, user):
    if check.done_at:
        raise ValidationError({"detail": "Already recorded."})
    check.done_at, check.done_by = timezone.now(), user
    check.save()
    return check


def end_episode(episode, end_at=None):
    if episode.end_at:
        raise ValidationError({"detail": "This episode has already ended."})
    if end_at:
        from django.utils.dateparse import parse_datetime

        parsed = parse_datetime(str(end_at))
        if parsed is None:
            raise ValidationError({"end_at": "Enter a valid end time."})
        end_at = facility_time.make_local_aware(parsed)
        if end_at > timezone.now() + timedelta(minutes=1):
            raise ValidationError({"end_at": "The end cannot be in the future."})
    episode.end_at = end_at or timezone.now()
    if episode.end_at < episode.start_at:
        raise ValidationError({"end_at": "The end cannot be before the start."})
    episode.save(update_fields=["end_at", "updated_at"])
    return episode


def client_debrief(episode):
    episode.client_debrief_at = timezone.now()
    episode.save(update_fields=["client_debrief_at", "updated_at"])
    return episode


def seclusion_review_due(episode):
    """An ongoing seclusion past the configured maximum needs independent senior review."""
    return bool(
        episode.kind == "SECLUSION"
        and not episode.end_at
        and timezone.now() - episode.start_at >= timedelta(minutes=settings.SECLUSION_MAX_MINUTES)
    )


# ── SBAR ──


def allergy_text(patient):
    """The allergy line carried into handovers and module context."""
    allergies = patient.allergy_records.exclude(verification_status="REFUTED").exclude(
        clinical_status="RESOLVED"
    )
    if allergies.exists():
        return ", ".join(
            f"{a.substance}{' (unconfirmed)' if a.verification_status == 'UNCONFIRMED' else ''}"
            for a in allergies
        )
    return {"NONE": "No known allergies", "UNKNOWN": "Allergy status unknown"}.get(
        patient.allergy_status, "Not recorded"
    )


def build_sbar(patient, user):
    """Handover text built from the record — nothing is typed twice."""
    from apps.triage.models import VitalSigns

    from . import intake, services

    signed = intake.current_draft(patient) or intake.latest_signed(patient)
    sections = signed.sections if signed else {}
    triage = services.latest_signed_triage(patient)
    allergies = allergy_text(patient)
    meds = MedicationHistoryEntry.objects.filter(patient=patient, superseded_at__isnull=True)
    meds_text = (
        "; ".join(f"{m.name} {m.dose} {m.frequency}".strip() for m in meds) or "none recorded"
    )
    vital = (
        episode_scope.in_current_episode(
            VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
        )
        .order_by("-recorded_at")
        .first()
    )
    vitals_text = "—"
    if vital:
        score = ews_module.from_vital(vital)
        vitals_text = (
            f"{score['label']} · HR {vital.heart_rate or '–'} · BP "
            f"{vital.systolic_bp or '–'}/{vital.diastolic_bp or '–'} · RR {vital.respiratory_rate or '–'} · "
            f"T {vital.temperature_c or '–'} · SpO₂ {vital.spo2 or '–'} ({_local(vital.recorded_at)})"
        )
    alerts = [a.label for a in ClinicalAlert.objects.filter(patient=patient, status="ACTIVE")]
    risk = sections.get("risk", {})
    mse = mental_state.exam_text(sections.get("mse", {}))
    scores = []
    for code in ("PHQ9", "GAD7", "PAWSS", "PCL5", "EPDS"):
        s = (
            episode_scope.in_current_episode(
                OutcomeScore.objects.filter(patient=patient, instrument=code), patient
            )
            .order_by("-recorded_at")
            .first()
        )
        if s:
            scores.append(f"{code} {s.score}")
    from apps.clinical_encounter.models import DiagnosisCode

    dx = (
        "; ".join(
            d.code_and_label
            for d in episode_scope.in_current_episode(
                DiagnosisCode.objects.filter(encounter__patient=patient, status="ACTIVE"),
                patient,
                "encounter__episode",
            )
            .exclude(verification_status__in=DiagnosisCode.NOT_ASSERTED)
            .select_related("icd11_code")
        )
        or "none recorded"
    )
    plan = services.current_or_latest_episode(patient)
    plan_text = ""
    if plan and hasattr(plan, "care_plan"):
        actions = plan.care_plan.activities.exclude(decision="DECLINED").exclude(action_key="")
        if actions.exists():
            plan_text = (
                "Plan: "
                + "; ".join(f"{a.title} ({a.get_priority_display() or '—'})" for a in actions)
                + ". "
            )
    priority = triage.get_priority_display() if triage and triage.priority else "not triaged"
    handover = sections.get("close", {}).get("message", "")
    age = patient.age_years
    return (
        f"SITUATION\n{patient.get_full_name()} ({patient.citramac_number}), "
        f"{age if age is not None else 'age unknown'} {patient.get_gender_display() if patient.gender else ''}. "
        f"Priority {priority}. {sections.get('pres', {}).get('own') or (triage.presenting_concern if triage else '') or ''}\n"
        f"ALLERGIES: {allergies}\n\n"
        f"BACKGROUND\n{sections.get('sx', {}).get('hpi') or sections.get('pres', {}).get('own') or '—'}\n"
        f"Past psychiatric: {sections.get('mh', {}).get('past_psych') or '—'}\n"
        f"Medicines: {meds_text}\n\n"
        f"ASSESSMENT\nVitals: {vitals_text}\n"
        f"Active alerts: {'; '.join(alerts) or 'none'}\n"
        f"Risk formulation: {risk.get('summary') if risk.get('formulation_signed_at') else 'not yet signed'}"
        f"{' · next 24–72 h: ' + risk['change_72h'] if risk.get('change_72h') else ''}\n"
        f"MSE: mood {mse.get('mood') or '—'}; thought {mse.get('thought_content') or '—'}; "
        f"perception {mse.get('perception') or '—'}; insight {mse.get('insight') or '—'}\n"
        f"Scores: {' · '.join(scores) or 'none'}\n"
        f"Diagnosis: {dx}\n\n"
        f"RECOMMENDATION\n{plan_text}{('Handover: ' + handover + '. ') if handover else ''}"
        f"Request senior review / receiving-unit acceptance. Prepared by {_name(user)} at {_local(timezone.now(), '%H:%M')}."
    )
