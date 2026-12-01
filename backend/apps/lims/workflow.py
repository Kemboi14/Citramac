"""
The laboratory order's life after it is placed (owner decisions 2026-11-30):

- `cancel_order()` — an order with no result yet is cancelled with a reason
  (R4 ServiceRequest.status revoked). A charge already raised for it is voided
  unless it is on an invoice, where finance corrects it.
- `reject_specimen()` — a sample the laboratory cannot use is rejected with a
  reason from HL7 v2 table 0490 (R4 Specimen.status unsatisfactory); the order
  waits for a new sample. The order is charged once however many samples it took.
- `correct_result()` — a validated result is corrected by a new result that
  supersedes it (R4 Observation.status corrected). The earlier result is never
  changed; the correction is validated and acknowledged like any result.
- `validate_result()` — the validation gate. Whoever entered a result can't
  validate it (four eyes). An abnormal, critical or corrected result tells the
  ordering clinician and the care coordinator in-app when it is validated. The
  notice names the test, never the value.

Every row change is audited by the generic write signals.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.access import has_permission

from .models import LabOrder, LabResult, LabSpecimen

VALIDATE = "laboratory.results.validate"
OPEN_FOR_COLLECTION = ("ORDERED", "SPECIMEN_REJECTED")


def _served(valueset_id, code):
    from apps.care_pathway.models import LocalConcept

    return LocalConcept.objects.filter(valueset_id=valueset_id, code=code, active=True).exists()


def clean_priority(value):
    code = str(value or "routine").strip().lower()
    if not _served(LabOrder.PRIORITY_VALUESET_ID, code):
        raise ValidationError({"priority": "Choose routine, urgent, ASAP or STAT."})
    return code


def clean_reason(value):
    return str(value or "").strip()[:255]


def require_open_for_collection(order):
    if order.status not in OPEN_FOR_COLLECTION:
        raise ValidationError(
            {
                "lab_order": f"A sample can't be collected for an order that is {order.get_status_display().lower()}."
            }
        )


def require_open_for_result(order, specimen=None):
    if order.status == "CANCELLED":
        raise ValidationError({"lab_order": "This order was cancelled."})
    if order.status == "SPECIMEN_REJECTED":
        raise ValidationError({"lab_order": "The sample was rejected — collect a new one first."})
    if specimen is not None:
        if specimen.lab_order_id != order.pk:
            raise ValidationError({"specimen": "That sample belongs to another order."})
        if specimen.rejected_at:
            raise ValidationError({"specimen": "That sample was rejected."})


@transaction.atomic
def cancel_order(order, user, reason):
    from apps.billing.models import InvoiceLine
    from apps.care_pathway.models import ChargeItem

    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why the order is cancelled."})
    order = LabOrder.objects.select_for_update().get(pk=order.pk)
    if order.status == "CANCELLED":
        raise ValidationError({"detail": "This order is already cancelled."})
    if order.results.exists():
        raise ValidationError(
            {"detail": "A result is already entered for this order, so it can't be cancelled."}
        )
    now = timezone.now()
    order.status = "CANCELLED"
    order.cancelled_by = user
    order.cancelled_at = now
    order.cancel_reason = reason[:255]
    order.save(
        update_fields=["status", "cancelled_by", "cancelled_at", "cancel_reason", "updated_at"]
    )
    charge = ChargeItem.objects.filter(lab_order=order, voided_at__isnull=True).first()
    invoiced = False
    if charge is not None:
        invoiced = InvoiceLine.objects.filter(charge_item=charge).exists()
        if not invoiced:
            charge.voided_at = now
            charge.save(update_fields=["voided_at", "updated_at"])
    return order, invoiced


@transaction.atomic
def reject_specimen(specimen, user, reason_code, note=""):
    code = str(reason_code or "").strip().upper()
    if not _served(LabSpecimen.REJECT_REASON_VALUESET_ID, code):
        raise ValidationError({"reason": "Choose why the sample can't be used."})
    specimen = LabSpecimen.objects.select_for_update().get(pk=specimen.pk)
    if specimen.rejected_at:
        raise ValidationError({"detail": "This sample was already rejected."})
    if specimen.results.exists():
        raise ValidationError({"detail": "A result was entered from this sample."})
    order = LabOrder.objects.select_for_update().get(pk=specimen.lab_order_id)
    if order.status == "CANCELLED":
        raise ValidationError({"detail": "This order was cancelled."})
    specimen.rejected_reason = code
    specimen.rejected_note = str(note or "").strip()[:255]
    specimen.rejected_by = user
    specimen.rejected_at = timezone.now()
    specimen.save(
        update_fields=[
            "rejected_reason",
            "rejected_note",
            "rejected_by",
            "rejected_at",
            "updated_at",
        ]
    )
    if not order.specimens.filter(rejected_at__isnull=True).exists():
        order.status = "SPECIMEN_REJECTED"
        order.save(update_fields=["status", "updated_at"])
    return specimen


@transaction.atomic
def correct_result(result, user, data):
    reason = str(data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why the result is corrected."})
    value = str(data.get("result_value") or "").strip()
    if not value:
        raise ValidationError({"result_value": "Enter the corrected value."})
    flag = data.get("interpretation") or ""
    if flag and flag not in dict(LabResult.INTERPRETATION_CHOICES):
        raise ValidationError({"interpretation": "Flag the result Normal, Abnormal or Critical."})
    result = LabResult.objects.select_for_update().get(pk=result.pk)
    if not result.is_validated:
        raise ValidationError(
            {"detail": "This result isn't validated yet — change it instead of correcting it."}
        )
    if hasattr(result, "superseded_by"):
        raise ValidationError(
            {"detail": "This result was already corrected; correct the latest one."}
        )
    abnormal = flag in ("ABNORMAL", "CRITICAL") if flag else bool(data.get("is_abnormal"))
    corrected = LabResult.objects.create(
        organization_id=result.organization_id,
        lab_order=result.lab_order,
        specimen=result.specimen,
        result_value=value[:255],
        unit=str(data.get("unit", result.unit) or "").strip()[:50],
        reference_range=str(data.get("reference_range", result.reference_range) or "").strip()[
            :100
        ],
        is_abnormal=abnormal,
        interpretation=flag,
        recorded_by=user,
        supersedes=result,
        correction_reason=reason[:255],
    )
    order = result.lab_order
    order.status = "RESULT_PENDING"
    order.save(update_fields=["status", "updated_at"])
    return corrected


@transaction.atomic
def validate_result(result, user):
    if not (user.is_superuser or has_permission(user, VALIDATE)):
        raise PermissionDenied("You don't have permission to validate laboratory results.")
    result = LabResult.objects.select_for_update(of=("self",)).get(pk=result.pk)
    if result.is_validated:
        raise ValidationError({"detail": "This result is already validated."})
    if result.recorded_by_id and result.recorded_by_id == user.pk:
        raise ValidationError(
            {"detail": "You entered this result — another laboratory scientist must validate it."}
        )
    result.is_validated = True
    result.validated_by = user
    result.validated_at = timezone.now()
    result.save(update_fields=["is_validated", "validated_by", "validated_at", "updated_at"])
    order = result.lab_order
    order.status = "RESULT_VALIDATED"
    order.save(update_fields=["status", "updated_at"])
    notify_result(result)
    return result


def _recipients(order):
    people = []
    if order.ordered_by_id and order.ordered_by.is_active:
        people.append(order.ordered_by)
    episode = getattr(order.encounter, "episode", None)
    manager = getattr(episode, "care_manager", None) if episode else None
    if manager is not None and manager.is_active and manager not in people:
        people.append(manager)
    return people


def notify_result(result):
    """In-app notice for an abnormal, critical or corrected result, sent once it
    is validated, to whoever ordered the test and the client's care coordinator.
    A normal first result tells no one: it is in the record."""
    from apps.notifications.dispatch import notify
    from apps.notifications.models import Notification

    critical = result.interpretation == "CRITICAL"
    corrected = result.supersedes_id is not None
    if not (critical or result.is_abnormal or corrected):
        return 0
    order = result.lab_order
    patient = order.encounter.patient
    # The test's name stays out of the preview (it can reveal a drug screen or
    # similar); the record shows it (notifications rule, 2026-12-01).
    if critical:
        title = "Critical lab result"
        severity = Notification.SEVERITY_CRITICAL
    elif corrected:
        title = "Corrected lab result"
        severity = Notification.SEVERITY_WARNING
    else:
        title = "Abnormal lab result"
        severity = Notification.SEVERITY_WARNING
    body = "Validated and waiting for a prescriber to acknowledge it."
    if corrected:
        body += " It corrects an earlier result."
    return notify(
        _recipients(order),
        category=Notification.CATEGORY_LAB_RESULT,
        title=title,
        body=body,
        subject_label=patient.get_full_name(),
        module="Laboratory",
        dedupe_key=f"lab-result:{result.pk}",
        organization_id=result.organization_id,
        link=f"/clinical/clients/{patient.pk}/interventions?module=blood_work",
        severity=severity,
    )
