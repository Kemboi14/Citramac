"""
Consultation and assessment fees (clinical meeting 2026-12-18; guide.md
amendment 2026-12-21).

- **Consultation** — registering a client is the paid consultation that
  replaced the free 30-minute one: registration raises one "Consultation"
  charge per client per facility day. Emergency (unidentified / unknown)
  arrivals are never charged at the door.
- **Assessment** — when triage recommends further assessment and the client
  agrees to proceed and pay (triage v5 `m_consent`), signing raises the
  "Assessment" charge, less the consultation already charged that day: with
  the facility's tariff at 5,000 and 1,000 that is the 4,000 top-up.
- **Same-day admission** — an inpatient admission on the day of the assessment
  waives it: the assessment charge is voided (kept, not billed), and none is
  raised if the client was already admitted that day. A client who comes back
  on a later day is not waived.

No amount is written here. Both services are rows of the facility tariff
(BillingService, set in Org Admin by name); with no such service, or no rate,
nothing is invented (pricing.py). FHIR: each is an R4 ChargeItem; a waived
one is kept and not billed (voided_at), as for a voided intervention.
"""

from decimal import Decimal

from django.utils import timezone

from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import facility_time, pricing
from .models import BillingService, ChargeItem

CONSULTATION = "Consultation"
ASSESSMENT = "Assessment"


def _service(organization_id, name):
    return BillingService.objects.filter(
        organization_id=organization_id, name=name, active=True
    ).first()


def _same_day(patient, name, at):
    start, end = facility_time.day_bounds(facility_time.local_date(at))
    return ChargeItem.objects.filter(
        patient=patient,
        service__name=name,
        voided_at__isnull=True,
        delivered_at__gte=start,
        delivered_at__lt=end,
    )


def charge_consultation(patient, episode, user, at=None):
    """The registration's consultation charge, once per client per day."""
    from apps.client_registry.models import Patient

    at = at or timezone.now()
    if patient.identity_status != Patient.IDENTITY_IDENTIFIED:
        return None
    service = _service(patient.organization_id, CONSULTATION)
    if service is None or _same_day(patient, CONSULTATION, at).exists():
        return None
    return ChargeItem.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        episode=episode,
        quantity=1,
        **pricing.charge_fields(service, patient),
        delivered_at=at,
        created_by=user,
    )


def _admitted_on(patient, at):
    from apps.ipd_ward.models import Admission

    start, end = facility_time.day_bounds(facility_time.local_date(at))
    return Admission.objects.filter(
        patient=patient, admitted_at__gte=start, admitted_at__lt=end
    ).exists()


def charge_assessment(patient, episode, user, at=None):
    """The assessment charge at triage sign-off, less the day's consultation."""
    at = at or timezone.now()
    service = _service(patient.organization_id, ASSESSMENT)
    if service is None or _same_day(patient, ASSESSMENT, at).exists():
        return None
    if _admitted_on(patient, at):
        return None  # waived: admitted the same day
    fields = pricing.charge_fields(service, patient)
    if fields["unit_price"] is not None:
        paid = sum(
            (c.unit_price or Decimal(0)) * c.quantity for c in _same_day(patient, CONSULTATION, at)
        )
        fields["unit_price"] = max(fields["unit_price"] - paid, Decimal(0))
    return ChargeItem.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        episode=episode,
        quantity=1,
        **fields,
        delivered_at=at,
        created_by=user,
    )


def waive_assessment_for_admission(patient, user, admitted_at):
    """Void the assessment charged on the day of this inpatient admission."""
    charges = list(_same_day(patient, ASSESSMENT, admitted_at))
    now = timezone.now()
    for charge in charges:
        charge.voided_at = now
        charge.save(update_fields=["voided_at"])
        write_event(
            patient.organization_id,
            AuditLogEntry.ACTION_UPDATE,
            "ChargeItem",
            charge.id,
            {"event": "ASSESSMENT_FEE_WAIVED", "reason": "same-day inpatient admission"},
        )
    return len(charges)
