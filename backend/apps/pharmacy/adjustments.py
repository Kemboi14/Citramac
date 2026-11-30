"""
Stock adjustments and returns to a supplier.

Both change stock on hand only by writing a StockMovement (ADJUSTMENT or
RETURN), so the ledger still explains every unit. Both are append-only: a
mistake is corrected by another adjustment, never by editing one.

An adjustment is one batch, a reason and a signed quantity. The reason fixes
the direction:
- a stock count correction or a delivery entered wrongly may add or take away;
- damaged, lost or stolen, and expired-and-destroyed only take away;
- expired-and-destroyed only for a batch that has expired;
- a delivery entered wrongly names that delivery, which must have brought this
  batch in.

A return is one or more batches of one store sent back to a supplier under
their return or credit note. All lines are taken or none.

Stock never goes below zero: each batch is locked and checked before it is
changed. Retrying with the same `client_request_id` returns what was recorded.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from .models import DrugStockItem, StockAdjustment, StockMovement, SupplierReturn

MAX_RETURN_LINES = 100

TWO_WAY_REASONS = {"COUNT_CORRECTION", "RECEIPT_ERROR"}


def _today():
    from apps.care_pathway.facility_time import local_date

    return local_date()


def adjust_stock(*, stock_item, user, organization, values):
    """Record one adjustment. Returns (adjustment, created)."""
    request_id = values["client_request_id"]
    existing = StockAdjustment.objects.filter(client_request_id=request_id).first()
    if existing is not None:
        return existing, False

    reason = values["reason"]
    quantity = values["quantity"]
    receipt = values.get("receipt")
    if quantity == 0:
        raise ValidationError({"quantity": "Enter how many units to add or take away."})
    if quantity > 0 and reason not in TWO_WAY_REASONS:
        raise ValidationError(
            {"quantity": "This reason only takes stock away; enter a negative quantity."}
        )
    if reason == "EXPIRED_DESTROYED" and stock_item.expiry_date >= _today():
        raise ValidationError(
            {"reason": "This batch has not expired. Use another reason, or a return."}
        )
    if reason == "RECEIPT_ERROR":
        if receipt is None:
            raise ValidationError({"receipt": "Choose the delivery that was entered wrongly."})
        if not receipt.lines.filter(stock_item=stock_item).exists():
            raise ValidationError({"receipt": "That delivery did not bring in this batch."})
    elif receipt is not None:
        raise ValidationError({"receipt": "A delivery is named only for a delivery error."})

    try:
        with transaction.atomic():
            batch = DrugStockItem.objects.select_for_update().get(pk=stock_item.pk)
            if batch.quantity_on_hand + quantity < 0:
                raise ValidationError(
                    {
                        "quantity": f"Only {batch.quantity_on_hand} on hand in batch "
                        f"{batch.batch_number}; stock can't go below zero."
                    }
                )
            adjustment = StockAdjustment.objects.create(
                organization=organization,
                stock_item=batch,
                reason=reason,
                quantity=quantity,
                note=values["note"],
                receipt=receipt,
                stock_take=values.get("stock_take"),
                recorded_by=user,
                client_request_id=request_id,
            )
            batch.quantity_on_hand += quantity
            batch.save(update_fields=["quantity_on_hand", "updated_at"])
            StockMovement.objects.create(
                organization=organization,
                stock_item=batch,
                movement_type="ADJUSTMENT",
                quantity=quantity,
                moved_by=user,
                adjustment=adjustment,
            )
    except IntegrityError:
        existing = StockAdjustment.objects.filter(client_request_id=request_id).first()
        if existing is None:
            raise
        return existing, False
    return adjustment, True


def return_to_supplier(*, store, user, organization, header, lines):
    """Record one return. Returns (supplier_return, created)."""
    request_id = header["client_request_id"]
    existing = SupplierReturn.objects.filter(client_request_id=request_id).first()
    if existing is not None:
        return existing, False

    if not lines:
        raise ValidationError({"lines": "Add at least one line."})
    if len(lines) > MAX_RETURN_LINES:
        raise ValidationError({"lines": f"At most {MAX_RETURN_LINES} lines in one return."})
    if header["returned_on"] > _today():
        raise ValidationError({"returned_on": "The return can't be dated in the future."})
    if header["reason"] == "OTHER" and not header.get("note", "").strip():
        raise ValidationError({"note": "Say why the stock is going back."})
    receipt = header.get("receipt")
    if receipt is not None and receipt.store_id != store.pk:
        raise ValidationError({"receipt": "That delivery was received into another store."})

    errors = []
    seen = set()
    for i, line in enumerate(lines):
        batch = line["stock_item"]
        if batch.store_id != store.pk:
            errors.append(f"Line {i + 1}: that batch is held in another store.")
        if batch.pk in seen:
            errors.append(f"Line {i + 1}: the same batch is on another line; combine them.")
        seen.add(batch.pk)
    if errors:
        raise ValidationError({"lines": errors})

    try:
        with transaction.atomic():
            locked = {
                b.pk: b
                for b in DrugStockItem.objects.select_for_update()
                .select_related("drug")
                .filter(pk__in=list(seen))
            }
            short = [
                f"Line {i + 1}: only {locked[line['stock_item'].pk].quantity_on_hand} on hand "
                f"in batch {locked[line['stock_item'].pk].batch_number}."
                for i, line in enumerate(lines)
                if line["quantity"] > locked[line["stock_item"].pk].quantity_on_hand
            ]
            if short:
                raise ValidationError({"lines": short})
            supplier_return = SupplierReturn.objects.create(
                organization=organization,
                store=store,
                supplier=header["supplier"],
                reference=header["reference"],
                returned_on=header["returned_on"],
                reason=header["reason"],
                note=header.get("note", ""),
                receipt=receipt,
                returned_by=user,
                client_request_id=request_id,
            )
            for line in lines:
                batch = locked[line["stock_item"].pk]
                batch.quantity_on_hand -= line["quantity"]
                batch.save(update_fields=["quantity_on_hand", "updated_at"])
                StockMovement.objects.create(
                    organization=organization,
                    stock_item=batch,
                    movement_type="RETURN",
                    quantity=-line["quantity"],
                    moved_by=user,
                    supplier_return=supplier_return,
                )
    except IntegrityError:
        existing = SupplierReturn.objects.filter(client_request_id=request_id).first()
        if existing is None:
            raise
        return existing, False
    return supplier_return, True
