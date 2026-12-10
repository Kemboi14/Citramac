"""
Pack sizes, unit cost and stock value.

- A medicine's **pack** (MedicinePack): the unit stock is counted in and how many
  come in a pack. A delivery line may give `packs`; its quantity must then be
  packs x pack size, so stock on hand stays in base units.
- A receipt line may give a **cost per unit** (KES). A batch's cost is the
  weighted average of what was received into it with a cost; a transfer carries
  the source batch's cost to the destination batch the same way.
- **Stock value** per store (on hand x unit cost) is for finance and the Org
  Admin. Batches with no cost are counted and listed, never valued as zero.

Owner decision 2026-12-09. Inventory, not patient data: no FHIR resource.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import DrugStockItem, MedicinePack

FOUR_PLACES = Decimal("0.0001")


def packs_for(drug_ids):
    """{drug_id: MedicinePack} for the request's organisation."""
    return {p.drug_id: p for p in MedicinePack.objects.filter(drug_id__in=list(drug_ids))}


def check_packs(line, pack, index):
    """A line given in packs: its quantity is packs x the pack size."""
    if not line.get("packs"):
        return []
    if pack is None:
        return [f"Line {index + 1}: set this medicine's pack size before receiving it in packs."]
    if line["quantity"] != line["packs"] * pack.pack_size:
        return [
            f"Line {index + 1}: {line['packs']} pack(s) of {pack.pack_size} is "
            f"{line['packs'] * pack.pack_size}, not {line['quantity']}."
        ]
    return []


def add_cost(batch, quantity, unit_cost):
    """Fold `quantity` units at `unit_cost` into the batch's weighted cost. Call
    before the quantity is added. A batch with stock but no cost takes the new
    cost: the old units' cost is unknown, so no average can be made."""
    if unit_cost is None:
        return
    held = batch.quantity_on_hand
    if batch.unit_cost is None or held <= 0:
        batch.unit_cost = Decimal(unit_cost)
    else:
        total = batch.unit_cost * held + Decimal(unit_cost) * quantity
        batch.unit_cost = (total / (held + quantity)).quantize(FOUR_PLACES)
    batch.save(update_fields=["unit_cost", "updated_at"])


@transaction.atomic
def set_pack(user, drug, base_unit, pack_size):
    if base_unit not in dict(MedicinePack.BASE_UNIT_CHOICES):
        raise ValidationError({"base_unit": "Choose the unit stock is counted in."})
    try:
        pack_size = int(pack_size)
    except (TypeError, ValueError):
        pack_size = 0
    if not 1 <= pack_size <= 100_000:
        raise ValidationError({"pack_size": "A pack holds a whole number of units, 1 or more."})
    pack, _ = MedicinePack.objects.select_for_update().update_or_create(
        organization_id=user.organization_id,
        drug=drug,
        defaults={
            "base_unit": base_unit,
            "pack_size": pack_size,
            "set_by": user,
            "set_at": timezone.now(),
        },
    )
    return pack


def require_valuation_access(user):
    from apps.accounts.access import has_permission
    from apps.accounts.permissions import _has_org_admin_role

    if user.is_superuser or has_permission(user, "finance.manage") or _has_org_admin_role(user):
        return
    raise PermissionDenied("Stock value is for finance staff and the Org Admin.")


def store_value(store):
    """Each batch with stock, its cost and value; the costed total; what has no cost."""
    batches = (
        DrugStockItem.objects.filter(store=store, quantity_on_hand__gt=0)
        .select_related("drug")
        .order_by("drug__generic_name", "expiry_date")
    )
    rows, total, uncosted = [], Decimal(0), 0
    for b in batches:
        value = (
            (b.unit_cost * b.quantity_on_hand).quantize(Decimal("0.01"))
            if b.unit_cost is not None
            else None
        )
        if value is None:
            uncosted += 1
        else:
            total += value
        rows.append(
            {
                "id": str(b.pk),
                "drug_label": str(b.drug),
                "batch_number": b.batch_number,
                "expiry_date": b.expiry_date,
                "quantity_on_hand": b.quantity_on_hand,
                "unit_cost": b.unit_cost,
                "value": value,
            }
        )
    return {"rows": rows, "total": total, "uncosted": uncosted, "currency": "KES"}
