"""
Derived "needs attention" layer: the live risk register for one client and the
cross-client task list. Nothing here is stored — every item is computed from the
one shared record (guide.md §4: modules are views over one store), so it can
never disagree with the source. Items are shown to a clinician; none of them
changes the record or sets a priority.

Intervals and thresholds are owned by the modules that already define them
(observation policy, MAR windows, withdrawal protocol); this module only asks.
"""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from apps.client_registry.models import Appointment
from apps.triage.models import VitalSigns

from . import episode_scope, ews, facility_time, instruments, intake
from . import interventions as iv
from . import mental_state, tools, withdrawal
from .models import (
    CarePlanTask,
    ClinicalAlert,
    EpisodeOfCare,
    MdtReview,
    OutcomeScore,
    RestrictiveCheck,
    RestrictivePracticeEpisode,
)
from .triage_care_plan import task_link

SEVERITY = {"high": 0, "medium": 1, "info": 2}


def _intake_sections(patient):
    row = intake.current_draft(patient) or intake.latest_signed(patient)
    return row.sections if row else {}


def active_alerts(patient):
    """The live risk register: [{key, severity, text, source}], most serious first."""
    out = []

    def add(key, severity, text, source):
        out.append({"key": key, "severity": severity, "text": text, "source": source})

    for a in ClinicalAlert.objects.filter(patient=patient, status="ACTIVE"):
        if a.alert_code in ("PSYCHOTHERAPY_SAFETY_CONCERN", "SAFETY_NOT_ASSESSED"):
            # Psychotherapy session (PSY-S): "not assessed" is a review flag, not a risk finding.
            severity = "medium" if a.alert_code == "SAFETY_NOT_ASSESSED" else "high"
            add(f"alert:{a.alert_code}", severity, a.label, "Psychotherapy session")
            continue
        if a.alert_code == "GROUP_RISK_DISCLOSURE":
            add(f"alert:{a.alert_code}", "high", a.label, "Group session")
            continue
        add(f"alert:{a.alert_code}", "high", a.label, "Triage alert")

    sections = _intake_sections(patient)
    rows = (sections.get("risk", {}) or {}).get("rows", {}) or {}
    from . import intake_schema

    for spec in intake_schema.RISK_ROWS:
        chosen = [o for o in (rows.get(spec["key"]) or []) if o in spec["active"]]
        if chosen:
            add(
                f"risk:{spec['key']}",
                "high",
                f"{spec['label']}: {', '.join(chosen)}",
                "Intake risk",
            )

    for code, spec in instruments.INSTRUMENTS.items():
        if spec.get("safety_item") is None and not spec.get("safety_detail"):
            continue
        last = (
            episode_scope.in_current_episode(
                OutcomeScore.objects.filter(patient=patient, instrument=code), patient
            )
            .order_by("-recorded_at")
            .first()
        )
        if last and instruments.safety_positive(code, last.items, last.detail):
            add(
                f"score:{code}:safety",
                "high",
                f"{spec['name']} self-harm item positive — review risk",
                spec["name"],
            )

    for scale in withdrawal.overview(patient):
        for flag in scale["flags"]:
            add(
                f"withdrawal:{scale['instrument']}",
                "high",
                f"{scale['name']}: {flag}",
                "Withdrawal chart",
            )

    vitals = (
        episode_scope.in_current_episode(
            VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
        )
        .order_by("-recorded_at")
        .first()
    )
    if vitals:
        result = ews.from_vital(vitals)
        if result["response"]["tone"] == "bad":
            add("ews", "high", result["response"]["text"], "Early warning score")

    mse = sections.get("mse") or {}
    if mental_state.is_structured(mse):
        psychotic = mental_state.psychotic_features(mse)
    else:  # legacy free-text MSE
        perception, content = str(mse.get("perception", "")), str(mse.get("thought_content", ""))
        psychotic = "hallucination" in perception.lower() or "Delusions" in content
    if psychotic:
        add(
            "psychosis",
            "medium",
            "Possible psychotic features on mental state exam",
            "Mental state exam",
        )

    obs = iv.observation_state(patient)
    if obs["overdue"]:
        add("obs:due", "medium", "Observation entry overdue", "Observation")
    if obs["rotation_overdue"]:
        add("obs:rotation", "medium", "Observer rotation due", "Observation")

    out.sort(key=lambda i: SEVERITY[i["severity"]])
    return out


