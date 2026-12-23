"""
Medication and lab orders that wait for payment, and how they are released
(owner decisions 2026-11-30; clearance rules in apps.billing.gate).

- `awaiting()` — orders the pharmacy can't dispense, or the lab can't collect,
  yet: not cleared, not handed over, not cancelled, placed in the last
  AWAITING_DAYS. The cashier's list (Billing → Orders awaiting payment).
- `add_to_bill()` — the cashier puts the order on the client's bill: a charge
  for a priced tariff line, linked to the order, at the client's rate
  (care_pathway.pricing). The client then pays through the usual invoice and
  payment in the client's billing workspace; once the charge is paid, the order
  is cleared.
- `override()` — a senior clinician (`clinical.cosign`) records "emergency —
  give now, bill later" with the reason. The charge still goes on the bill.
- `charge_dispense()` / `charge_collection()` — at hand-over, a cleared order
  (not one the client paid for upfront) is charged automatically at the tariff
  line linked to the medicine or test (BillingService.drug / .lab_test): one
  charge per dispense, at the quantity dispensed; one per collected sample.
  With no linked line nothing is charged, and the item is listed in
  `not_charged()` for the cashier to add — nothing handed over goes unbilled
  without anyone seeing it.
"""

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission

from .gate import billing_events, order_clearance, payer_clearance
from .models import PaymentOverride

logger = logging.getLogger(__name__)

AWAITING_DAYS = 30
KINDS = ("medication", "lab", "dispense")


def _order(kind, pk):
    from django.shortcuts import get_object_or_404

    from apps.clinical_encounter.models import PrescriptionItem
    from apps.lims.models import LabOrder

    if kind == "medication":
        return get_object_or_404(
            PrescriptionItem.objects.select_related("drug", "prescription__encounter__patient"),
            pk=pk,
        )
    if kind == "lab":
        return get_object_or_404(
            LabOrder.objects.select_related("loinc_code", "encounter__patient"), pk=pk
        )
    if kind == "dispense":
        from apps.pharmacy.models import DispenseRecord

        return get_object_or_404(
            DispenseRecord.objects.select_related(
                "prescription_item__drug", "prescription_item__prescription__encounter__patient"
            ),
            pk=pk,
        )
    raise ValidationError({"kind": "Unknown order kind."})


def _patient(kind, order):
    if kind == "medication":
        return order.prescription.encounter.patient
    if kind == "dispense":
        return order.prescription_item.prescription.encounter.patient
    return order.encounter.patient


def _clearance(kind, order, events=None, **known):
    return order_clearance(
        prescription_item=order if kind == "medication" else None,
        lab_order=order if kind == "lab" else None,
        events=events,
        **known,
    )


def _name(user):
    return (user.get_full_name() or user.get_username()) if user else ""


def _row(kind, order, clearance, lines=None):
    patient = _patient(kind, order)
    if kind == "medication":
        what = f"{order.drug} — {order.dose}, {order.route}".strip(" ,—")
        when = order.prescription.prescribed_at
        by = order.prescription.prescribed_by
    else:
        what = order.loinc_code.description
        when = order.ordered_at
        by = order.ordered_by
    charge = getattr(order, "charge_item", None)
    line = tariff_line_for(kind, order, lines)
    return {
        "linked_service": str(line.pk) if line else "",
        "kind": kind,
        "id": str(order.pk),
        "client_id": str(patient.pk),
        "client_name": patient.preferred_name or patient.get_full_name(),
        "client_number": patient.citramac_number,
        "what": what,
        "search_hint": order.drug.generic_name if kind == "medication" else what,
        "ordered_at": when,
        "ordered_by": _name(by),
        "on_bill": bool(charge and charge.voided_at is None),
        "clearance": clearance,
    }


