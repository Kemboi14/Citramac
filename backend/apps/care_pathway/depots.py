"""
Depot (long-acting) injections: who is due, and recording a dose given in clinic.

A depot is a medication order with an interval frequency
(interventions.INTERVAL_FREQUENCIES). Its next dose is due an interval after the
last one given, else on its first due date (interventions.next_due_on). On the
ward it is charted on the MAR like any dose. A client who is not admitted has it
recorded here: a MedicationAdministration with no admission, on today's clinic
encounter (R4 MedicationAdministration.context), with the same checks as the
MAR — active and confirmed order, allergy recorded since the order, witness for a
controlled drug, reason when declined or withheld. Owner decision 2026-12-09.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import facility_time
from . import interventions as iv

DUE_WITHIN_DAYS = 7


def due_list(within_days=DUE_WITHIN_DAYS):
    """Active depot orders due within `within_days`, overdue first. Narrowed to
    the request's branches by the tenant manager (through the order's encounter)."""
    from apps.clinical_encounter.models import PrescriptionItem

    from . import services

    today = facility_time.local_date()
    rows = []
    orders = PrescriptionItem.objects.filter(
        status=PrescriptionItem.STATUS_ACTIVE,
        is_prn=False,
        frequency__in=list(iv.INTERVAL_FREQUENCIES),
    ).select_related("drug", "prescription__encounter__patient", "prescription__prescribed_by")
    # shortcut: one next-due query per depot order; fine for a clinic's list,
    # move to a single annotated query if a branch carries hundreds of depots.
    for item in orders:
        due = iv.next_due_on(item)
        if due is None or due > today + timedelta(days=within_days):
            continue
        patient = item.prescription.encounter.patient
        rows.append(
            {
                "order": str(item.pk),
                "patient_id": str(patient.pk),
                "patient": patient.get_full_name(),
                "drug": item.drug.generic_name,
                "dose": item.dose,
                "route": item.route,
                "frequency": item.frequency,
                "due_on": due,
                "days_overdue": max((today - due).days, 0),
                "controlled_drug": item.controlled_drug,
                # A telephone / PRN order not yet confirmed can't be given yet.
                "awaiting_confirmation": item.order_type != "PRESCRIPTION" and not item.cosigned_at,
                "confirmation": iv._confirmation_state(item),
                "admitted": services.current_admission(patient) is not None,
                "prescribed_by": iv._name(item.prescription.prescribed_by),
                "witnesses": (
                    iv.witness_choices(None, None, item.prescription.encounter)
                    if item.controlled_drug
                    else []
                ),
            }
        )
    rows.sort(key=lambda r: (r["due_on"], r["patient"]))
    return rows


@transaction.atomic
def record_in_clinic(patient, item, user, outcome, **documentation):
    """Given / declined / withheld for a depot dose in clinic. The dose is on its
    due date's slot when it is due; a dose given early is recorded at now."""
    from apps.ipd_ward.models import MedicationAdministration

    from . import services

    item = type(item).objects.select_for_update().get(pk=item.pk)
    if item.prescription.encounter.patient_id != patient.pk:
        raise ValidationError({"detail": "That order is for another client."})
    if not iv.interval_days(item):
        raise ValidationError({"detail": "Only a depot order is recorded here."})
    if services.current_admission(patient) is not None:
        raise ValidationError(
            {"detail": "The client is admitted: record this dose on the ward MAR."}
        )
    from .medication_orders import require_active

    require_active(item, "given")
    now = timezone.now()
    if outcome == "ADMINISTERED":
        last = (
            MedicationAdministration.objects.filter(
                prescription_item=item,
                status="ADMINISTERED",
                administered_at__gte=now - timedelta(hours=24),
            )
            .order_by("-administered_at")
            .first()
        )
        if last is not None:
            raise ValidationError(
                {
                    "detail": "This depot was already given at "
                    f"{facility_time.local_format(last.administered_at, '%d %b %H:%M')}."
                }
            )
    due = iv.next_due_on(item)
    when = iv._depot_time(due) if due and due <= facility_time.local_date(now) else now
    entry = MedicationAdministration.objects.filter(
        patient=patient, admission__isnull=True, prescription_item=item, scheduled_time=when
    ).first()
    if entry is not None and entry.status not in ("SCHEDULED", "MISSED"):
        # Declined or withheld at its due time and given later: a new dose row.
        entry, when = None, now
    if entry is None:
        encounter = services.clinical_encounter_for(
            patient, services.get_or_open_episode(patient, user), user
        )
        entry = MedicationAdministration.objects.create(
            organization_id=patient.organization_id,
            patient=patient,
            encounter=encounter,
            prescription_item=item,
            scheduled_time=when,
            controlled_drug=item.controlled_drug,
        )
    return iv.record_administration(entry, user, outcome, **documentation)
