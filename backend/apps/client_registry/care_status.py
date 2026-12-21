"""
One client status everywhere a client list shows it (clinical meeting
2026-12-18, item 5): the facility's own terms — Admitted, Outpatient,
Follow-up, Discharged. Inpatient / outpatient stays the separate *setting*
column. Triage-queue states (Awaiting triage, In triage, Re-check due) are
workflow states and are shown instead where a list shows the triage queue.

- **Admitted** — an inpatient admission is open.
- **Follow-up** — discharged from an inpatient stay, the episode still open
  (seen as an outpatient after discharge).
- **Outpatient** — an open episode with no admission since its triage.
- **Discharged** — no open episode (finished or cancelled, or none yet).

The terms are provisional until the pilot confirms them (meeting notes). FHIR:
derived for display from `Encounter` (class IMP) and `EpisodeOfCare.status`;
nothing new is stored.
"""

ADMITTED = "Admitted"
FOLLOW_UP = "Follow-up"
OUTPATIENT = "Outpatient"
DISCHARGED = "Discharged"


def care_status(open_admission, last_admission, episode, triage=None):
    from apps.care_pathway.models import EpisodeOfCare

    if open_admission is not None:
        return ADMITTED
    if episode is None or episode.status not in EpisodeOfCare.OPEN_STATUSES:
        return DISCHARGED
    if (
        last_admission is not None
        and last_admission.status == "DISCHARGED"
        and (triage is None or last_admission.admitted_at >= triage.arrival_at)
    ):
        return FOLLOW_UP
    return OUTPATIENT
