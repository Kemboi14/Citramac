"""
Stock transfers between two stores of the organisation.

One transfer moves one or more batches from one store to another, recorded in
one step (sent and received together). Each line takes the quantity from the
source batch (a TRANSFER_OUT movement) and adds it to the same drug, batch
number and expiry at the destination store, opening that batch if it isn't
there (a TRANSFER_IN movement). So stock on hand at both stores is explained by
the ledger. All lines are taken or none.

Refused rather than guessed:
- the same store at both ends;
- a batch from another store, or the same batch on two lines;
- an expired batch (it is returned to the supplier or destroyed, not moved);
- more than is on hand (each source batch is locked and checked first);
- a destination batch with the same number and a different expiry.

Retrying with the same `client_request_id` returns the transfer already
recorded. A transfer is never edited; a wrong one is undone by a transfer back.
Both stores are looked up through the caller's branch-scoped queryset, so a
user can only move stock between stores they can open.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from . import requests, valuation
from .models import DrugStockItem, StockMovement, StockTransfer

MAX_TRANSFER_LINES = 100


def _today():
    from apps.care_pathway.facility_time import local_date

    return local_date()


def transfer_stock(*, from_store, to_store, user, organization, header, lines):
    """Record one transfer. Returns (transfer, created)."""
    request_id = header["client_request_id"]
    existing = StockTransfer.objects.filter(client_request_id=request_id).first()
    if existing is not None:
        return existing, False

    if from_store.pk == to_store.pk:
        raise ValidationError({"to_store": "Choose a different store to transfer to."})
    if not lines:
        raise ValidationError({"lines": "Add at least one line."})
    if len(lines) > MAX_TRANSFER_LINES:
        raise ValidationError({"lines": f"At most {MAX_TRANSFER_LINES} lines in one transfer."})
    today = _today()
    if header["transferred_on"] > today:
        raise ValidationError({"transferred_on": "The transfer can't be dated in the future."})

    errors = []
    seen = set()
    for i, line in enumerate(lines):
        batch = line["stock_item"]
        if batch.store_id != from_store.pk:
            errors.append(f"Line {i + 1}: that batch is held in another store.")
        if batch.expiry_date < today:
            errors.append(
                f"Line {i + 1}: batch {batch.batch_number} has expired; return it to the "
                "supplier or record it as destroyed instead."
            )
        if batch.pk in seen:
            errors.append(f"Line {i + 1}: the same batch is on another line; combine them.")
        seen.add(batch.pk)
    if errors:
        raise ValidationError({"lines": errors})

    try:
        with transaction.atomic():
            sources = {
                b.pk: b
                for b in DrugStockItem.objects.select_for_update()
                .select_related("drug")
                .filter(pk__in=list(seen))
            }
            short = [
                f"Line {i + 1}: only {sources[line['stock_item'].pk].quantity_on_hand} on hand "
                f"in batch {sources[line['stock_item'].pk].batch_number}."
                for i, line in enumerate(lines)
                if line["quantity"] > sources[line["stock_item"].pk].quantity_on_hand
            ]
            if short:
                raise ValidationError({"lines": short})
            stock_request = header.get("stock_request")
            if stock_request is not None:
                requests.issue(stock_request, lines, to_store, from_store)
            transfer = StockTransfer.objects.create(
                organization=organization,
                from_store=from_store,
                to_store=to_store,
                transferred_on=header["transferred_on"],
                note=header.get("note", ""),
                transferred_by=user,
                client_request_id=request_id,
                stock_request=stock_request,
            )
            for i, line in enumerate(lines):
                _move_line(transfer, sources[line["stock_item"].pk], line["quantity"], i, user)
    except IntegrityError:
        existing = StockTransfer.objects.filter(client_request_id=request_id).first()
        if existing is None:
            raise
        return existing, False
    return transfer, True


def _move_line(transfer, source, quantity, index, user):
    organization = transfer.organization
    target = (
        DrugStockItem.objects.select_for_update()
        .filter(
            store=transfer.to_store,
            drug=source.drug,
            batch_number__iexact=source.batch_number,
        )
        .first()
    )
    if target is None:
        target = DrugStockItem.objects.create(
            organization=organization,
            store=transfer.to_store,
            drug=source.drug,
            batch_number=source.batch_number,
            expiry_date=source.expiry_date,
            quantity_on_hand=0,
        )
    elif target.expiry_date != source.expiry_date:
        raise ValidationError(
            {
                "lines": [
                    f"Line {index + 1}: batch {target.batch_number} is already in "
                    f"{transfer.to_store.name} with expiry {target.expiry_date:%d %b %Y}, not "
                    f"{source.expiry_date:%d %b %Y}. Check the batch before moving it."
                ]
            }
        )
    # The destination batch takes the source's cost, averaged with its own.
    valuation.add_cost(target, quantity, source.unit_cost)
    source.quantity_on_hand -= quantity
    source.save(update_fields=["quantity_on_hand", "updated_at"])
    target.quantity_on_hand += quantity
    target.save(update_fields=["quantity_on_hand", "updated_at"])
    StockMovement.objects.create(
        organization=organization,
        stock_item=source,
        movement_type="TRANSFER_OUT",
        quantity=-quantity,
        moved_by=user,
        transfer=transfer,
    )
    StockMovement.objects.create(
        organization=organization,
        stock_item=target,
        movement_type="TRANSFER_IN",
        quantity=quantity,
        moved_by=user,
        transfer=transfer,
    )
