"""
Stock-takes: a physical count of one store, applied as stock count corrections.

- **Start** a stock-take for a store; only one is open per store at a time.
- **Count** a batch: the counter enters what is on the shelf. The system's stock
  on hand at that moment is stored beside it as `expected`, so a dose dispensed
  after the batch was counted stays dispensed when the difference is applied.
  A batch can be recounted while the stock-take is open (the line is replaced).
- **Finalise:** each counted batch whose count differs becomes one stock count
  correction (apps.pharmacy.adjustments, reason COUNT_CORRECTION), linked to the
  stock-take, with its quantity = counted − expected. All or none: if any would
  take a batch below zero (it was dispensed from after counting), nothing is
  applied and that batch is named, to be recounted. Batches not counted are left
  as they are and listed in the result. Finalising twice applies nothing twice:
  each correction's request id is derived from its line.
- **Cancel** with a reason; nothing is applied. Nothing is ever deleted.
"""

import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .adjustments import adjust_stock
from .models import DrugStockItem, StockTake, StockTakeLine


def _require_open(stock_take):
    if stock_take.status != StockTake.STATUS_OPEN:
        raise ValidationError(
            {"detail": f"This stock-take is {stock_take.get_status_display().lower()}."}
        )


def start(*, store, user, organization, note=""):
    """Start a stock-take for `store`. Returns (stock_take, created): an open one
    is returned instead of starting a second."""
    existing = StockTake.objects.filter(store=store, status=StockTake.STATUS_OPEN).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            return (
                StockTake.objects.create(
                    organization=organization, store=store, note=note, started_by=user
                ),
                True,
            )
    except IntegrityError:
        return StockTake.objects.get(store=store, status=StockTake.STATUS_OPEN), False


@transaction.atomic
def count(*, stock_take, stock_item, counted, user, note=""):
    """Record (or replace) the count of one batch."""
    stock_take = StockTake.objects.select_for_update().get(pk=stock_take.pk)
    _require_open(stock_take)
    from .controlled import stocktake_awaiting_check

    # The Org Admin approves the differences they were shown, not a later recount.
    if stocktake_awaiting_check(stock_take):
        raise ValidationError(
            {
                "stock_take": "The corrections are waiting for an Org Admin. Recount after their decision."
            }
        )
    if stock_item.store_id != stock_take.store_id:
        raise ValidationError({"stock_item": "That batch is held in another store."})
    batch = DrugStockItem.objects.get(pk=stock_item.pk)
    line, _ = StockTakeLine.objects.update_or_create(
        stock_take=stock_take,
        stock_item=batch,
        defaults={
            "organization": stock_take.organization,
            "expected": batch.quantity_on_hand,
            "counted": counted,
            "note": note,
            "counted_by": user,
            "counted_at": timezone.now(),
        },
    )
    return line


def _request_id(line):
    # Stable per line: finalising again finds the correction already recorded.
    return uuid.uuid5(uuid.NAMESPACE_URL, f"citramac:stock-take-line:{line.pk}")


@transaction.atomic
def finalise(*, stock_take, user):
    """Apply every counted difference. Returns {applied, unchanged, not_counted}."""
    stock_take = StockTake.objects.select_for_update().get(pk=stock_take.pk)
    _require_open(stock_take)
    lines = list(stock_take.lines.select_related("stock_item__drug"))
    if not lines:
        raise ValidationError({"detail": "Count at least one batch before finalising."})
    applied, unchanged, errors = [], [], []
    for line in lines:
        if line.difference == 0:
            unchanged.append(line)
            continue
        try:
            adjust_stock(
                stock_item=line.stock_item,
                user=user,
                organization=stock_take.organization,
                values={
                    "reason": "COUNT_CORRECTION",
                    "quantity": line.difference,
                    "note": (
                        f"Stock-take of {stock_take.started_at:%d %b %Y}: counted "
                        f"{line.counted}, expected {line.expected}."
                        + (f" {line.note}" if line.note else "")
                    ),
                    "receipt": None,
                    "stock_take": stock_take,
                    "client_request_id": _request_id(line),
                },
            )
        except ValidationError:
            errors.append(
                f"{line.stock_item.drug} batch {line.stock_item.batch_number}: stock was "
                f"dispensed or moved after it was counted, and the count ({line.counted}) "
                "would now take it below zero. Recount this batch."
            )
            continue
        applied.append(line)
    if errors:
        # Roll back every correction made above: all or none.
        transaction.set_rollback(True)
        raise ValidationError({"lines": errors})
    counted_ids = {line.stock_item_id for line in lines}
    not_counted = list(
        DrugStockItem.objects.filter(store=stock_take.store, quantity_on_hand__gt=0)
        .exclude(pk__in=counted_ids)
        .select_related("drug")
    )
    stock_take.status = StockTake.STATUS_FINALISED
    stock_take.closed_by = user
    stock_take.closed_at = timezone.now()
    stock_take.save(update_fields=["status", "closed_by", "closed_at", "updated_at"])
    return {"applied": applied, "unchanged": unchanged, "not_counted": not_counted}


@transaction.atomic
def cancel(*, stock_take, user, reason):
    stock_take = StockTake.objects.select_for_update().get(pk=stock_take.pk)
    _require_open(stock_take)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why the stock-take is being cancelled."})
    stock_take.status = StockTake.STATUS_CANCELLED
    stock_take.closed_by = user
    stock_take.closed_at = timezone.now()
    stock_take.cancel_reason = reason[:255]
    stock_take.save(
        update_fields=["status", "closed_by", "closed_at", "cancel_reason", "updated_at"]
    )
    return stock_take
