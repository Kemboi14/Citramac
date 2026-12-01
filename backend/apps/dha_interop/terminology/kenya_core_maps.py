"""
Local codes → Kenya Core concepts (KENYA_CORE.md, "Mapping tables").

Each map names the Kenya Core concept by its *display exactly as the package
publishes it*; the code and the CodeSystem URL are looked up in the vendored
package by that display (`kenya_core.codesystem_coding_by_display`), which fails
if the display is missing or shared by two concepts. So no Kenya Core code is
typed here, and a later package that renames or splits a concept breaks a test
instead of silently mapping to a neighbour.

Only unambiguous matches are mapped. A local code with no Kenya Core concept
whose display names the same thing stays local (it is simply absent here).
"""

from ..fhir_validation import kenya_core

# ── Medication route (care_pathway value set `medication-route`) ──
# Kenya Core has two route code systems with the same codes and displays:
# route-of-administration-cs (bound by kenya-core-allergyintolerance
# reaction.exposureRoute) and med-admin-route-cs (bound by no profile in 1.0.0).
# The one a Kenya Core profile actually binds is used. MedicationRequest is not
# profiled by Kenya Core 1.0.0, so Dosage.route keeps base R4's example binding;
# the Kenya Core coding is added beside the local one, never in place of it.
ROUTE_CODESYSTEM = "route-of-administration-cs"
ROUTE_LOCAL_SYSTEM = "urn:citramac:codesystem:medication-route"
ROUTE_TO_KENYA_CORE = {
    "ORAL": "Oral",
    "IM": "Intramuscular",
    "IV": "Intravenous",
    "SC": "Subcutaneous",
    "SL": "Sublingual",
}

# ── Regulators (accounts.PractitionerCredential / PractitionerCredentialItem,
#    tenancy.BranchRegulatoryRecord) → kenya-regulatory-body ──
# Keys are our stored values (max 8 characters). Every Kenya Core regulatory body
# has a key; NACADA (facility list) and OTHER have no Kenya Core concept and stay
# local. CPB was labelled "Counsellors and Psychologists Board"; Kenya Core's only
# counsellors-and-psychologists body is the KCPB below.
REGULATOR_CODESYSTEM = "kenya-regulatory-body"
LICENSING_BODY_EXTENSION = "licensing-body-extension"
REGULATOR_TO_KENYA_CORE = {
    "KMPDC": "Kenya Medical Practitioners and Dentists Council (KMPDC)",
    "NCK": "Nursing Council of Kenya (NCK)",
    "COC": "Clinical Officers Council (COC)",
    "PPB": "Pharmacy and Poisons Board (PPB)",
    "KMLTTB": "Kenya Medical Laboratory Technicians and Technologists Board (KMLTTB)",
    "OTCK": "Occupational Therapy Council of Kenya",
    "PCK": "Physiotherapy Council of Kenya",
    "KNDI": "Kenya Nutritionists and Dietitians Institute (KNDI)",
    "CPB": "Kenya Counsellors and Psychologists Board (KCPB)",
    "RBK": "Radiographers Board of Kenya (RBK)",
    "KEHSPC": "Kenya Environmental Health and Sanitation Practitioners Council (KEHSPC)",
    "KMTC": "Kenya Medical Training College (KMTC)",
}

# ── Allergy reaction (client_registry.AllergyRecord.severity, value set
#    `allergy-severity`) → manifestation-cs ──
# Only ANAPHYLAXIS maps: it is a manifestation, not a severity (MILD / MODERATE /
# SEVERE go to reaction.severity; UNKNOWN to nothing). The free-text `reaction`
# field is not coded.
MANIFESTATION_CODESYSTEM = "manifestation-cs"
SEVERITY_TO_MANIFESTATION = {"ANAPHYLAXIS": "Anaphylaxis"}


def _by_display(cs_id, display):
    return kenya_core.codesystem_coding_by_display(cs_id, display)


def route_coding(local_code):
    """Kenya Core coding for a `medication-route` code, or None (stays local)."""
    display = ROUTE_TO_KENYA_CORE.get(local_code)
    return _by_display(ROUTE_CODESYSTEM, display) if display else None


def regulator_coding(key):
    """Kenya Core kenya-regulatory-body coding for a stored regulator, or None."""
    display = REGULATOR_TO_KENYA_CORE.get(key)
    return _by_display(REGULATOR_CODESYSTEM, display) if display else None


def licensing_body_extension(key):
    """Kenya Core `licensing-body-extension` for Practitioner.qualification
    (practitioner-sha-ke), or None when the regulator has no Kenya Core code.
    The extension URL is read from the package."""
    coding = regulator_coding(key)
    if coding is None:
        return None
    return {
        "url": kenya_core.profile_url(LICENSING_BODY_EXTENSION),
        "valueCodeableConcept": {"coding": [coding], "text": coding["display"]},
    }


def manifestation_coding(severity):
    """manifestation-cs coding for an allergy severity code that is really a
    manifestation (ANAPHYLAXIS), or None."""
    display = SEVERITY_TO_MANIFESTATION.get(severity)
    return _by_display(MANIFESTATION_CODESYSTEM, display) if display else None


# ── Medication route text → local code ──
# Prescription and discharge lines store the route's display text (e.g.
# "Intramuscular (IM)"), not its code. The text is matched back to a local code
# only when it equals a code or a served display exactly (case-insensitive);
# anything else is not coded.


def local_route_code(text):
    from apps.care_pathway.interventions import ROUTE_VALUESET_ID, ROUTES
    from apps.care_pathway.models import LocalConcept

    wanted = (text or "").strip().lower()
    if not wanted:
        return None
    candidates = {code.lower(): code for code, _ in ROUTES}
    candidates.update({display.lower(): code for code, display in ROUTES})
    for code, display in LocalConcept.objects.filter(valueset_id=ROUTE_VALUESET_ID).values_list(
        "code", "display"
    ):
        candidates.setdefault(code.lower(), code)
        candidates.setdefault(display.lower(), code)
    return candidates.get(wanted)


def dosage_route(text):
    """FHIR Dosage.route for a stored route text: the Kenya Core coding (when the
    local code maps) plus the local coding, or None when the text is not a known
    route. The text is kept as written."""
    code = local_route_code(text)
    if code is None:
        return None
    from apps.care_pathway.interventions import ROUTES

    local_display = dict(ROUTES).get(code, text)
    codings = []
    kenya = route_coding(code)
    if kenya:
        codings.append(kenya)
    codings.append({"system": ROUTE_LOCAL_SYSTEM, "code": code, "display": local_display})
    return {"coding": codings, "text": text}