def awaiting():
    """Every order waiting for payment that the caller's branch scope can see."""
    from apps.clinical_encounter.models import PrescriptionItem
    from apps.lims.models import LabOrder

    since = timezone.now() - timedelta(days=AWAITING_DAYS)
    medication = (
        PrescriptionItem.objects.filter(
            prescription__prescribed_at__gte=since,
            dispense_records__isnull=True,
            # Held, stopped or entered in error: nothing to pay for until it is active.
            status="active",
        )
        .select_related(
            "drug",
            "prescription__prescribed_by",
            "prescription__encounter__patient__insurer",
            "payment_override__overridden_by",
            "charge_item",
        )
        .order_by("-prescription__prescribed_at")
    )
    labs = (
        LabOrder.objects.filter(ordered_at__gte=since, status="ORDERED")
        .select_related(
            "loinc_code",
            "ordered_by",
            "encounter__patient__insurer",
            "payment_override__overridden_by",
            "charge_item",
        )
        .order_by("-ordered_at")
    )
    from apps.care_pathway.models import BillingService
    from apps.insurance_claims.models import PreAuthorization

    # Read once for the page, not once per row.
    preauth_encounters = set(
        PreAuthorization.objects.filter(status="APPROVED", encounter__isnull=False).values_list(
            "encounter_id", flat=True
        )
    )
    lines = {}
    for line in BillingService.objects.filter(active=True).exclude(
        drug__isnull=True, lab_test__isnull=True
    ):
        for key in (("drug", line.drug_id), ("lab", line.lab_test_id)):
            if key[1] is not None:
                lines.setdefault(key, line)
    payers, events, rows = {}, {}, []
    for kind, orders in (("medication", medication), ("lab", labs)):
        for order in orders[:300]:
            patient = _patient(kind, order)
            if patient.pk not in payers:
                payers[patient.pk] = payer_clearance(patient)
            if payers[patient.pk] is not None:
                continue  # cleared by payer or admission
            if patient.pk not in events:
                events[patient.pk] = billing_events(patient)
            clearance = _clearance(
                kind,
                order,
                events[patient.pk],
                payer=None,
                preauth_encounters=preauth_encounters,
            )
            if not clearance["cleared"]:
                rows.append(_row(kind, order, clearance, lines))
    rows.sort(key=lambda r: r["ordered_at"], reverse=True)
    return rows


@transaction.atomic
def add_to_bill(user, kind, pk, service_id, quantity, remember=False):
    """The cashier charges an order before it is handed over (medication, lab), or
    a dispense / collected sample that was handed over uncharged (dispense, lab).
    `remember` links the line to the medicine or test, so later hand-overs are
    charged at it automatically."""
    from apps.care_pathway.models import BillingService
    from apps.care_pathway.pricing import charge_fields

    order = _order(kind, pk)
    patient = _patient(kind, order)
    already = "This is already on the client's bill."
    if getattr(order, "charge_item", None) is not None:
        raise ValidationError({"detail": already})
    if kind == "medication" and order.dispense_records.filter(charge_item__isnull=False).exists():
        raise ValidationError({"detail": "This order's dispenses are already on the bill."})
    # Nothing that was stopped, cancelled or reversed is charged (security review
    # 2026-12-03): a reversed dispense's voided charge must not come back.
    if kind == "medication" and order.status != "active":
        raise ValidationError(
            {"detail": f"This order is {order.get_status_display().lower()}, so it isn't charged."}
        )
    if kind == "lab" and order.status == "CANCELLED":
        raise ValidationError({"detail": "This test was cancelled, so it isn't charged."})
    if kind == "dispense" and order.reversed_at:
        raise ValidationError({"detail": "This dispense was reversed, so it isn't charged."})
    service = BillingService.objects.filter(pk=service_id, active=True).first()
    if service is None:
        raise ValidationError({"service": "Choose the tariff line for this."})
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        quantity = 0
    if not 1 <= quantity <= 1000:
        raise ValidationError({"quantity": "Enter the quantity (1 to 1000)."})
    if charge_fields(service, patient).get("unit_price") is None:
        raise ValidationError(
            {
                "service": f"{service.name} has no price yet. An Org Admin sets it on the "
                "Service Tariff page."
            }
        )
    link = {
        "medication": "prescription_item",
        "lab": "lab_order",
        "dispense": "dispense_record",
    }[kind]
    try:
        with transaction.atomic():
            _create_charge(user, patient, service, quantity, **{link: order})
    except IntegrityError:
        raise ValidationError({"detail": already}) from None
    if remember:
        remember_line(kind, order, service)
    if kind == "dispense":
        return {"kind": kind, "id": str(order.pk), "charged": True}
    order = _order(kind, pk)
    return _row(kind, order, _clearance(kind, order))


