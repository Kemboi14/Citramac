"""
Controlled medicines: the facility's own list, a second person on every stock
change, the Org Admin on stock-take corrections, and a running register.

- **Marked per medicine** (ControlledMedicine) by the pharmacist or the Org
  Admin. Kenya Core has no controlled-drug schedule, so this is the facility's
  list (VERIFY each against the national schedule). Every order for a marked
  medicine is a controlled-drug order (care_pathway.interventions.place_order),
  so the MAR witness and the two-person dispense reversal follow from it.
- **Second-person check.** A delivery, adjustment, return or transfer with a
  controlled medicine on it is held (ControlledStockCheck) and nothing moves.
  Another member of pharmacy staff confirms it, which runs the same service with
  the same payload as the person who asked, so every usual check is made then;
  or declines it with a reason. Stock-take corrections that touch a controlled
  medicine are confirmed by an Org Admin. Never by the person who asked.
- **Register** per medicine per store: every movement in order with the running
  balance, who moved it and who checked it. A dispense names the client, so the
  register is read on screen or as a PDF only, and every opening is audited.

Owner decisions 2026-12-09. Inventory, not patient data: no FHIR resource.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import ControlledMedicine, ControlledStockCheck, StockTake

LINK = "/clinical/pharmacy/controlled"
K = ControlledStockCheck


def controlled_ids(organization_id):
    """Drug-index codes the organisation marked controlled."""
    return set(
        ControlledMedicine.all_objects.filter(
            organization_id=organization_id, removed_at__isnull=True
        ).values_list("drug_id", flat=True)
    )


def _name(user):
    return (user.get_full_name() or user.email) if user else ""


# --- marking ---------------------------------------------------------------


@transaction.atomic
def mark(user, drug, note=""):
    if drug.pk in controlled_ids(user.organization_id):
        raise ValidationError({"drug": f"{drug} is already marked controlled."})
    return ControlledMedicine.objects.create(
        organization_id=user.organization_id, drug=drug, note=note.strip(), marked_by=user
    )


@transaction.atomic
def unmark(user, marked, reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why this medicine is no longer controlled."})
    marked = ControlledMedicine.objects.select_for_update().get(pk=marked.pk)
    if marked.removed_at:
        raise ValidationError({"detail": "This mark was already removed."})
    marked.removed_at, marked.removed_by, marked.removed_reason = timezone.now(), user, reason
    marked.save(update_fields=["removed_at", "removed_by", "removed_reason", "updated_at"])
    return marked


# --- running a stock change (now, or once confirmed) -----------------------


def _validated(kind, raw):
    from . import serializers as s
    from .views import _flat_line_errors

    serializer = {
        K.KIND_RECEIPT: s.StockReceiptInSerializer,
        K.KIND_ADJUSTMENT: s.StockAdjustmentInSerializer,
        K.KIND_RETURN: s.SupplierReturnInSerializer,
        K.KIND_TRANSFER: s.StockTransferInSerializer,
    }[kind](data=raw)
    if not serializer.is_valid():
        raise ValidationError(_flat_line_errors(serializer.errors))
    return dict(serializer.validated_data)


def run(kind, raw, user):
    """Make the change. Returns (object, created)."""
    from . import stocktake
    from .adjustments import adjust_stock, return_to_supplier
    from .receiving import receive_stock
    from .transfers import transfer_stock

    if kind == K.KIND_STOCKTAKE:
        take = StockTake.objects.get(pk=raw["stock_take"])
        return take, stocktake.finalise(stock_take=take, user=user)
    values = _validated(kind, raw)
    org = user.organization
    if kind == K.KIND_RECEIPT:
        store, lines = values.pop("store"), values.pop("lines")
        return receive_stock(store=store, user=user, organization=org, header=values, lines=lines)
    if kind == K.KIND_ADJUSTMENT:
        item = values.pop("stock_item")
        return adjust_stock(stock_item=item, user=user, organization=org, values=values)
    if kind == K.KIND_RETURN:
        store, lines = values.pop("store"), values.pop("lines")
        return return_to_supplier(
            store=store, user=user, organization=org, header=values, lines=lines
        )
    from_store, to_store = values.pop("from_store"), values.pop("to_store")
    lines = values.pop("lines")
    return transfer_stock(
        from_store=from_store,
        to_store=to_store,
        user=user,
        organization=org,
        header=values,
        lines=lines,
    )


def _store_and_lines(kind, values):
    """(store, [(drug_id, drug label, batch, quantity)]) of a validated change."""
    from apps.dha_interop.models import NationalDrugIndex

    if kind == K.KIND_RECEIPT:
        names = {
            d.pk: str(d)
            for d in NationalDrugIndex.objects.filter(pk__in=[ln["drug"] for ln in values["lines"]])
        }
        return values["store"], [
            (ln["drug"], names.get(ln["drug"], ln["drug"]), ln["batch_number"], ln["quantity"])
            for ln in values["lines"]
        ]
    if kind == K.KIND_ADJUSTMENT:
        item = values["stock_item"]
        return item.store, [(item.drug_id, str(item.drug), item.batch_number, values["quantity"])]
    store = values["store"] if kind == K.KIND_RETURN else values["from_store"]
    return store, [
        (
            ln["stock_item"].drug_id,
            str(ln["stock_item"].drug),
            ln["stock_item"].batch_number,
            ln["quantity"],
        )
        for ln in values["lines"]
    ]


def _hold(kind, user, store, payload, controlled_lines, request_id):
    existing = ControlledStockCheck.objects.filter(kind=kind, client_request_id=request_id).first()
    if existing is not None:
        return existing
    summary = f"{dict(K.KIND_CHOICES)[kind]}: " + "; ".join(
        f"{label} batch {batch}: {qty}" for _, label, batch, qty in controlled_lines
    )
    check = ControlledStockCheck.objects.create(
        organization_id=user.organization_id,
        kind=kind,
        store=store,
        payload=payload,
        summary=summary[:500],
        client_request_id=request_id,
        requested_by=user,
    )
    transaction.on_commit(lambda: _tell_checkers(check))
    return check


def hold_if_controlled(kind, request):
    """Hold the change when it includes a controlled medicine. Returns the check,
    or None when nothing on it is controlled (the caller runs it now)."""
    values = _validated(kind, request.data)
    store, lines = _store_and_lines(kind, values)
    controlled = controlled_ids(request.user.organization_id)
    held = [line for line in lines if line[0] in controlled]
    if not held:
        return None
    payload = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
    return _hold(
        kind, request.user, store, payload, held, str(values.get("client_request_id") or "")
    )


def hold_stocktake_if_controlled(take, user):
    """Stock-take corrections touching a controlled medicine wait for an Org Admin."""
    controlled = controlled_ids(user.organization_id)
    held = [
        (ln.stock_item.drug_id, str(ln.stock_item.drug), ln.stock_item.batch_number, ln.difference)
        for ln in take.lines.select_related("stock_item__drug")
        if ln.difference and ln.stock_item.drug_id in controlled
    ]
    if not held:
        return None
    # A declined check is final, so a recount and a new finalise ask again.
    request_id = f"stocktake:{take.pk}"
    declined = ControlledStockCheck.objects.filter(
        kind=K.KIND_STOCKTAKE,
        client_request_id__startswith=request_id,
        status=ControlledStockCheck.STATUS_DECLINED,
    ).count()
    if declined:
        request_id = f"{request_id}:{declined}"
    return _hold(K.KIND_STOCKTAKE, user, take.store, {"stock_take": str(take.pk)}, held, request_id)


def stocktake_awaiting_check(take):
    """Whether this stock-take's corrections are waiting for an Org Admin."""
    return ControlledStockCheck.objects.filter(
        kind=K.KIND_STOCKTAKE,
        client_request_id__startswith=f"stocktake:{take.pk}",
        status=ControlledStockCheck.STATUS_PENDING,
    ).exists()


