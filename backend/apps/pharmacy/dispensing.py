"""
Handing a medicine over against an order, and reversing one recorded in error.

- Only an **active** order is dispensed (apps.care_pathway.medication_orders):
  a held, stopped or entered-in-error order is refused by name.
- When the prescriber gave a quantity to dispense (R4
  dispenseRequest.quantity), the total handed over, reversals excluded, never
  exceeds it.
- One press of Dispense carries a `client_request_id`, required (audit
  2026-12-19). A retry with the same id
  returns what was recorded the first time and takes no more stock (guide.md §4
  "fail safely": idempotent writes via a stable identifier).
- An order naming an ingredient is filled with a product the organisation
  recorded as containing only that ingredient, chosen by the pharmacist
  (products_for); the record keeps which (dispensed_drug). Audit 2026-12-19.
- Every batch taken is a DISPENSE StockMovement linked to its DispenseRecord.
- A dispense recorded in error, before the medicine left the pharmacy, is
  reversed with a reason by pharmacy staff: the units go back to the same batch
  (a DISPENSE_REVERSAL movement), its charge is voided unless it is already on an
  invoice, and the record stays (R4 MedicationDispense.status entered-in-error).
  Because a reversal puts stock back, it is limited (security review
  2026-12-03): only within REVERSAL_WINDOW of the dispense, and a controlled
  drug's dispense is reversed by a second person, never the one who dispensed it.

Owner decisions 2026-12-03.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .fefo import dispense_fefo
from .models import DispenseRecord, DrugStockItem, StockMovement

REVERSAL_WINDOW = timedelta(hours=24)


def can_dispense(user):
    from apps.accounts.access import has_permission

    return user.is_superuser or has_permission(user, "pharmacy.dispense")


def _require_dispenser(user):
    if not can_dispense(user):
        raise PermissionDenied("You don't have permission to dispense medication.")


def products_for(item):
    """The medicines that may be handed over against an order: the ordered one,
    or — for an order naming an ingredient — the products this organisation
    recorded as containing that ingredient and nothing else (ProductIngredient;
    a combination product is not a fill for a single-ingredient order)."""
    from apps.dha_interop.models import NationalDrugIndex

    from .models import ProductIngredient

    drug = item.drug
    if drug.kind != NationalDrugIndex.KIND_INGREDIENT:
        return [drug]
    links = ProductIngredient.all_objects.filter(
        organization_id=item.organization_id, removed_at__isnull=True
    )
    containing = set(links.filter(ingredient=drug).values_list("product_id", flat=True))
    with_others = set(
        links.filter(product_id__in=containing)
        .exclude(ingredient=drug)
        .values_list("product_id", flat=True)
    )
    return list(
        NationalDrugIndex.objects.filter(pk__in=containing - with_others).order_by(
            "generic_name", "strength"
        )
    )


def _product(item, product_id):
    """The medicine to take from stock for this order (products_for)."""
    choices = products_for(item)
    if choices == [item.drug] and not product_id:
        return item.drug
    chosen = next((d for d in choices if str(d.pk) == str(product_id or "")), None)
    if chosen is None:
        if not choices:
            message = (
                f"{item.drug} is ordered as an ingredient and no product is recorded as "
                "containing it alone. Link the product to its ingredient under Pharmacy → "
                "Ingredients first."
            )
        else:
            message = "Choose the product to hand over: " + ", ".join(str(d) for d in choices)
        raise ValidationError({"product": message})
    return chosen


def previous(client_request_id):
    if not client_request_id:
        return []
    return list(
        DispenseRecord.objects.filter(client_request_id=client_request_id).order_by("dispensed_at")
    )


@transaction.atomic
def dispense(
    user,
    prescription_item,
    store,
    quantity,
    client_request_id="",
    clearance=None,
    allergy_override_reason="",
    product=None,
):
    """Take `quantity` units FEFO from `store` against the order. Returns the
    DispenseRecords (one per batch). Raises InsufficientStock, ValidationError.
    `product`: for an order naming an ingredient, the product handed over
    (products_for)."""
    from apps.care_pathway.medication_orders import dispensed_quantity, require_active

    _require_dispenser(user)
    client_request_id = str(client_request_id or "").strip()[:64]
    # Lock the order so two dispenses can't both pass the quantity check.
    item = type(prescription_item).objects.select_for_update().get(pk=prescription_item.pk)
    already = previous(client_request_id)
    if already:
        if any(r.prescription_item_id != item.pk for r in already):
            raise ValidationError(
                {"client_request_id": "This request id was already used for another order."}
            )
        return already
    require_active(item, "dispensed")
    from apps.care_pathway.interventions import require_allergy_reason, require_confirmed

    # A telephone / PRN order the prescriber has not confirmed (or declined)
    # is not dispensed, as it is not given (2026-11-13).
    require_confirmed(item)
    if not client_request_id:
        raise ValidationError({"client_request_id": "Required."})
    allergy_reason = ""
    if require_allergy_reason(item, allergy_override_reason):
        allergy_reason = allergy_override_reason.strip()[:400]
    if quantity < 1:
        raise ValidationError({"quantity_dispensed": "Dispense at least one unit."})
    if item.dispense_quantity is not None:
        remaining = item.dispense_quantity - dispensed_quantity(item)
        if quantity > remaining:
            raise ValidationError(
                {
                    "quantity_dispensed": (
                        f"The prescriber ordered {item.dispense_quantity} in total; "
                        f"{max(remaining, 0)} remain to dispense."
                    )
                }
            )
    drug = _product(item, product)
    movements = []
    consumed = dispense_fefo(
        store=store,
        drug=drug,
        quantity=quantity,
        user=user,
        organization=user.organization,
        movements=movements,
    )
    records = []
    for (batch, taken), movement in zip(consumed, movements, strict=True):
        record = DispenseRecord.objects.create(
            organization=user.organization,
            prescription_item=item,
            stock_item=batch,
            quantity_dispensed=taken,
            dispensed_by=user,
            client_request_id=client_request_id,
            allergy_override_reason=allergy_reason,
            dispensed_drug=drug if drug.pk != item.drug_id else None,
        )
        movement.dispense_record = record
        movement.save(update_fields=["dispense_record", "updated_at"])
        records.append(record)
    from apps.billing.order_payments import charge_dispense

    charge_dispense(user, item, records, clearance)
    return records


@transaction.atomic
def reverse(user, record, reason):
    """Reverse a dispense recorded in error: back into the same batch, its charge
    voided unless invoiced, the record kept with who, when and why."""
    from apps.sysadmin_audit.audit import write_entry
    from apps.sysadmin_audit.models import AuditLogEntry

    _require_dispenser(user)
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValidationError({"reason": "Say why this dispense is being reversed."})
    record = (
        DispenseRecord.objects.select_for_update(of=("self",))
        .select_related("prescription_item")
        .get(pk=record.pk)
    )
    if record.reversed_at:
        raise ValidationError({"detail": "This dispense has already been reversed."})
    if timezone.now() - record.dispensed_at > REVERSAL_WINDOW:
        raise ValidationError(
            {
                "detail": "A dispense can be reversed only within 24 hours. Record a stock "
                "adjustment with the reason instead."
            }
        )
    if record.prescription_item.controlled_drug and record.dispensed_by_id == user.pk:
        raise PermissionDenied(
            "A controlled drug's dispense is reversed by a second member of pharmacy staff, "
            "not the person who dispensed it."
        )
    if record.stock_item_id is None:
        raise ValidationError(
            {"detail": "This dispense has no batch recorded, so it can't go back into stock."}
        )
    batch = DrugStockItem.objects.select_for_update().get(pk=record.stock_item_id)
    batch.quantity_on_hand += record.quantity_dispensed
    batch.save(update_fields=["quantity_on_hand", "updated_at"])
    StockMovement.objects.create(
        organization_id=record.organization_id,
        stock_item=batch,
        movement_type="DISPENSE_REVERSAL",
        quantity=record.quantity_dispensed,
        moved_by=user,
        dispense_record=record,
    )
    record.reversed_at = timezone.now()
    record.reversed_by = user
    record.reversal_reason = reason
    record.save(update_fields=["reversed_at", "reversed_by", "reversal_reason", "updated_at"])
    charge_note = _void_charge(user, record, reason)
    write_entry(
        record,
        AuditLogEntry.ACTION_UPDATE,
        {"dispense_reversed": record.quantity_dispensed, "charge": charge_note},
    )
    return record


def _void_charge(user, record, reason):
    """Void the charge raised for this dispense, unless it is already invoiced
    (finance corrects an invoiced charge), as a cancelled lab order does. A
    self-pay order's charge belongs to the order, paid before dispensing, and is
    left for finance. Returns what happened, for the audit entry."""
    from apps.care_pathway.models import ChargeItem

    charge = ChargeItem.objects.filter(dispense_record=record, voided_at__isnull=True).first()
    if charge is None:
        return "none"
    if billed := charge.billed_as():
        return f"{billed} — finance to correct"
    charge.voided_at = timezone.now()
    charge.save(update_fields=["voided_at", "updated_at"])
    return "voided"
