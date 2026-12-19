"""
Receiving stock into a pharmacy store (goods received note).

One delivery is one `StockReceipt`. Each line adds to the store's batch of that
drug, or opens the batch, and writes a RECEIPT `StockMovement` pointing at the
receipt — so stock on hand is always explained by the ledger. All lines are
taken together or none are.

Refused rather than guessed:
- a batch already expired (it could never be dispensed: FEFO skips it);
- a batch number already at this store with a different expiry date (one
  batch has one expiry; a mismatch is a typing error or a different batch);
- the same drug and batch twice in one delivery.

Retrying with the same `client_request_id` returns the delivery already
recorded instead of receiving it twice.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from apps.dha_interop.models import NationalDrugIndex

from . import valuation
from .models import DrugStockItem, StockMovement, StockReceipt

MAX_LINES = 100


def receive_stock(*, store, user, organization, header, lines):
    """Record one delivery. Returns (receipt, created)."""
    request_id = header["client_request_id"]
    existing = StockReceipt.objects.filter(client_request_id=request_id).first()
    if existing is not None:
        return existing, False

    if not lines:
        raise ValidationError({"lines": "Add at least one line."})
    if len(lines) > MAX_LINES:
        raise ValidationError({"lines": f"At most {MAX_LINES} lines in one delivery."})

    from apps.care_pathway.facility_time import local_date

    today = local_date()
    if header["received_on"] > today:
        raise ValidationError({"received_on": "The delivery can't be received in the future."})

    errors = []
    seen = set()
    drugs = {
        d.pk: d for d in NationalDrugIndex.objects.filter(pk__in=[line["drug"] for line in lines])
    }
    packs = valuation.packs_for(drugs)
    for i, line in enumerate(lines):
        errors.extend(valuation.check_packs(line, packs.get(line["drug"]), i))
        problems = []
        if line["drug"] not in drugs:
            problems.append("Choose a medicine from the drug index.")
        elif drugs[line["drug"]].kind == NationalDrugIndex.KIND_INGREDIENT:
            # Stock is held as products: an ingredient code is what is ordered,
            # never what is on the shelf (audit 2026-12-19).
            problems.append(
                "This is an ingredient, not a product: receive the product (brand or "
                "pack) delivered."
            )
        if line["expiry_date"] < today:
            problems.append("This batch has already expired and can't be received.")
        key = (line["drug"], line["batch_number"].casefold())
        if key in seen:
            problems.append("The same medicine and batch is on another line; combine them.")
        seen.add(key)
        errors.extend(f"Line {i + 1}: {problem}" for problem in problems)
    if errors:
        raise ValidationError({"lines": errors})

    try:
        with transaction.atomic():
            receipt = StockReceipt.objects.create(
                organization=organization,
                store=store,
                supplier=header["supplier"],
                reference=header["reference"],
                received_on=header["received_on"],
                note=header.get("note", ""),
                received_by=user,
                client_request_id=request_id,
            )
            for i, line in enumerate(lines):
                _receive_line(receipt, drugs[line["drug"]], line, i, user, organization)
    except IntegrityError:
        # A concurrent retry of the same submission won the race.
        existing = StockReceipt.objects.filter(client_request_id=request_id).first()
        if existing is None:
            raise
        return existing, False
    return receipt, True


def _receive_line(receipt, drug, line, index, user, organization):
    batch = (
        DrugStockItem.objects.select_for_update()
        .filter(store=receipt.store, drug=drug, batch_number__iexact=line["batch_number"])
        .first()
    )
    if batch is None:
        batch = DrugStockItem.objects.create(
            organization=organization,
            store=receipt.store,
            drug=drug,
            batch_number=line["batch_number"],
            expiry_date=line["expiry_date"],
            quantity_on_hand=0,
        )
    else:
        if batch.expiry_date != line["expiry_date"]:
            raise ValidationError(
                {
                    "lines": [
                        f"Line {index + 1}: batch {batch.batch_number} is already in this store "
                        f"with expiry {batch.expiry_date:%d %b %Y}. Check the expiry date or the "
                        "batch number."
                    ]
                }
            )
    valuation.add_cost(batch, line["quantity"], line.get("unit_cost"))
    batch.quantity_on_hand += line["quantity"]
    batch.save(update_fields=["quantity_on_hand", "updated_at"])
    StockMovement.objects.create(
        organization=organization,
        stock_item=batch,
        movement_type="RECEIPT",
        quantity=line["quantity"],
        moved_by=user,
        receipt=receipt,
        unit_cost=line.get("unit_cost"),
        packs=line.get("packs"),
    )
