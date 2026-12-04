"""
MOH 705A / 705B — the outpatient morbidity summaries (guide.md 2026-12-04),
compiled from the outpatient visits (visits.py), never typed in.

MOH's own 705 line list, and its ICD → line mapping, have not been supplied.
So until they are, the diagnoses are tallied by WHO ICD-11 code with WHO's
title, and the report says so wherever it is shown. Replacing the rows with
MOH's lines is a new `DEFINITION`, and reports stored under this one keep it.
VERIFY with the county HRIO: the current 705A/705B templates and their ICD-11
mapping.

Counts are exact: these figures go to the Ministry, and a withheld tally can't
be added into county totals. There is no small-number suppression, unlike the
NACADA and Clinical reports. The snapshot still holds counts only, with no
names, identifiers or free text. A diagnosis whose ICD-11 code is under review
(the old stub list) is counted, but its code is not named.
"""

from apps.client_registry.models import Patient

from . import visits as visit_rules

DEFINITION = "moh705-icd11-2026-12-04"
DEFINITION_LABEL = (
    "Diagnoses tallied by WHO ICD-11 code — not yet matched to MOH's 705 lines, which have "
    "not been supplied"
)
GROUP_OF = {"MOH705A": visit_rules.UNDER_FIVE, "MOH705B": visit_rules.FIVE_AND_OVER}
TITLES = {
    "MOH705A": "MOH 705A — Outpatient morbidity summary, under 5 years",
    "MOH705B": "MOH 705B — Outpatient morbidity summary, 5 years and over",
}
# A FHIR code is never empty, so a missing value is its own row code.
NOT_RECORDED = "not-recorded"
ATTENDANCE_ROWS = [("NEW", "New"), ("REVISIT", "Revisit"), (NOT_RECORDED, "Not recorded")]

NOTES = [
    "Compiled from the outpatient visits recorded in the system. One visit is one client on one "
    "day at this branch, whatever the number of contacts. Visits while the client was admitted "
    "(ward rounds) are not counted.",
    "Counts are exact, with no small numbers withheld, and there are no names, identifiers or "
    "free text.",
    "Diagnoses are tallied by WHO ICD-11 code. MOH's 705 line list and its ICD mapping have not "
    "been supplied, so the rows are not MOH's tally lines. Check them with the county health "
    "records officer before entering them into KHIS.",
]


def exact(value):
    return {"value": value, "display": str(value), "masked": None}


def _rows(pairs):
    return [{"code": code, "label": label, **exact(value)} for code, label, value in pairs]


def _section(code, title, total_label, total, breakdowns=(), notes=()):
    return {
        "code": code,
        "title": title,
        "scope": "branch",
        "total_label": total_label,
        "total": exact(total),
        "breakdowns": [{"code": c, "title": t, "rows": _rows(pairs)} for c, t, pairs in breakdowns],
        "notes": list(notes),
    }


def _count(values, choices):
    counts = {code: 0 for code, _ in choices}
    for value in values:
        value = value or NOT_RECORDED
        counts[value] = counts.get(value, 0) + 1
    return [(code, label, counts[code]) for code, label in choices]


def _attendances(group):
    sexes = list(Patient.GENDER_CHOICES) + [(NOT_RECORDED, "Not recorded")]
    return _section(
        "attendances",
        "Outpatient attendances",
        "Outpatient visits in the month",
        len(group),
        [
            ("attendance", "By attendance", _count([v.attendance for v in group], ATTENDANCE_ROWS)),
            ("sex", "By sex", _count([v.patient.gender or "" for v in group], sexes)),
        ],
        notes=[
            "New or revisit is recorded by the health records officer on the MOH 204 register. "
            "A visit not yet marked is counted as Not recorded."
        ],
    )


def _diagnoses(group):
    from apps.dha_interop.models import IcdCodeIndex

    by_code, under_review, with_dx = {}, 0, 0
    for visit in group:
        codes, review = set(), False
        for dx in visit.diagnoses:
            if dx.needs_recoding:
                review = True
            else:
                codes.add(dx.icd11_code_id)
        if codes or review:
            with_dx += 1
        for code in codes:
            by_code[code] = by_code.get(code, 0) + 1
        under_review += review
    titles = dict(IcdCodeIndex.objects.filter(code__in=by_code).values_list("code", "description"))
    ranked = sorted(by_code.items(), key=lambda item: (-item[1], item[0]))
    pairs = [(code, f"{code} {titles.get(code, '')}".strip(), n) for code, n in ranked]
    if under_review:
        pairs.append(("under-review", "ICD-11 code under review (not named)", under_review))
    pairs.append(("none", "No diagnosis recorded", len(group) - with_dx))
    return _section(
        "diagnoses",
        "Diagnoses",
        "Visits with a diagnosis recorded",
        with_dx,
        [("icd11", "Visits by ICD-11 diagnosis", pairs)],
        notes=[
            "A visit with several diagnoses is counted once under each of them, so the rows "
            "add up to more than the total. A code recorded twice in one visit counts once. "
            "Ruled-out and entered-in-error diagnoses are not counted."
        ],
    )


def _left_out(all_visits):
    unknown = sum(1 for v in all_visits if v.age_group == visit_rules.AGE_UNKNOWN)
    return _section(
        "age-not-recorded",
        "Visits in neither 705A nor 705B",
        "Outpatient visits of clients with no age recorded",
        unknown,
        notes=[
            "These visits are listed on the MOH 204 register under 'Age not recorded'. "
            "Record the client's date of birth (or an estimated age) and compile again."
        ],
    )


def compile_report(organization, branch, report_code, start, end):
    """Runs inside the request's tenant and branch scope."""
    all_visits = visit_rules.visits(branch, start, end)
    group = [v for v in all_visits if v.age_group == GROUP_OF[report_code]]
    return {
        "definition": DEFINITION,
        "definition_label": DEFINITION_LABEL,
        "report_code": report_code,
        "title": TITLES[report_code],
        "organization_name": organization.name,
        "branch_name": branch.name,
        "mfl_code": branch.mfl_code,
        "khis_org_unit_uid": branch.khis_org_unit_uid,
        "county": branch.county,
        "sub_county": branch.sub_county,
        "ward": branch.admin_ward,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "sections": [_attendances(group), _diagnoses(group), _left_out(all_visits)],
        "notes": NOTES,
    }


def figures(summary):
    """The counts alone, to compare a stored snapshot with the records now."""
    return [
        (
            s["code"],
            s["total"]["value"],
            [(b["code"], [(r["code"], r["value"]) for r in b["rows"]]) for b in s["breakdowns"]],
        )
        for s in summary.get("sections", [])
    ]
