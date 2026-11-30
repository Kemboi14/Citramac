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
"""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission

from .gate import billing_events, order_clearance, payer_clearance
from .models import PaymentOverride

AWAITING_DAYS = 30
KINDS = ("medication", "lab")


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
    raise ValidationError({"kind": "Unknown order kind."})


def _patient(kind, order):
    return order.prescription.encounter.patient if kind == "medication" else order.encounter.patient


def _clearance(kind, order, events=None):
    return order_clearance(
        prescription_item=order if kind == "medication" else None,
        lab_order=order if kind == "lab" else None,
        events=events,
    )


def _name(user):
    return (user.get_full_name() or user.get_username()) if user else ""


def _row(kind, order, clearance):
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
    return {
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
            prescription__prescribed_at__gte=since, dispense_records__isnull=True
        )
        .select_related(
            "drug",
            "prescription__prescribed_by",
            "prescription__encounter__patient__insurer",
            "payment_override",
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
            "payment_override",
            "charge_item",
        )
        .order_by("-ordered_at")
    )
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
            clearance = _clearance(kind, order, events[patient.pk])
            if not clearance["cleared"]:
                rows.append(_row(kind, order, clearance))
    rows.sort(key=lambda r: r["ordered_at"], reverse=True)
    return rows


@transaction.atomic
def add_to_bill(user, kind, pk, service_id, quantity):
    from apps.care_pathway.models import BillingService, ChargeItem
    from apps.care_pathway.pricing import charge_fields

    order = _order(kind, pk)
    patient = _patient(kind, order)
    if getattr(order, "charge_item", None) is not None:
        raise ValidationError({"detail": "This order is already on the client's bill."})
    service = BillingService.objects.filter(pk=service_id, active=True).first()
    if service is None:
        raise ValidationError({"service": "Choose the tariff line for this order."})
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        quantity = 0
    if not 1 <= quantity <= 1000:
        raise ValidationError({"quantity": "Enter the quantity (1 to 1000)."})
    fields = charge_fields(service, patient)
    if fields.get("unit_price") is None:
        raise ValidationError(
            {
                "service": f"{service.name} has no price yet. An Org Admin sets it on the "
                "Service Tariff page."
            }
        )
    from apps.care_pathway.services import open_episode_for

    episode = open_episode_for(patient)
    try:
        ChargeItem.objects.create(
            organization_id=patient.organization_id,
            patient=patient,
            episode=episode,
            quantity=quantity,
            created_by=user,
            prescription_item=order if kind == "medication" else None,
            lab_order=order if kind == "lab" else None,
            **fields,
        )
    except IntegrityError:
        raise ValidationError({"detail": "This order is already on the client's bill."}) from None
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