def _tell_checkers(check):
    from apps.notifications.dispatch import notify, org_admins
    from apps.notifications.models import Notification

    from .stock_alerts import _recipients

    people = (
        org_admins(check.organization_id)
        if check.kind == K.KIND_STOCKTAKE
        else _recipients(check.store)
    )
    notify(
        [u for u in people if u.pk != check.requested_by_id],
        category=Notification.CATEGORY_SYSTEM,
        title="Controlled medicine — second check needed",
        body=f"{check.store.name}: {check.get_kind_display()} by {_name(check.requested_by)}.",
        dedupe_key=f"controlled-check:{check.pk}",
        organization_id=check.organization_id,
        link=LINK,
        module="Pharmacy",
    )


def _require_checker(check, user):
    from apps.accounts.permissions import _has_org_admin_role

    if check.requested_by_id == user.pk:
        raise PermissionDenied("A second person checks this: not the person who asked.")
    if check.kind == K.KIND_STOCKTAKE and not _has_org_admin_role(user):
        raise PermissionDenied("Stock-take corrections to a controlled medicine need an Org Admin.")


def _open(check):
    check = ControlledStockCheck.objects.select_for_update().get(pk=check.pk)
    if check.status != K.STATUS_PENDING:
        raise ValidationError({"detail": f"This check is already {check.get_status_display()}."})
    return check


