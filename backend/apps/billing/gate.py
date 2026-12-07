"""
Payment clearance for medication and lab orders (owner decisions 2026-11-30).

Ordering is clinical and is never blocked by payment: a prescription or a lab
order is always placed. Payment is checked where the facility hands something
over — when the pharmacy dispenses and when the lab collects the sample — with
`order_clearance()`.

An order is cleared, first match wins:
- EMERGENCY — a senior clinician recorded "give now, bill later" with a reason
  (billing.PaymentOverride); the charge still goes on the bill;
- INPATIENT — the client is admitted: billed to the admission, never per item;
- SHA — verified SHA cover, or a recent eligibility check showing active cover;
- INSURER — the registered payer is a private insurer (an active one of the
  organisation's insurers) or SHA + private insurer, claimed afterwards;
- EMPLOYER — the registered payer is an employer scheme;
- WAIVER — the registered payer is waiver / charity;
- PREAUTH — an approved pre-authorisation on the order's encounter;
- PAID — the order's own charge (added to the bill by the cashier) is paid.

Otherwise it is not cleared, and the result says exactly what is needed: the
cashier adds the order to the bill and takes payment (Billing → Orders
awaiting payment), or a senior clinician records an emergency override.
"""

from apps.client_registry.models import Patient

NOT_ON_BILL = "NOT_ON_BILL"
AWAITING = "AWAITING_PAYMENT"


class BillingNotCleared(Exception):
    def __init__(self, reason, clearance=None):
        self.reason = reason
        self.clearance = clearance
        super().__init__(reason)


def _result(cleared, basis, label, detail=""):
    return {"cleared": cleared, "basis": basis, "label": label, "detail": detail}


def payer_clearance(patient):
    """What clears every order for this client without paying item by item, or
    None. The same answer the prescribing and lab panels show before an order."""
    from apps.care_pathway import services

    if services.current_admission(patient) is not None:
        return _result(True, "INPATIENT", "Inpatient — billed to the admission")

    if patient.insurance_coverages.filter(sha_verified=True, sha_premium_compliant=True).exists():
        return _result(True, "SHA", "SHA cover verified")
    from apps.insurance_claims.sha_eligibility import fresh_active_check

    if fresh_active_check(patient) is not None:
        return _result(True, "SHA", "SHA eligibility confirmed")

    payer = patient.payer or ""
    if payer in Patient.PAYERS_WITH_PRIVATE_INSURER:
        insurer = patient.insurer if patient.insurer_id else None
        if insurer is not None and insurer.active:
            return _result(True, "INSURER", f"Insurance — {insurer.name}")
    if payer == "EMPLOYER":
        return _result(True, "EMPLOYER", "Employer scheme")
    if payer == "WAIVER":
        return _result(True, "WAIVER", "Waiver / charity")
    return None


def billing_events(patient):
    """{charge id: billing event} for the client — pass to order_clearance() when
    checking several orders of one client, so the bill is read once."""
    from apps.care_pathway.services import billing_overview

    return {event["id"]: event for event in billing_overview(patient)["events"]}


_ASK = object()


def order_clearance(
    *, prescription_item=None, lab_order=None, events=None, payer=_ASK, preauth_encounters=None
):
    """Whether this medication or lab order may be handed over now. A list of many
    orders passes what it already read once: `payer` (payer_clearance of the
    client) and `preauth_encounters` (ids of encounters with an approved pre-auth)."""
    order = prescription_item or lab_order
    if order is None:
        raise ValueError("order_clearance needs a prescription item or a lab order")
    encounter = (
        prescription_item.prescription.encounter if prescription_item else lab_order.encounter
    )
    patient = encounter.patient

    override = getattr(order, "payment_override", None)
    if override is not None:
        by = override.overridden_by.get_full_name() if override.overridden_by_id else ""
        return _result(
            True,
            "EMERGENCY",
            "Emergency — given now, billed later",
            f"Override by {by or 'a senior clinician'}: {override.reason}",
        )

    by_payer = payer_clearance(patient) if payer is _ASK else payer
    if by_payer is not None:
        return by_payer

    from apps.insurance_claims.models import PreAuthorization

    if (
        encounter.pk in preauth_encounters
        if preauth_encounters is not None
        else PreAuthorization.objects.filter(encounter=encounter, status="APPROVED").exists()
    ):
        return _result(True, "PREAUTH", "Pre-authorisation approved")

    charge = getattr(order, "charge_item", None)
    event = None
    if charge is not None and charge.voided_at is None:
        if events is None:
            events = billing_events(patient)
        event = events.get(str(charge.pk))  # absent when unpriced: not on the bill
    if event is not None and event["status"] == "paid":
        return _result(True, "PAID", "Paid")
    what = "medicine" if prescription_item else "test"
    if event is not None:
        balance = event["unbilled_balance"]
        return _result(
            False,
            AWAITING,
            "Awaiting payment",
            f"On the client's bill — KES {balance} still to pay at Billing before the "
            f"{what} is {'dispensed' if prescription_item else 'collected'}.",
        )
    return _result(
        False,
        NOT_ON_BILL,
        "Self-pay — not yet paid",
        f"The cashier adds this {what} to the client's bill and takes payment "
        "(Billing → Orders awaiting payment). In an emergency a senior clinician can "
        "record 'give now, bill later'.",
    )


def require_clearance(*, prescription_item=None, lab_order=None):
    """Raises BillingNotCleared (with the clearance result) when not cleared."""
    clearance = order_clearance(prescription_item=prescription_item, lab_order=lab_order)
    if not clearance["cleared"]:
        raise BillingNotCleared(clearance["detail"], clearance)
    return clearance


def payment_required(exc):
    """The 402 response for an order that isn't cleared: the code, what to do, and
    the clearance itself so the screen can show the next step."""
    from rest_framework import status
    from rest_framework.response import Response

    return Response(
        {
            "error": {
                "code": "PAYMENT_NOT_CLEARED",
                "message": exc.reason,
                "clearance": exc.clearance,
            }
        },
        status=status.HTTP_402_PAYMENT_REQUIRED,
    )