@transaction.atomic
def override(user, kind, pk, reason):
    if not has_permission(user, "clinical.cosign"):
        raise PermissionDenied(
            "Only a senior clinician can record an emergency 'give now, bill later'."
        )
    from apps.accounts.practitioner_profile import require_current_licence

    require_current_licence(user)
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValidationError({"reason": "Give the clinical reason this can't wait for payment."})
    if kind not in ("medication", "lab"):
        raise ValidationError({"kind": "An emergency override is for a medication or lab order."})
    order = _order(kind, pk)
    if getattr(order, "payment_override", None) is not None:
        raise ValidationError(
            {"detail": "An emergency override is already recorded for this order."}
        )
    patient = _patient(kind, order)
    try:
        PaymentOverride.objects.create(
            organization_id=patient.organization_id,
            prescription_item=order if kind == "medication" else None,
            lab_order=order if kind == "lab" else None,
            reason=reason[:2000],
            overridden_by=user,
        )
    except IntegrityError:
        raise ValidationError(
            {"detail": "An emergency override is already recorded for this order."}
        ) from None
    order = _order(kind, pk)
    return _row(kind, order, _clearance(kind, order))


# ── charging at hand-over ──────────────────────────────────────────────────


def dispensed_drug_id(record):
    """The medicine a dispense record handed over: the product chosen for an
    ingredient-named order (DispenseRecord.dispensed_drug), else the ordered
    medicine itself. Charged and listed by what was handed over."""
    return record.dispensed_drug_id or record.prescription_item.drug_id


def tariff_line_for(kind, order, known=None):
    """The active tariff line linked to this order's medicine or test, if any.
    `known` is {("drug" | "lab", id): line}, already read for a whole list.
    For a dispense, the medicine handed over (dispensed_drug_id)."""
    from apps.care_pathway.models import BillingService

    if kind in ("medication", "dispense"):
        drug_id = order.drug_id if kind == "medication" else dispensed_drug_id(order)
        if known is not None:
            return known.get(("drug", drug_id))
        return BillingService.objects.filter(active=True, drug_id=drug_id).first()
    if known is not None:
        return known.get(("lab", order.loinc_code_id))
    return BillingService.objects.filter(active=True, lab_test_id=order.loinc_code_id).first()


def _create_charge(user, patient, service, quantity, **link):
    from apps.care_pathway.models import ChargeItem
    from apps.care_pathway.pricing import charge_fields
    from apps.care_pathway.services import open_episode_for

    return ChargeItem.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        episode=open_episode_for(patient),
        quantity=quantity,
        created_by=user,
        **link,
        **charge_fields(service, patient),
    )


def charge_dispense(user, prescription_item, records, clearance):
    """Charge each dispense record of a cleared order at the linked tariff line.
    An order already on the bill (paid upfront, or added by the cashier) covers
    the quantity billed; only units dispensed beyond it are charged, at the bill
    line's own service (audit 2026-12-07: repeat dispenses went uncharged)."""
    on_bill = getattr(prescription_item, "charge_item", None)
    patient = prescription_item.prescription.encounter.patient
    if on_bill is not None and on_bill.voided_at is None:
        new_ids = [r.pk for r in records]
        before = sum(
            prescription_item.dispense_records.filter(reversed_at__isnull=True)
            .exclude(pk__in=new_ids)
            .values_list("quantity_dispensed", flat=True)
        )
        cover = max(0, on_bill.quantity - before)
        charges = []
        for record in records:
            free = min(cover, record.quantity_dispensed)
            cover -= free
            if record.quantity_dispensed > free:
                charges.append(
                    _create_charge(
                        user,
                        patient,
                        on_bill.service,
                        record.quantity_dispensed - free,
                        dispense_record=record,
                    )
                )
        return charges
    if clearance["basis"] == "PAID":
        return []
    charges = []
    for record in records:
        # Charged at the line for the medicine handed over: a product chosen
        # for an ingredient-named order, else the ordered medicine.
        service = tariff_line_for("dispense", record)
        if service is None:
            # Handed over with nothing to charge it to: listed for finance under
            # "not charged" (not_charged), and the pharmacist sees it on the
            # dispense (DispenseRecordSerializer.charged). Logged, so a missing
            # tariff line shows in the logs too (audit 2026-12-19).
            logger.warning(
                "Dispense not charged: no tariff line for drug %s (order %s)",
                dispensed_drug_id(record),
                prescription_item.pk,
            )
            continue
        charges.append(
            _create_charge(
                user, patient, service, record.quantity_dispensed, dispense_record=record
            )
        )
    return charges