# Where each kind of patient item (by its key prefix) is done. Values are
# formatted with `record` (/clinical/clients/<id>), `interventions`
# (<record>/interventions?module=) and `patient` (the client id). Anything not
# listed opens the client's snapshot.
_ITEM_LINK = {
    "wd": "/clinical/withdrawal/{patient}",
    "obs": "{interventions}observation_safety",
    "mar": "{interventions}psychiatric_nursing",
    "prn": "{interventions}psychiatric_nursing",
    "seclusion": "{interventions}restrictive_practice",
    "debrief": "{interventions}restrictive_practice",
    "check": "{interventions}restrictive_practice",
    "tool": "{record}/intake",
    "intake": "{record}/intake",
    "legal": "{record}/legal",
    "mdt": "{record}/care-plan",
    "dna": "{record}/follow-up",
    "measure": "{record}/outcomes",
    "lab": "{interventions}blood_work",
    "allergy": "{record}/intake",
    "triage": "{record}/triage",
}


def patient_items(patient, now=None):
    """Everything outstanding for one client: [{key, category, text, due_at, overdue}]."""
    now = now or timezone.now()
    items = []
    record = f"/clinical/clients/{patient.pk}"
    interventions = f"{record}/interventions?module="

    def add(key, category, text, due_at=None, link=None):
        items.append(
            {
                "key": key,
                "category": category,
                "text": text,
                "due_at": due_at,
                "overdue": bool(due_at and due_at < now),
                # The screen the work is done on, so My tasks opens it directly.
                "link": link
                or _ITEM_LINK.get(key.split(":", 1)[0], "{record}/snapshot").format(
                    record=record, interventions=interventions, patient=patient.pk
                ),
            }
        )

    for scale in withdrawal.overview(patient):
        if scale["nextDueAt"]:
            add(
                f"wd:{scale['instrument']}",
                "Withdrawal",
                f"Re-score {scale['name']}",
                scale["nextDueAt"],
            )

    obs = iv.observation_state(patient)
    if obs["next_entry_due"]:
        add("obs", "Observation", "Observation entry due", obs["next_entry_due"])
    if obs["rotation_due"]:
        add("obs:rotation", "Observation", "Observer rotation due", obs["rotation_due"])

    mar = iv.mar_today(patient)
    for row in mar["entries"]:
        if row["state"] in ("due", "late", "missed"):
            add(
                f"mar:{row['id']}",
                "Medicines",
                f"{row['drug']} — {row['state']}",
                row["scheduled_time"],
            )
    # Dose times nothing is charted against yet: the MAR shows them from the
    # order, not as rows, so they are listed from the orders (audit 2026-12-19).
    for order in mar["orders"]:
        for slot in order["slots"]:
            if slot["entry"] is None and slot["state"] in ("due", "late", "missed"):
                add(
                    f"mar:slot:{order['id']}:{slot['time'].isoformat()}",
                    "Medicines",
                    f"{order['drug']} — {slot['state']}",
                    slot["time"],
                )
    for row in mar["pending_effects"]:
        add(
            f"prn:{row['id']}",
            "Medicines",
            f"Record effect of PRN {row['drug']}",
            row["administered_at"],
        )

    for ep in episode_scope.in_current_episode(
        RestrictivePracticeEpisode.objects.filter(patient=patient), patient
    ):
        if iv.seclusion_review_due(ep):
            add(
                f"seclusion:{ep.id}",
                "Restrictive practice",
                "Seclusion past maximum — senior review",
                None,
            )
        if ep.end_at and not ep.client_debrief_at:
            add(
                f"debrief:{ep.id}", "Restrictive practice", "Client debrief not recorded", ep.end_at
            )
        for check in RestrictiveCheck.objects.filter(episode=ep, done_at__isnull=True):
            add(f"check:{check.id}", "Restrictive practice", check.label, check.due_at)

    for undecided in tools.recommended_undecided(patient):
        add(
            f"tool:{undecided['key']}",
            "Assessment",
            f"Accept or decline recommended tool: {undecided['key']}",
        )

    draft = intake.current_draft(patient)
    if draft:
        carried = (draft.sections.get("risk") or {}).get("carried") or {}
        if any(not v.get("confirmed") for v in carried.values()):
            add("intake:carried", "Intake", "Confirm carried-forward triage risk findings")
        add("intake:draft", "Intake", "Intake is an unsigned draft")

    for task in episode_scope.in_current_episode(
        CarePlanTask.objects.filter(activity__care_plan__patient=patient, done_at__isnull=True),
        patient,
        "activity__care_plan__episode",
    ).select_related("activity"):
        action = task.activity.action_key
        add(
            f"task:{task.id}",
            "Care plan",
            task.label,
            task.due_at,
            link=f"{record}/actions/{action}" if action else f"{record}/care-plan",
        )

    from .models import CareTask

    # Legal admission status tasks (master prompt LGL-V-WF-3, LGL-WF-02/03/05).
    for task in episode_scope.in_current_episode(
        CareTask.objects.filter(
            patient=patient, focus_type="LegalStatus", completed_at__isnull=True
        ),
        patient,
    ):
        add(f"legal:{task.id}", "Legal status", task.action_label, task.due_at)

    for mdt in episode_scope.in_current_episode(
        MdtReview.objects.filter(patient=patient, held_at__isnull=True),
        patient,
        "care_plan__episode",
    ):
        due = facility_time.combine_local(mdt.scheduled_for)
        add(f"mdt:{mdt.id}", "Care plan", "MDT review", due)

    risky = any(a["severity"] == "high" for a in active_alerts(patient))
    for appt in episode_scope.in_current_episode(
        Appointment.objects.filter(patient=patient, status="NO_SHOW", dna_actioned_at__isnull=True),
        patient,
    ):
        text = (
            "Missed appointment with active risk — contact the client and next of kin today"
            if risky
            else "Missed appointment — re-contact the client"
        )
        add(f"dna:{appt.id}", "Follow-up", text, appt.scheduled_for)

    from django.conf import settings

    repeat_days = getattr(settings, "MEASURE_REPEAT_DAYS", None)
    if repeat_days:
        for code in ("PHQ9", "GAD7"):
            last = (
                episode_scope.in_current_episode(
                    OutcomeScore.objects.filter(patient=patient, instrument=code), patient
                )
                .order_by("-recorded_at")
                .first()
            )
            if last and last.recorded_at < now - timedelta(days=repeat_days):
                add(
                    f"measure:{code}",
                    "Outcomes",
                    f"{instruments.INSTRUMENTS[code]['name']} repeat due",
                    last.recorded_at + timedelta(days=repeat_days),
                )

    from . import labs

    for r in labs.unacknowledged_abnormal(patient):
        add(f"lab:{r.pk}", "Labs", labs.acknowledge_text(r), r.recorded_at)

    if patient.allergy_status == "UNKNOWN":
        add("allergy", "Safety", "Allergy status unknown")
    from . import triage_queue

    # Triage v4: vital-sign completion, re-check / re-triage, call-back, PEP/EC and
    # duty-to-protect tasks, the minor prompt.
    for item in triage_queue.patient_items(patient, now):
        add(f"triage:{item['key']}", "Triage", item["text"], item["due_at"])
    items.sort(key=lambda i: (not i["overdue"], i["due_at"] or now))
    return items


