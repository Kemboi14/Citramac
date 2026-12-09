"""
Low stock and expiry: what a store is short of or about to lose, and the alert
that tells pharmacy staff.

- A **minimum level** (StockLevel) is set per medicine per store by the
  pharmacist or the Org Admin. A medicine whose in-date stock is at or below it
  is **low**. Expired batches don't count: they can't be dispensed (fefo).
- A batch with stock that expires within EXPIRY_ALERT_DAYS is **expiring**; one
  already past its date with stock left is **expired** (to return or destroy).
- Once a day each store with something to report sends one alert to the
  pharmacy staff who can open its branch and the Org Admins: in-app, by email and
  by SMS (owner, 2026-12-04: reminders go by all three). The alert names only
  medicines and counts, never a client. The same list is sent once: it goes
  again only when what is on it changes.

While a stock-take is open the count is blind (stocktake.py), so on-hand
figures and the low list are withheld and no alert is sent until it closes.

Inventory, not patient data: no FHIR resource. Owner decision 2026-12-09.
"""

import hashlib
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import DrugStockItem, StockLevel, StockTake, Store

LINK = "/clinical/pharmacy/stock"
EXPIRY_ALERT_DAYS = 90
EXPIRY_SOON_DAYS = 30


def _today():
    from apps.care_pathway.facility_time import local_date

    return local_date()


def in_date_on_hand(store, today=None):
    """{drug_id: units} of in-date stock in the store."""
    today = today or _today()
    rows = (
        DrugStockItem.all_objects.filter(store=store, expiry_date__gte=today)
        .values("drug_id")
        .annotate(total=Sum("quantity_on_hand"))
    )
    return {r["drug_id"]: r["total"] or 0 for r in rows}


def summary(store, today=None):
    """Levels, low stock, and batches expiring or expired, for one store."""
    today = today or _today()
    counting = StockTake.all_objects.filter(store=store, status=StockTake.STATUS_OPEN).exists()
    on_hand = in_date_on_hand(store, today)
    levels = list(StockLevel.all_objects.filter(store=store).select_related("drug", "set_by"))
    level_rows = [
        {
            "drug": lv.drug_id,
            "drug_label": str(lv.drug),
            "minimum": lv.minimum,
            "on_hand": None if counting else on_hand.get(lv.drug_id, 0),
            "low": not counting and on_hand.get(lv.drug_id, 0) <= lv.minimum,
            "set_by": (lv.set_by.get_full_name() or lv.set_by.email) if lv.set_by_id else "",
            "set_at": lv.set_at,
        }
        for lv in sorted(levels, key=lambda lv: str(lv.drug))
    ]
    batches = (
        DrugStockItem.all_objects.filter(
            store=store,
            quantity_on_hand__gt=0,
            expiry_date__lte=today + timedelta(days=EXPIRY_ALERT_DAYS),
        )
        .select_related("drug")
        .order_by("expiry_date")
    )
    expiring, expired = [], []
    for b in batches:
        row = {
            "id": str(b.pk),
            "drug_label": str(b.drug),
            "batch_number": b.batch_number,
            "expiry_date": b.expiry_date,
            "quantity_on_hand": None if counting else b.quantity_on_hand,
            "days_left": (b.expiry_date - today).days,
        }
        (expired if b.expiry_date < today else expiring).append(row)
    return {
        "levels": level_rows,
        "low": [r for r in level_rows if r["low"]],
        "expiring": expiring,
        "expired": expired,
        "expiry_alert_days": EXPIRY_ALERT_DAYS,
        "counting": counting,
    }


@transaction.atomic
def set_level(user, store, drug, minimum):
    """Set (or change) a medicine's minimum level in a store."""
    try:
        minimum = int(minimum)
    except (TypeError, ValueError):
        minimum = -1
    if minimum < 0:
        raise ValidationError({"minimum": "The minimum is a whole number, 0 or more."})
    level, created = StockLevel.objects.select_for_update().get_or_create(
        store=store,
        drug=drug,
        defaults={"organization_id": store.organization_id, "minimum": minimum, "set_by": user},
    )
    if not created:
        level.minimum = minimum
        level.set_by = user
        level.set_at = timezone.now()
        level.save(update_fields=["minimum", "set_by", "set_at", "updated_at"])
    return level


def _recipients(store):
    from apps.accounts.access import users_with_permission, visible_branch_ids
    from apps.notifications.dispatch import org_admins

    people = {u.pk: u for u in org_admins(store.organization_id)}
    for user in users_with_permission(["pharmacy.dispense"], store.organization_id):
        visible = visible_branch_ids(user)
        if store.branch_id is None or visible is None or str(store.branch_id) in visible:
            people.setdefault(user.pk, user)
    return list(people.values())


def _lines(found):
    lines = []
    if found["low"]:
        lines.append(
            f"{len(found['low'])} at or below minimum: "
            + ", ".join(f"{r['drug_label']} ({r['on_hand']} left)" for r in found["low"][:5])
        )
    soon = [b for b in found["expiring"] if b["days_left"] <= EXPIRY_SOON_DAYS]
    later = [b for b in found["expiring"] if b["days_left"] > EXPIRY_SOON_DAYS]
    if found["expired"]:
        lines.append(f"{len(found['expired'])} expired batch(es) still on hand")
    if soon:
        lines.append(f"{len(soon)} batch(es) expire within {EXPIRY_SOON_DAYS} days")
    if later:
        lines.append(f"{len(later)} batch(es) expire within {EXPIRY_ALERT_DAYS} days")
    return lines


def alert_store(store, today=None):
    """Send one store's alert if there is anything to report and it changed
    since the last one. Returns the number of in-app notices created."""
    from apps.notifications.dispatch import EmailContent, notify
    from apps.notifications.models import Notification

    found = summary(store, today)
    lines = _lines(found)
    if not lines or found["counting"]:
        return 0
    # The same list is not sent twice: the key changes only when the list does.
    fingerprint = hashlib.sha256(
        repr(
            (
                sorted((r["drug"], r["on_hand"]) for r in found["low"]),
                sorted(b["id"] for b in found["expiring"] + found["expired"]),
            )
        ).encode()
    ).hexdigest()[:16]
    title = f"Stock to act on — {store.name}"
    url = f"{settings.FRONTEND_URL.rstrip('/')}{LINK}"
    body = "; ".join(lines) + "."
    critical = bool(found["expired"] or any(r["on_hand"] == 0 for r in found["low"]))
    return notify(
        _recipients(store),
        category=Notification.CATEGORY_SYSTEM,
        title=title,
        body=body,
        dedupe_key=f"pharmacy-stock:{store.pk}:{fingerprint}",
        organization_id=store.organization_id,
        link=LINK,
        severity=Notification.SEVERITY_WARNING if not critical else Notification.SEVERITY_CRITICAL,
        email=EmailContent(
            subject=f"CITRAMAC: {title}",
            body_text=f"{body}\n\n{url}",
            context={
                "heading": title,
                "paragraphs": lines,
                "action_label": "Open the stock",
                "action_url": url,
            },
        ),
        sms_text=f"CITRAMAC: {store.name}: " + "; ".join(lines)[:120],
        module="Pharmacy",
    )


def alert_all(today=None):
    """Every store of every organisation (beat task, platform context)."""
    return sum(alert_store(store, today) for store in Store.all_objects.all())
