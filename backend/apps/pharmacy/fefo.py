from django.db import transaction

from .models import DrugStockItem, StockMovement


class InsufficientStock(Exception):
    pass


@transaction.atomic
def dispense_fefo(store, drug, quantity, user, organization, movements=None):
    """
    First-Expired, First-Out batch selection — docs/07-CLINICAL-MODULES-SPEC.md §7.6.
    Consumes stock from the earliest-expiring batches with quantity_on_hand > 0
    until `quantity` is satisfied, logging a StockMovement per batch touched.
    Returns the list of (DrugStockItem, quantity_taken) tuples consumed. When
    `movements` is a list, each StockMovement written is appended to it (in the
    same order), so the caller can link it to the dispense it records.
    """
    from apps.care_pathway.facility_time import local_date

    remaining = quantity
    consumed = []
    # An expired batch is never dispensed: it stays on hand (for return or
    # destruction) but FEFO skips it. A batch expiring today is still usable.
    batches = (
        DrugStockItem.objects.select_for_update()
        .filter(store=store, drug=drug, quantity_on_hand__gt=0, expiry_date__gte=local_date())
        .order_by("expiry_date")
    )
    for batch in batches:
        if remaining <= 0:
            break
        take = min(remaining, batch.quantity_on_hand)
        batch.quantity_on_hand -= take
        batch.save(update_fields=["quantity_on_hand", "updated_at"])
        movement = StockMovement.objects.create(
            organization=organization,
            stock_item=batch,
            movement_type="DISPENSE",
            quantity=-take,
            moved_by=user,
        )
        if movements is not None:
            movements.append(movement)
        consumed.append((batch, take))
        remaining -= take

    if remaining > 0:
        available = quantity - remaining
        raise InsufficientStock(
            f"Only {available} of {quantity} requested units are available for this drug "
            f"across all in-date batches at {store}."
        )
    return consumed