def charge_collection(user, lab_order, clearance):
    """Charge a collected sample's test at the linked tariff line, unless the
    order is already on the bill (paid upfront, or added by the cashier)."""
    on_bill = getattr(lab_order, "charge_item", None)
    if clearance["basis"] == "PAID" or (on_bill is not None and on_bill.voided_at is None):
        return None
    service = tariff_line_for("lab", lab_order)
    if service is None:
        return None
    return _create_charge(user, lab_order.encounter.patient, service, 1, lab_order=lab_order)


def not_charged():
    """Medicines dispensed and samples collected (last AWAITING_DAYS) with no
    charge — no tariff line was linked when they were handed over."""
    from apps.lims.models import LabOrder
    from apps.pharmacy.models import DispenseRecord

    since = timezone.now() - timedelta(days=AWAITING_DAYS)
    rows = []
    for record in (
        DispenseRecord.objects.filter(
            dispensed_at__gte=since, charge_item__isnull=True, reversed_at__isnull=True
        )
        .exclude(prescription_item__charge_item__isnull=False)
        .select_related(
            "prescription_item__drug",
            "dispensed_drug",
            "prescription_item__prescription__encounter__patient",
            "dispensed_by",
        )
        .order_by("-dispensed_at")[:300]
    ):
        item = record.prescription_item
        patient = item.prescription.encounter.patient
        # The medicine handed over: the product, for an ingredient-named order.
        drug = record.dispensed_drug or item.drug
        rows.append(
            {
                "kind": "dispense",
                "id": str(record.pk),
                "client_id": str(patient.pk),
                "client_name": patient.preferred_name or patient.get_full_name(),
                "client_number": patient.citramac_number,
                "what": f"{drug} × {record.quantity_dispensed}",
                "search_hint": drug.generic_name,
                "quantity": record.quantity_dispensed,
                "linked_service": _linked("dispense", record),
                "handed_over_at": record.dispensed_at,
                "handed_over_by": _name(record.dispensed_by),
            }
        )
    for order in (
        LabOrder.objects.filter(
            ordered_at__gte=since, charge_item__isnull=True, specimens__isnull=False
        )
        .select_related("loinc_code", "encounter__patient")
        .distinct()
        .order_by("-ordered_at")[:300]
    ):
        patient = order.encounter.patient
        specimen = order.specimens.order_by("collected_at").first()
        rows.append(
            {
                "kind": "lab",
                "id": str(order.pk),
                "client_id": str(patient.pk),
                "client_name": patient.preferred_name or patient.get_full_name(),
                "client_number": patient.citramac_number,
                "what": order.loinc_code.description,
                "search_hint": order.loinc_code.description,
                "quantity": 1,
                "linked_service": _linked("lab", order),
                "handed_over_at": specimen.collected_at if specimen else order.ordered_at,
                "handed_over_by": _name(specimen.collected_by) if specimen else "",
            }
        )
    rows.sort(key=lambda r: r["handed_over_at"], reverse=True)
    return rows


def _linked(kind, order):
    line = tariff_line_for(kind, order)
    return str(line.pk) if line else ""


def remember_line(kind, order, service):
    """Link `service` to the order's medicine or test for next time, moving the
    link off any other line (one line per medicine / test)."""
    from apps.care_pathway.models import BillingService

    # Each line is saved on its own (not .update()), so the audit signals record
    # every link moved off a line as well as the one set (review 2026-12-03).
    if kind in ("medication", "dispense"):
        drug_id = order.drug_id if kind == "medication" else dispensed_drug_id(order)
        for other in BillingService.objects.filter(drug_id=drug_id).exclude(pk=service.pk):
            other.drug = None
            other.save(update_fields=["drug", "updated_at"])
        service.drug_id = drug_id
        service.save(update_fields=["drug", "updated_at"])
    else:
        for other in BillingService.objects.filter(lab_test_id=order.loinc_code_id).exclude(
            pk=service.pk
        ):
            other.lab_test = None
            other.save(update_fields=["lab_test", "updated_at"])
        service.lab_test_id = order.loinc_code_id
        service.save(update_fields=["lab_test", "updated_at"])