def my_tasks(user):
    """What is the signed-in clinician's to do; see _my_tasks. Read-only, so each
    client's episode is looked up once for the whole list (episode_scope.remembered)."""
    with episode_scope.remembered():
        return _my_tasks(user)


def _my_tasks(user):
    """
    What is the signed-in clinician's to do — theirs alone (owner decision
    2026-11-05), overdue first. Each item says why it is theirs (`why`):

    - "Your client": outstanding work on a client in their caseload
      (apps.client_registry.views.caseload_patients — the same definition
      as My Caseload).
    - "Assigned to you": a task (CareTask) given to them by name.
    - "Your team · <role>": a task given to a team whose role they hold and
      not yet taken by a person.
    - "Decision for you": a co-signature or approval addressed to them.

    A task that is already listed for one of their clients is not listed twice.
    """
    import re

    from apps.client_registry.views import caseload_patients

    from . import plan_extras
    from .models import CareTask

    now = timezone.now()
    out = []
    listed_tasks = set()
    task_key = re.compile(r"^(?:triage:task:|legal:)(.+)$")
    for patient in caseload_patients(user):
        for item in patient_items(patient, now):
            match = task_key.match(item["key"])
            if match:
                listed_tasks.add(match.group(1))
            out.append(
                {
                    **item,
                    "patient_id": str(patient.pk),
                    "patient": patient.get_full_name(),
                    "why": "Your client",
                }
            )

    # Results of tests I ordered for a client outside my caseload, waiting for a
    # prescriber (owner decision 2026-11-30: the orderer is told and sees them).
    from . import labs

    listed_keys = {i["key"] for i in out}
    for r in labs.awaiting_acknowledgement_ordered_by(user):
        if f"lab:{r.pk}" in listed_keys:
            continue
        patient = r.lab_order.encounter.patient
        out.append(
            {
                "key": f"lab:{r.pk}",
                "category": "Labs",
                "text": labs.acknowledge_text(r),
                "link": f"/clinical/clients/{patient.pk}/interventions?module=blood_work",
                "due_at": r.validated_at or r.recorded_at,
                "overdue": False,
                "patient_id": str(patient.pk),
                "patient": patient.get_full_name(),
                "why": "You ordered it",
            }
        )

    open_tasks = (
        CareTask.objects.filter(
            completed_at__isnull=True,
            status__in=CareTask.OPEN_STATUSES,
        )
        .filter(
            Q(episode__status__in=EpisodeOfCare.OPEN_STATUSES)
            | Q(
                episode__isnull=True,
                triage_encounter__episode__status__in=EpisodeOfCare.OPEN_STATUSES,
            )
            | Q(episode__isnull=True, patient__episodes__isnull=True)
        )
        .select_related("patient")
    )
    from .task_teams import owner_q, user_teams

    assigned = [(t, "Assigned to you") for t in open_tasks.filter(assignee=user)]
    team = [
        (t, f"Your team · {t.owner}")
        for t in open_tasks.filter(assignee__isnull=True).filter(owner_q(user_teams(user)))
    ]
    for task, why in assigned + team:
        if str(task.pk) in listed_tasks:
            continue
        listed_tasks.add(str(task.pk))
        out.append(
            {
                "key": f"caretask:{task.pk}",
                "category": "Task",
                "text": task.action_label,
                "link": task_link(task),
                "due_at": task.due_at,
                "overdue": bool(task.due_at and task.due_at < now),
                "patient_id": str(task.patient_id),
                "patient": task.patient.get_full_name(),
                "why": why,
            }
        )

    # Care-plan actions this clinician is responsible for (care_plan_delivery).
    from . import care_plan_delivery

    for item in care_plan_delivery.my_interventions(user, now):
        out.append(item)
    from . import care_plan_review

    out.extend(care_plan_review.reviews_due(user, now))
    out.extend(care_plan_delivery.goals_to_close(user, now))
    out.extend(care_plan_delivery.ready_for_discharge(user, now))
    from apps.ipd_ward import handover

    out.extend(handover.to_acknowledge(user, now))
    from apps.ipd_ward import ward_day

    out.extend(ward_day.my_activities(user, now))

    for req, kind in plan_extras.inbox(user):
        out.append(
            {
                "key": f"cosign:{req.pk}",
                "category": "Decisions",
                "text": req.what,
                "due_at": req.requested_at,
                "overdue": False,
                "patient_id": str(req.patient_id),
                "patient": req.patient.get_full_name(),
                "kind": kind,
                "why": "Decision for you",
            }
        )
    from . import legal_status

    for ls in legal_status.awaiting_decision(user):
        category = legal_status.TEMPLATE_CATEGORY[ls.pending_application.template_id].lower()
        out.append(
            {
                "key": f"legal-decision:{ls.pk}",
                "category": "Decisions",
                "text": f"Admission decision — {category} application",
                "due_at": ls.pending_application.signed_at,
                "overdue": False,
                "patient_id": str(ls.patient_id),
                "patient": ls.patient.get_full_name(),
                "kind": "admission_decision",
                "why": "Decision for you",
            }
        )
    out.sort(key=lambda i: (not i["overdue"], i["due_at"] or now))
    return out


