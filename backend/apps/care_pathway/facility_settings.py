"""
Tenant settings from the clinical meeting of 2026-12-18 (item 33):

- **Waiting areas.** Where a client waits at triage ("Where the person
  waits", served set `triage-v4-location`) follows each facility's own layout.
  The Org Admin can rename or hide the standard areas and add their own; the
  served list is the platform's, overlaid with the organisation's. Standard
  codes keep their meaning: `WARD_BED` still counts as an admission being
  considered (triage_v5.admission_considered). An area in use stays readable on
  signed records after it is hidden.
- **Default patient category.** The category (Outpatient, Inpatient,
  Post-treatment support) a newly registered client starts with.

Organisational configuration, not clinical content. FHIR: the waiting area
stays the triage `Observation` value it already is, its `display` the
facility's wording, with `code` from the local set (custom codes start
`AREA_`). Every change is audited.
"""

import re

from rest_framework.exceptions import ValidationError

LOCATION_SET = "triage-v4-location"
MAX_AREAS = 30
CUSTOM_PREFIX = "AREA_"


def _standard():
    from .models import LocalConcept

    return list(
        LocalConcept.objects.filter(valueset_id=LOCATION_SET, active=True)
        .order_by("id")
        .values_list("code", "display")
    )


def waiting_areas(org, include_hidden=False):
    """[{"code", "display", "active", "standard"}] for this organisation."""
    standard = _standard()
    codes = {code for code, _ in standard}
    configured = {a["code"]: a for a in (org.waiting_areas or []) if a.get("code")}
    out = [
        {
            "code": code,
            "display": (configured.get(code) or {}).get("display") or display,
            "active": (configured.get(code) or {}).get("active", True),
            "standard": True,
        }
        for code, display in standard
    ]
    out += [
        {
            "code": a["code"],
            "display": a["display"],
            "active": a.get("active", True),
            "standard": False,
        }
        for a in org.waiting_areas or []
        if a.get("code") and a["code"] not in codes
    ]
    return out if include_hidden else [a for a in out if a["active"]]


def labels_for(org):
    """(set, code) → display for every area, hidden ones too (signed records)."""
    if org is None:
        return {}
    return {(LOCATION_SET, a["code"]): a["display"] for a in waiting_areas(org, True)}


def _slug(display):
    return CUSTOM_PREFIX + (re.sub(r"[^A-Z0-9]+", "_", display.upper()).strip("_")[:40] or "X")


def clean_waiting_areas(rows, previous=None):
    """Validated [{"code", "display", "active"}] from the Org Admin's list. A
    custom area saved before and left out of the list is kept, hidden: records
    that name it keep the facility's wording (an area is hidden, never deleted)."""
    if not isinstance(rows, list):
        raise ValidationError({"waiting_areas": "Send a list of areas."})
    if len(rows) > MAX_AREAS:
        raise ValidationError({"waiting_areas": f"At most {MAX_AREAS} areas."})
    standard = {code for code, _ in _standard()}
    out, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValidationError({"waiting_areas": "Each area needs a name."})
        display = str(row.get("display") or "").strip()
        if not display or len(display) > 80:
            raise ValidationError(
                {"waiting_areas": "Each area needs a name of up to 80 characters."}
            )
        code = str(row.get("code") or "").strip()
        if code and code not in standard and not code.startswith(CUSTOM_PREFIX):
            raise ValidationError({"waiting_areas": f"Unknown area code {code}."})
        code = code or _slug(display)
        if code in seen:
            raise ValidationError({"waiting_areas": f"“{display}” is listed twice."})
        seen.add(code)
        out.append({"code": code, "display": display, "active": bool(row.get("active", True))})
    for kept in previous or []:
        code = kept.get("code")
        if code and code.startswith(CUSTOM_PREFIX) and code not in seen:
            seen.add(code)
            out.append({"code": code, "display": kept.get("display") or code, "active": False})
    if out and not any(a["active"] for a in out) and not (standard - seen):
        raise ValidationError({"waiting_areas": "Keep at least one waiting area in use."})
    return out


def clean_default_category(value):
    from apps.client_registry.models import Patient

    value = (value or "").strip()
    if value and value not in dict(Patient.CARE_TYPE_CHOICES):
        raise ValidationError({"default_patient_category": "Unknown patient category."})
    return value


def payload(org, can_edit):
    from apps.client_registry.models import Patient

    return {
        "waiting_areas": waiting_areas(org, include_hidden=True),
        "default_patient_category": org.default_patient_category,
        "patient_categories": [{"code": c, "display": d} for c, d in Patient.CARE_TYPE_CHOICES],
        "changed_by": org.facility_settings_changed_by,
        "changed_at": org.facility_settings_changed_at,
        "can_edit": can_edit,
    }
