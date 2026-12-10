"""
Ward stock requests: a ward or sub-store asks a pharmacy store for medicines,
and the pharmacy issues them.

- **Asking** (clinical staff or pharmacy staff): the requesting store, the store
  that supplies it, and lines of medicine and quantity. Pharmacy staff who can
  open the supplying store's branch are told in-app. Idempotent on
  `client_request_id`.
- **Issuing** is an ordinary transfer from the supplying store to the requesting
  one, naming the request (`stock_request` on POST pharmacy/transfers/). It goes
  through the transfer's own checks and, for a controlled medicine, the
  second-person check (apps.pharmacy.controlled). Each medicine is issued up to
  what is still requested; the request is part issued until every line is, and
  the person who asked is told in-app.
- **Cancelling** (the person who asked, or pharmacy staff) needs a reason and
  leaves what was already issued in place.

Owner decision 2026-12-09. Inventory, not patient data: no FHIR resource.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import StockRequest, StockRequestLine

LINK = "/clinical/pharmacy/requests"
MAX_LINES = 50
R = StockRequest


def _name(user):
    return (user.get_full_name() or user.email) if user else ""


def require_requester(user):
    from apps.accounts.access import has_permission
    from apps.accounts.permissions import _has_org_admin_role

    if (
        user.is_superuser
        or has_permission(user, "clinical.care.record")
        or has_permission(user, "pharmacy.dispense")
        or _has_org_admin_role(user)
    ):
        return
    raise PermissionDenied("Only clinical or pharmacy staff can ask the pharmacy for stock.")


def create(user, *, requesting_store, supplying_store, note, lines, client_request_id):
    from apps.dha_interop.models import NationalDrugIndex

    require_requester(user)
    existing = R.objects.filter(client_request_id=client_request_id).first()
    if existing is not None:
        return existing, False
    if requesting_store.pk == supplying_store.pk:
        raise ValidationError({"supplying_store": "Ask a different store for the stock."})
    if not lines or len(lines) > MAX_LINES:
        raise ValidationError({"lines": f"Ask for 1 to {MAX_LINES} medicines."})
    drugs = {d.pk: d for d in NationalDrugIndex.objects.filter(pk__in=[ln["drug"] for ln in lines])}
    errors, seen = [], set()
    for i, line in enumerate(lines):
        if line["drug"] not in drugs:
            errors.append(f"Line {i + 1}: choose a medicine from the drug index.")
        if line["drug"] in seen:
            errors.append(f"Line {i + 1}: the same medicine is on another line; combine them.")
        seen.add(line["drug"])
    if errors:
        raise ValidationError({"lines": errors})
    try:
        with transaction.atomic():
            request = R.objects.create(
                organization_id=user.organization_id,
                requesting_store=requesting_store,
                supplying_store=supplying_store,
                note=note,
                requested_by=user,
                client_request_id=client_request_id,
            )
            for line in lines:
                StockRequestLine.objects.create(
                    organization_id=user.organization_id,
                    request=request,
                    drug=drugs[line["drug"]],
                    quantity=line["quantity"],
                )
            transaction.on_commit(lambda: _tell_pharmacy(request))
    except IntegrityError:
        existing = R.objects.filter(client_request_id=client_request_id).first()
        if existing is None:
            raise
        return existing, False
    return request, True


def issue(request, transfer_lines, to_store, from_store):
    """Called by transfer_stock inside its transaction, before stock moves:
    check the transfer against what is still requested, then count it."""
    request = R.objects.select_for_update().get(pk=request.pk)
    if request.status not in (R.STATUS_OPEN, R.STATUS_PART_ISSUED):
        raise ValidationError(
            {"stock_request": f"This request is {request.get_status_display().lower()}."}
        )
    if request.supplying_store_id != from_store.pk or request.requesting_store_id != to_store.pk:
        raise ValidationError(
            {"stock_request": "Issue from the store that was asked, to the store that asked."}
        )
    wanted = {ln.drug_id: ln for ln in request.lines.select_for_update()}
    giving, names = {}, {}
    for line in transfer_lines:
        drug = line["stock_item"].drug_id
        giving[drug] = giving.get(drug, 0) + line["quantity"]
        names[drug] = line["stock_item"].drug
    errors = []
    for drug, quantity in giving.items():
        line = wanted.get(drug)
        if line is None:
            errors.append(f"{names[drug]} was not asked for on this request.")
        elif quantity > line.quantity - line.issued:
            errors.append(
                f"{line.drug}: {line.quantity - line.issued} still asked for, not {quantity}."
            )
    if errors:
        raise ValidationError({"lines": errors})
    for drug, quantity in giving.items():
        line = wanted[drug]
        line.issued += quantity
        line.save(update_fields=["issued", "updated_at"])
    done = all(ln.issued >= ln.quantity for ln in wanted.values())
    request.status = R.STATUS_ISSUED if done else R.STATUS_PART_ISSUED
    request.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: _tell_requester(request))
    return request


@transaction.atomic
def cancel(user, request, reason):
    from .views import _require_stock_manager

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why the request is cancelled."})
    request = R.objects.select_for_update().get(pk=request.pk)
    if request.requested_by_id != user.pk:
        _require_stock_manager(user)
    if request.status not in (R.STATUS_OPEN, R.STATUS_PART_ISSUED):
        raise ValidationError({"detail": f"This request is {request.get_status_display()}."})
    request.status, request.cancelled_by = R.STATUS_CANCELLED, user
    request.cancelled_at, request.cancel_reason = timezone.now(), reason
    request.save(
        update_fields=["status", "cancelled_by", "cancelled_at", "cancel_reason", "updated_at"]
    )
    return request


def _tell_pharmacy(request):
    from apps.notifications.dispatch import notify
    from apps.notifications.models import Notification

    from .stock_alerts import _recipients

    notify(
        [u for u in _recipients(request.supplying_store) if u.pk != request.requested_by_id],
        category=Notification.CATEGORY_SYSTEM,
        title="Stock requested",
        body=f"{request.requesting_store.name} asks {request.supplying_store.name} for "
        f"{request.lines.count()} medicine(s).",
        dedupe_key=f"stock-request:{request.pk}",
        organization_id=request.organization_id,
        link=LINK,
        module="Pharmacy",
    )


def _tell_requester(request):
    from apps.notifications.dispatch import notify
    from apps.notifications.models import Notification

    if request.requested_by is None:
        return
    notify(
        [request.requested_by],
        category=Notification.CATEGORY_SYSTEM,
        title="Stock issued" if request.status == R.STATUS_ISSUED else "Stock part issued",
        body=f"{request.supplying_store.name} issued stock to {request.requesting_store.name}.",
        dedupe_key=f"stock-request-issued:{request.pk}:{timezone.now():%Y%m%d%H%M%S%f}",
        organization_id=request.organization_id,
        link=LINK,
        module="Pharmacy",
    )