def ward_board():
    """One row per current inpatient: what a charge nurse scans at handover."""
    from apps.ipd_ward.models import Admission

    from .services import CURRENT_ADMISSION_STATUSES

    now = timezone.now()
    rows = []
    admissions = Admission.objects.filter(status__in=CURRENT_ADMISSION_STATUSES).select_related(
        "patient", "bed__ward"
    )
    for adm in admissions:
        patient = adm.patient
        vitals = list(
            episode_scope.in_current_episode(
                VitalSigns.objects.filter(encounter__patient=patient), patient, "encounter__episode"
            ).order_by("-recorded_at")[:2]
        )
        ews_now = ews.from_vital(vitals[0]) if vitals else None
        trend = None
        if len(vitals) == 2 and ews_now:
            before = ews.from_vital(vitals[1])
            trend = (
                "rising"
                if ews_now["score"] > before["score"]
                else "improving" if ews_now["score"] < before["score"] else "steady"
            )
        obs = iv.observation_state(patient)
        scales = {s["instrument"]: s["latest"] for s in withdrawal.overview(patient) if s["latest"]}
        mdt = (
            episode_scope.in_current_episode(
                MdtReview.objects.filter(patient=patient, held_at__isnull=True),
                patient,
                "care_plan__episode",
            )
            .order_by("scheduled_for")
            .first()
        )
        soon = [
            i
            for i in patient_items(patient, now)
            if i["due_at"] and i["due_at"] <= now + timedelta(minutes=60)
        ]
        rows.append(
            {
                "patient_id": str(patient.pk),
                "patient": patient.get_full_name(),
                "bed": adm.bed.bed_number if adm.bed_id else "",
                "ward": adm.bed.ward.name if adm.bed_id else "",
                "day": (
                    facility_time.local_date(now) - facility_time.local_date(adm.admitted_at)
                ).days
                + 1,
                "legal_status": adm.get_admission_type_display(),
                "observation": obs["level"]["display"] if obs["level"] else "",
                "ews": ews_now["label"] if ews_now else "",
                "ews_trend": trend,
                "withdrawal": {
                    k: {"score": v["score"], "band": v["band"]} for k, v in scales.items()
                },
                "next_mdt": mdt.scheduled_for if mdt else None,
                "due_within_hour": len(soon),
            }
        )
    return rows