@transaction.atomic
def confirm(check, user):
    """Run the held change as the person who asked; all or nothing."""
    check = _open(check)
    _require_checker(check, user)
    obj, _ = run(check.kind, check.payload, check.requested_by)
    check.status, check.decided_by, check.decided_at = K.STATUS_CONFIRMED, user, timezone.now()
    check.result_id = str(obj.pk)
    check.save(update_fields=["status", "decided_by", "decided_at", "result_id", "updated_at"])
    return check


@transaction.atomic
def decline(check, user, reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why this is declined."})
    check = _open(check)
    _require_checker(check, user)
    check.status, check.decided_by, check.decided_at = K.STATUS_DECLINED, user, timezone.now()
    check.decline_reason = reason
    check.save(update_fields=["status", "decided_by", "decided_at", "decline_reason", "updated_at"])
    return check


# --- the register ------------------------------------------------------------


def register(store, drug):
    """Every movement of `drug` in `store`, oldest first, with a running balance.
    A balance the ledger doesn't explain (stock that predates it) is the first row."""
    from django.db.models import Sum

    from .models import DrugStockItem, StockMovement

    movements = list(
        StockMovement.objects.filter(stock_item__store=store, stock_item__drug=drug)
        .select_related(
            "stock_item",
            "moved_by",
            "adjustment",
            "dispense_record__prescription_item__prescription__encounter__patient",
        )
        .order_by("moved_at", "pk")
    )
    on_hand = (
        DrugStockItem.objects.filter(store=store, drug=drug).aggregate(t=Sum("quantity_on_hand"))[
            "t"
        ]
        or 0
    )
    checkers = {
        (c.kind, c.result_id): _name(c.decided_by)
        for c in ControlledStockCheck.objects.filter(
            status=K.STATUS_CONFIRMED, result_id__gt=""
        ).select_related("decided_by")
    }

    def checked_by(m):
        if m.receipt_id:
            return checkers.get((K.KIND_RECEIPT, str(m.receipt_id)), "")
        if m.supplier_return_id:
            return checkers.get((K.KIND_RETURN, str(m.supplier_return_id)), "")
        if m.transfer_id:
            return checkers.get((K.KIND_TRANSFER, str(m.transfer_id)), "")
        if m.adjustment_id:
            if m.adjustment.stock_take_id:
                return checkers.get((K.KIND_STOCKTAKE, str(m.adjustment.stock_take_id)), "")
            return checkers.get((K.KIND_ADJUSTMENT, str(m.adjustment_id)), "")
        return ""

    opening = on_hand - sum(m.quantity for m in movements)
    balance = opening
    rows = []
    if opening:
        rows.append(
            {
                "at": None,
                "type": "Balance before the ledger",
                "batch": "",
                "quantity": opening,
                "balance": opening,
                "by": "",
                "checked_by": "",
                "client_id": None,
                "client": "",
            }
        )
    patients = {}
    for m in movements:
        balance += m.quantity
        patient = (
            m.dispense_record.prescription_item.prescription.encounter.patient
            if m.dispense_record_id
            else None
        )
        if patient is not None:
            patients[patient.pk] = patient
        rows.append(
            {
                "at": m.moved_at,
                "type": m.get_movement_type_display(),
                "batch": m.stock_item.batch_number,
                "quantity": m.quantity,
                "balance": balance,
                "by": _name(m.moved_by),
                "checked_by": checked_by(m),
                "client_id": str(patient.pk) if patient else None,
                "client": patient.get_full_name() if patient else "",
            }
        )
    return {"rows": rows, "on_hand": on_hand}, list(patients.values())
