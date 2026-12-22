"""
Signing a v4 triage (triage_v4.py) — the v4 counterpart of services.sign_triage.

What a signature writes, all inside one transaction:
- the TriageAssessment, locked, with the v4 recommendation, reasons, findings
  (each row stamped with time and recorder — AT-20) and RULES_VERSION;
- the priority on the TriageEncounter and the re-check time;
- clinical alerts (Flag) for every trigger, whatever the source (AT-08);
- the vital signs, with ACVPU consciousness and supplemental oxygen, into the
  shared VitalSigns store so the early-warning score is complete;
- the waiting-room observation level and named observer into the shared
  observation store (interventions.py);
- timed tasks: call-back, PEP / emergency-contraception decision, the
  duty-to-protect senior decision;
- co-signature requests: a priority downgrade by a clinician who cannot
  co-sign, and the duty-to-protect decision;
- an OVERRIDE audit entry whenever the clinician departs from the system
  recommendation (TRI-M-06, AT-05).
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.sysadmin_audit.audit import write_event
from apps.sysadmin_audit.models import AuditLogEntry

from . import episode_scope, facility_time, plan_extras, triage_rules
from . import triage_v4 as v4
from .models import (
    PRIORITY_ORDER,
    CareTask,
    ClinicalAlert,
    ObservationLevelChange,
    ObserverHandover,
    TriageEncounter,
)

CALLBACK_OWNER_LABELS = dict(v4.VALUESETS["triage-v4-callback-owner"][1])


def _error(problems):
    # No "detail" key: the project exception handler would collapse the dict to a
    # single message and drop the keys the screen uses to focus each item.
    return ValidationError(
        {
            "problems": [message for message, _key in problems],
            "missing_keys": [key for _message, key in problems],
        }
    )


@transaction.atomic
def sign_triage_v4(triage_encounter, user, payload, rules=v4):
    """`rules` is the rule-set module: triage_v4, or triage_v5 (same interface;
    a v5 signature also writes the shared clinical finding store)."""
    from . import findings, services

    # Lock first: an autosave or a second click waits, then sees it signed.
    triage_encounter.refresh_from_db(
        from_queryset=type(triage_encounter).objects.select_for_update()
    )
    if triage_encounter.status not in (
        TriageEncounter.STATUS_AWAITING,
        TriageEncounter.STATUS_IN_TRIAGE,
    ):
        raise ValidationError({"detail": "This triage has already been signed."})
    raw = payload.get("answers") or {}
    answers = rules.clean_answers(raw)  # X-08: hidden fields are never stored
    labels = services.concept_labels()
    if hasattr(rules, "withdrawal_reasons"):  # v5: names the approved assessments
        from . import approved_assessments

        result = rules.evaluate(answers, labels, approved_assessments.names())
    else:
        result = rules.evaluate(answers, labels)
    recommended = result["priority"]
    final = payload.get("final_priority") or answers.get("m_final_priority") or recommended
    if final not in PRIORITY_ORDER:
        raise ValidationError({"final_priority": "Select a final priority."})
    override = final != recommended
    reason = (payload.get("override_reason") or answers.get("m_override_reason") or "").strip()

    problems = rules.required_problems(answers) + rules.safety_problems(answers, final)
    if problems:
        raise _error(problems)
    if override and len(reason) < rules.OVERRIDE_REASON_MIN:
        # TRI-M-05 / AT-05: an override is blocked without a reason.
        raise _error(
            [
                (
                    "Override reason — why your clinical judgement differs (a full sentence)",
                    "m_override_reason",
                )
            ]
        )
    # Every task the signature raises is assigned to a named person first.
    plan = _plan(answers, labels, rules, triage_encounter)
    assignees, unassigned = _signing_assignees(
        triage_encounter, plan, payload.get("task_assignees")
    )
    if unassigned:
        raise _error(unassigned)
    if getattr(rules, "SCHEMA", "") == "v5":
        # Meeting 2026-12-18: a recommended priority assessment is completed or
        # assigned before triage is signed (priority_actions).
        from . import priority_actions

        pending = priority_actions.sign_problems(
            triage_encounter, answers, result.get("recommended_actions") or [], labels, plan
        )
        # An admission assessment already registered as a task (N is cleared
        # once registered) still asks for the belongings check.
        admission = triage_encounter.tasks.filter(action_code="admission_assessment").exists()
        pending += rules.belongings_problems(answers, admission=admission)
        pending += rules.recommendation_problems(answers)
        if pending:
            raise _error(pending)
        if not priority_actions.pending_recommendations(
            triage_encounter, result.get("recommended_actions") or [], labels, plan
        ):
            answers.pop(priority_actions.NOT_NEEDED_KEY, None)
    downgrade = triage_rules.PRIORITY_RANK[final] < triage_rules.PRIORITY_RANK[recommended]
    senior = plan_extras.can_cosign(user)

    now = timezone.now()
    by = services.user_display(user)
    answers["m_decision"] = "OVERRIDE" if override else "CONFIRM"
    answers["m_final_priority"] = final
    answers["m_override_reason"] = reason if override else ""
    if downgrade:
        answers["m_cosign"] = "self" if senior else "requested"
    else:
        answers.pop("m_cosign", None)

    assessment = services.save_triage_draft(triage_encounter, user, answers)
    assessment.findings = rules.stamp_findings(result["finding_items"], now.isoformat(), by)
    assessment.alerts = result["alerts"]
    assessment.recommendation = result["recommendation"]
    assessment.recommendation_reasons = result["reasons"]
    assessment.final_priority = final
    assessment.decision = answers["m_decision"]
    assessment.override_reason = answers["m_override_reason"]
    assessment.rules_version = rules.RULES_VERSION
    if assessment.version > 1:
        assessment.retriage_reason = triage_encounter.retriage_reason
    assessment.tasks_snapshot = [
        {**t, "created_at": t["created_at"].isoformat()}
        for t in triage_encounter.tasks.values("action_label", "owner", "status", "created_at")
    ]
    assessment.signed_at = now
    assessment.signed_by = user
    assessment.status = "COMPLETED"
    assessment.save()

    patient = triage_encounter.patient
    present = rules.present_of(answers) == "yes"
    triage_encounter.priority = final
    concern = (answers.get("c_concern") or "").strip()
    if concern:
        triage_encounter.presenting_concern = concern
        # Registration no longer asks the reason (QA, 2026-10-29): the episode's
        # presenting problems come from the first signed triage instead.
        episode = triage_encounter.episode
        if episode and not episode.presenting_problems:
            episode.presenting_problems = concern
            episode.save(update_fields=["presenting_problems"])
    triage_encounter.triage_version += 1
    triage_encounter.status = TriageEncounter.STATUS_COMPLETED
    triage_encounter.last_triaged_at = now
    triage_encounter.last_triaged_by = user
    # Quick re-checks are for a client who is here; a telephone triage has its
    # call-back / arrival task instead (mockup patientPending).
    triage_encounter.next_recheck_at = (
        triage_rules.recheck_due_after(final, now) if present else None
    )
    triage_encounter.save()

    encounter = triage_encounter.encounter
    if encounter.status != "CLOSED":
        encounter.status = "CLOSED"
        encounter.closed_at = now
        encounter.save(update_fields=["status", "closed_at", "updated_at"])

    active = set(
        ClinicalAlert.objects.filter(patient=patient, status="ACTIVE").values_list(
            "alert_code", flat=True
        )
    )
    for alert in result["alerts"]:
        if alert["code"] not in active:
            ClinicalAlert.objects.create(
                organization_id=patient.organization_id,
                patient=patient,
                alert_code=alert["code"],
                label=alert["label"],
                source_assessment=assessment,
                raised_at=now,
                raised_by=user,
            )

    if hasattr(rules, "domain_findings"):
        findings.record_from_triage(assessment, rules.domain_findings(answers, labels), user, now)
    if present:
        _record_vitals(encounter, user, answers, now)
        _record_observation(patient, user, answers, assessment.version, labels)
    _create_tasks(triage_encounter, user, plan, assignees, final)
    _link_signing_tasks(triage_encounter, user)
    if answers.get("m_consent") == "yes" and triage_encounter.tasks.exists():
        # Meeting 2026-12-18: further assessment agreed — the assessment fee,
        # topped up from the day's consultation (entry_fees).
        from . import entry_fees

        entry_fees.charge_assessment(patient, triage_encounter.episode, user, now)
    if any(spec["focus"] == "DUTY_TO_PROTECT" for spec in plan):
        plan_extras.request_cosign(
            patient,
            user,
            "DUTY_TO_PROTECT",
            "Duty to protect — decide on informing the named person / police",
            "TriageAssessment",
            assessment.id,
        )
    services.apply_triage_allergies(patient, answers, user)

    if downgrade and not senior:
        plan_extras.request_cosign(
            patient,
            user,
            "TRIAGE_DOWNGRADE",
            f"Triage downgrade {recommended} → {final} (triage v{assessment.version}): {reason}"[
                :300
            ],
            "TriageAssessment",
            assessment.id,
        )
    if override:
        write_event(
            assessment.organization_id,
            AuditLogEntry.ACTION_UPDATE,
            "care_pathway.triageassessment",
            assessment.id,
            {
                "event": "OVERRIDE",
                "system_priority": recommended,
                "final_priority": final,
                "reason": reason,
                "rules_version": rules.RULES_VERSION,
                "clinician": by,
                "at": now.isoformat(),
                "cosign": answers.get("m_cosign", ""),
            },
        )
    return assessment


def _record_vitals(encounter, user, answers, now):
    from apps.triage.models import VitalSigns

    values = {}
    for key, (field, _ews) in v4.VITALS.items():
        raw = (answers.get(key) or "").strip() if isinstance(answers.get(key), str) else ""
        if raw:
            number = float(raw)
            values[field] = (
                round(number, 1)
                if field in ("temperature_c", "blood_glucose_mmol")
                else int(round(number))
            )
    acvpu = answers.get("acvpu") if answers.get("acvpu") in v4.ACVPU_SCORED else ""
    o2 = answers.get("v_o2")
    if not values and not acvpu:
        return None
    # v5 records when they were measured and where they come from.
    measured = v4.parse_local_datetime(answers.get("v_measured_at"))
    return VitalSigns.objects.create(
        organization_id=encounter.organization_id,
        encounter=encounter,
        recorded_by=user,
        recorded_at=measured or now,
        source=answers.get("v_source") or "",
        consciousness=acvpu,
        supplemental_o2=(o2 == "supplemental") if o2 else None,
        **values,
    )


def _record_observation(patient, user, answers, version, labels):
    level = answers.get("safety_obs") or ""
    if level:
        current = episode_scope.in_current_episode(
            ObservationLevelChange.objects.filter(patient=patient), patient
        ).first()
        if not current or current.level != level:
            where = answers.get("safety_location") or ""
            reason = f"Set at triage v{version}"
            if where:
                reason += f" — waits in: {labels.get(('triage-v4-location', where), where)}"
            ObservationLevelChange.objects.create(
                organization_id=patient.organization_id,
                patient=patient,
                level=level,
                reason=reason[:400],
                changed_by=user,
            )
    observer = (answers.get("safety_observer") or "").strip()
    if observer:
        current = ObserverHandover.objects.filter(patient=patient).first()
        if not current or current.observer_name != observer:
            ObserverHandover.objects.create(
                organization_id=patient.organization_id,
                patient=patient,
                observer_name=observer[:150],
                observer_gender=(answers.get("safety_observer_gender") or "")[:10],
                recorded_by=user,
            )


ASSIGNEE_KEY = "task_assignee_{}"


def signing_tasks(answers, labels, rules=v4, te=None):
    """The tasks a signature of these (cleaned) answers will raise, in order:
    [{"focus", "label", "role", "due_at", "priority"}]. Each one needs a named
    assignee before the triage can be signed (task_assignees). `role` is who
    usually does it — shown as guidance, never stored as the owner.

    A psychiatric review already raised for this triage encounter is not raised
    again (_signing_assignees), so it is not listed (meeting 2026-12-18: no
    duplicate tasks in the sign-off dialog)."""
    from . import psychiatric_review, triage_psychiatric_review

    once = (psychiatric_review.FOCUS, triage_psychiatric_review.FOCUS)
    return [
        {
            "focus": spec["focus"],
            "label": spec["label"],
            "role": spec["role"],
            "due_at": spec["due"].isoformat() if spec["due"] else None,
            "priority": spec["priority"],
        }
        for spec in _plan(answers, labels, rules, te)
        if not (te is not None and spec["focus"] in once and _existing(te, spec["focus"]))
    ]


def _section_n_codes(answers, te):
    """Section N actions ticked now or already registered as tasks for `te`."""
    codes = set(answers.get("n_actions") or [])
    if te is not None and te.pk:
        codes |= set(
            te.tasks.filter(focus_type="")
            .exclude(status="CANCELLED")
            .values_list("action_code", flat=True)
        )
    return codes


def _plan(answers, labels, rules, te=None):
    from . import psychiatric_review, triage_psychiatric_review

    # Meeting 2026-12-18 (no duplicate tasks): an urgent medical review the
    # clinician has ticked or registered in Section N is not raised again by H.
    # (A Section N psychiatric review is reused by H's — triage_psychiatric_review.)
    section_n = _section_n_codes(answers, te)

    flags = answers.get("flags") or []
    # v4 flags, or the v5 answers that open the same detail blocks.
    gbv = "gbv_72h" in flags or answers.get("i_sv_recent") == "yes"
    duty = "homicidal_named" in flags or answers.get("e_named") == "yes"
    plan = []

    def add(focus, label, role, due=None, priority="urgent", reasons=None):
        plan.append(
            {
                "focus": focus,
                "label": label[:255],
                "role": role,
                "due": due,
                "priority": priority,
                "reasons": reasons or [],
            }
        )

    if v4.present_of(answers) == "no" and answers.get("r_disposition") == "callback":
        due = v4.parse_local_datetime(answers.get("r_callback_at"))
        informant = labels.get(
            ("triage-informant", answers.get("b_informant") or "client"), "caller"
        )
        add(
            "TRIAGE_CALLBACK",
            f"Call back ({informant}) — telephone triage",
            CALLBACK_OWNER_LABELS.get(answers.get("r_callback_owner"), "Triage nurse"),
            due,
        )
    if gbv:
        closes = v4.pep_deadline(answers)
        add(
            "PEP_EC_DECISION",
            f"PEP & emergency-contraception decision — window closes "
            f"{facility_time.local_format(closes) if closes else '—'}",
            "Clinician on duty",
            closes,
            "asap",
        )
    # v5 H — the next step chosen for an acute medical concern.
    step = answers.get("h_next")
    withdrawal = rules.withdrawal_reasons(answers) if hasattr(rules, "withdrawal_reasons") else []
    if step == "urgent_medical_review" and "urgent_medical_review" not in section_n:
        add(
            "URGENT_MEDICAL_REVIEW",
            "Urgent medical review — acute medical concern",
            "Medical officer on duty",
            priority="asap",
        )
    elif step == "psychiatric_review" and not withdrawal:
        # One psychiatric review: the withdrawal review below, when its
        # criteria are met, is that review.
        focus = (
            triage_psychiatric_review.FOCUS
            if getattr(rules, "SCHEMA", "") == "v5"
            else "URGENT_PSYCHIATRIC_REVIEW"
        )
        add(
            focus,
            "Psychiatric review",
            "Psychiatry on duty",
        )
    elif step == "refer_out":
        add(
            "EXTERNAL_REFERRAL",
            f"Refer to {answers.get('h_refer_facility') or 'another facility'} — acute medical "
            "concern",
            "Triage clinician",
            priority="asap",
        )
    if duty:
        add(
            "DUTY_TO_PROTECT",
            "Duty to protect — senior decision on informing the named person / police",
            "Senior clinician",
            priority="asap",
        )
    if withdrawal:
        add(
            psychiatric_review.FOCUS,
            psychiatric_review.label(withdrawal),
            psychiatric_review.OWNER,
            priority="",
            reasons=withdrawal,
        )
    return plan


def _existing(te, focus):
    from . import psychiatric_review, triage_psychiatric_review

    if focus == psychiatric_review.FOCUS:
        # One review per triage encounter, in any status (psychiatric_review.request).
        # An open Section N psychiatric review becomes it on signing
        # (_adoptable_review), so it is not raised or assigned again.
        return psychiatric_review.for_triage(te) or _adoptable_review(te)
    if focus == triage_psychiatric_review.FOCUS:
        return triage_psychiatric_review.for_triage(te)
    return CareTask.objects.filter(
        triage_encounter=te, focus_type=focus, status__in=("INITIATED", "PENDING")
    ).first()


def _adoptable_review(te):
    """The open Section N "Psychiatric review" for this triage, which becomes
    the withdrawal review when that is due (meeting 2026-12-18: the withdrawal
    review is the one psychiatric review raised)."""
    from . import triage_psychiatric_review

    task = triage_psychiatric_review.for_triage(te)
    return task if task and task.status in CareTask.OPEN_STATUSES else None


def _signing_assignees(te, plan, chosen):
    """{focus: {"id", "name"}} for every planned task, or the problems to fix.
    A task that already exists with an assignee keeps them unless another
    person is picked; a psychiatric review already raised is not raised again."""
    from . import psychiatric_review, task_assignees, triage_psychiatric_review

    chosen = chosen if isinstance(chosen, dict) else {}
    out, problems = {}, []
    for spec in plan:
        focus = spec["focus"]
        existing = _existing(te, focus)
        if focus in (psychiatric_review.FOCUS, triage_psychiatric_review.FOCUS) and existing:
            continue
        picked = task_assignees.resolve(te.organization_id, te, chosen.get(focus))
        if picked:
            out[focus] = picked
        elif not (existing and existing.assignee_id):
            problems.append(
                (f"Assign “{spec['label']}” to a named person", ASSIGNEE_KEY.format(focus))
            )
    return out, problems


def _link_signing_tasks(te, user):
    """Meeting 2026-12-18 (care plan showed only three of the recommended
    tasks): tasks raised by the signature itself — urgent medical review,
    psychiatric reviews, referral — join the episode's care plan like the
    Section N tasks do (triage_care_plan.link_registered_tasks). Tasks with a
    coded outcome are never completed by the care plan
    (triage_care_plan.PLAN_COMPLETABLE_FOCUS)."""
    from . import triage_care_plan

    tasks = te.tasks.filter(
        care_plan_activity__isnull=True,
        status__in=CareTask.OPEN_STATUSES,
        action_code__in=list(triage_care_plan.TRIAGE_TO_PLAN),
    ).exclude(focus_type="")
    if tasks:
        triage_care_plan.link_registered_tasks(te, [(t, []) for t in tasks], user)


def _create_tasks(te, user, plan, assignees, final):
    """Raise (or bring up to date) each planned task with its assignee, and tell
    each newly assigned person."""
    from . import psychiatric_review, task_notify, triage_psychiatric_review

    triage_psychiatric_review.set_final_priority(te, final)
    for spec in plan:
        focus = spec["focus"]
        person = assignees.get(focus)
        if focus == triage_psychiatric_review.FOCUS:
            if person is None:
                continue
            task, created = triage_psychiatric_review.register(
                te, user, person, "INITIATED", spec["label"]
            )
            if created:
                task_notify.tasks_assigned(te, [task], user, assignee_id=person["id"])
            continue
        if focus == psychiatric_review.FOCUS:
            if person is None:
                # Already raised for this triage encounter, or the Section N
                # review registered for it becomes the withdrawal review.
                if psychiatric_review.for_triage(te) is None:
                    section_n = _adoptable_review(te)
                    if section_n is not None:
                        psychiatric_review.adopt(section_n, user, spec["reasons"], final)
                continue
            task = psychiatric_review.request(te, user, spec["reasons"], final, "triage", person)
            task_notify.tasks_assigned(te, [task], user, assignee_id=person["id"])
            continue
        due = spec["due"]
        task = _existing(te, focus)
        if task:
            changed = []
            if task.due_at != due:
                task.due_at = due
                changed.append("due_at")
            if task.action_label != spec["label"]:
                task.action_label = spec["label"]
                changed.append("action_label")
            newly = person is not None and str(task.assignee_id) != person["id"]
            if newly:
                task.assignee_id = person["id"]
                task.owner = person["name"][:150]
                changed += ["assignee", "owner"]
            if changed:
                task.save(update_fields=changed + ["updated_at"])
            if newly:
                task_notify.tasks_assigned(te, [task], user, assignee_id=person["id"])
            continue
        task = CareTask.objects.create(
            organization_id=te.organization_id,
            patient=te.patient,
            triage_encounter=te,
            action_code=focus.lower(),
            action_label=spec["label"],
            owner=person["name"][:150],
            assignee_id=person["id"],
            status="INITIATED",
            created_by=user,
            priority=spec["priority"] or "urgent",
            due_at=due,
            focus_type=focus,
        )
        task_notify.tasks_assigned(te, [task], user, assignee_id=person["id"])
