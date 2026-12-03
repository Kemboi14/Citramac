"""
LOINC codes — the only place in the code base where a LOINC code is written
down (guide.md §6). Everything that emits or stores one imports it from here.

Every code below was confirmed by a live `CodeSystem/$lookup` against HL7's
public terminology server (https://tx.fhir.org/r4), which answered with the
display, the LOINC version and the status recorded here. A code that the
lookup did not confirm is not in this module; it is listed in
`UNCONFIRMED_LAB_INDEX` (with what the lookup said) or kept local by its user.
How to re-check, add a code and the licence terms: `LOINC.md` beside this file.
Re-checked in full on 2026-12-02 (every code below, same displays, all ACTIVE
in 2.83); test_terminology.py holds them to LOINC's check digit.

Nothing emits these yet: using one in a FHIR resource is a mapping decision
made per resource (guide.md §7), recorded in guide.md when it is made.

Displays are copied exactly as the server returned them — HL7's validator
compares them. LOINC is free to use with attribution (`NOTICE`, from the R4
specification's LOINC page, hl7.org/fhir/R4/loinc.html §"Copyright Issues").
Codes whose instrument has its own copyright carry it in
`third_party_copyright`, as the lookup returned it.

Not in this module because no LOINC code was found (searched 2026-11-09):
PHQ-A, PAWSS, CIWA-Ar, COWS. Never in it: the CITRAMAC recovery index (a
project-made index) and the unnamed licensed cognitive screen (a code depends
on which instrument a facility licenses). See `instruments.INSTRUMENTS`.
"""

import re
from dataclasses import dataclass

SYSTEM = "http://loinc.org"
VERSION = "2.83"
CHECKED_ON = "2026-12-02"
CHECKED_WITH = "https://tx.fhir.org/r4/CodeSystem/$lookup?system=http://loinc.org&code=<code>"

NOTICE = (
    "This content LOINC® is copyright © 1995 Regenstrief Institute, Inc. and the LOINC "
    "Committee, and available at no cost under the license at http://loinc.org/terms-of-use"
)

# LOINC codes are digits, a hyphen and a mod-10 check digit.
CODE_FORMAT = re.compile(r"^[1-9][0-9]{0,6}-[0-9]$")


@dataclass(frozen=True)
class Loinc:
    code: str
    display: str  # exactly as tx.fhir.org returned it
    loinc_class: str  # the CLASS property returned with it
    third_party_copyright: str = ""
    status: str = "ACTIVE"
    version: str = VERSION
    checked_on: str = CHECKED_ON

    def coding(self):
        """The FHIR Coding (as a dict) for this code."""
        return {"system": SYSTEM, "code": self.code, "display": self.display}


def check_digit(stem):
    """LOINC's mod-10 check digit for the part of a code before the hyphen."""
    total = 0
    for position, char in enumerate(reversed(stem)):
        digit = int(char)
        if position % 2 == 0:
            digit *= 2
            digit = digit // 10 + digit % 10
        total += digit
    return (10 - total % 10) % 10


def is_well_formed(code):
    if not CODE_FORMAT.match(code or ""):
        return False
    stem, digit = code.split("-")
    return check_digit(stem) == int(digit)


_PFIZER = (
    "Copyright © Pfizer Inc. All rights reserved. Developed by Drs. Robert L. Spitzer, "
    "Janet B.W. Williams, Kurt Kroenke and colleagues, with an educational grant from Pfizer "
    "Inc. No permission required to reproduce, translate, display or distribute."
)
_WHO_AUDIT = "Copyright © 2001 World Health Organization. Used with permission."
_CAMH = "Copyright © 1982 Center for Addiction and Mental Health. Used with permission."
_CSSRS = "© 2011 Dr. Kelly Posner, first author of the scale. Used with permission"
_EPDS = (
    "Copyright © The Royal College of Psychiatrists The Edinburgh Postnatal Depression Scale "
    "may be photocopied by individual researchers or clinicians for their own use without "
    "seeking permission from the publishers. The scale must be copied in full and all copies "
    "must acknowledge the following source: Cox, J.L., Holden, J.M., & Sagovsky, R. (1987). "
    "Detection of postnatal depression. Development of the 10-item Edinburgh Postnatal "
    "Depression Scale. British Journal of Psychiatry, 150, 782-786. Written permission must "
    "be obtained from the Royal College of Psychiatrists for copying and distribution to "
    "others or for republication (in print, online or by any other medium)."
)
_MDQ = "Copyright 2002 © Dr. Robert Hirschfeld. Used with permission."

# ── Assessment instruments (panel = the whole instrument, total = its score) ──
PHQ9_PANEL = Loinc(
    "44249-1", "PHQ-9 quick depression assessment panel [Reported.PHQ]", "PANEL.SURVEY.PHQ", _PFIZER
)
PHQ9_TOTAL = Loinc(
    "44261-6",
    "Patient Health Questionnaire 9 item (PHQ-9) total score [Reported]",
    "SURVEY.PHQ",
    _PFIZER,
)
GAD7_PANEL = Loinc(
    "69737-5", "Generalized anxiety disorder 7 item (GAD-7)", "PANEL.SURVEY.PHQ", _PFIZER
)
GAD7_TOTAL = Loinc(
    "70274-6",
    "Generalized anxiety disorder 7 item (GAD-7) total score [Reported.PHQ]",
    "SURVEY.PHQ",
    _PFIZER,
)
AUDIT_PANEL = Loinc(
    "72110-0", "Alcohol Use Disorder Identification Test [AUDIT]", "PANEL.SURVEY.GNHLTH", _WHO_AUDIT
)
AUDIT_TOTAL = Loinc("75624-7", "Total score [AUDIT]", "SURVEY.GNHLTH", _WHO_AUDIT)
AUDITC_PANEL = Loinc(
    "72109-2",
    "Alcohol Use Disorder Identification Test - Consumption [AUDIT-C]",
    "PANEL.SURVEY.GNHLTH",
)
AUDITC_TOTAL = Loinc("75626-2", "Total score [AUDIT-C]", "SURVEY.GNHLTH")
DAST10_PANEL = Loinc(
    "82666-9", "Drug Abuse Screening Test-10 [DAST-10]", "PANEL.SURVEY.DAST", _CAMH
)
DAST10_TOTAL = Loinc("82667-7", "Total score [DAST-10]", "SURVEY.DAST", _CAMH)
PCL5_PANEL = Loinc(
    "101697-1",
    "Post traumatic stress disorder checklist - civilian version DSM-5 [PCL-5]",
    "PANEL.SURVEY.MTLHLTH",
)
# LOINC's time aspect for this score is one month — the PCL-5's own "past month".
PCL5_TOTAL = Loinc("101698-9", "PTSD PCL-5 score [PCL-5]", "SURVEY.MTLHLTH")
CSSRS_SCREENER_RECENT = Loinc(
    "93373-9",
    "Columbia - suicide severity rating scale screener - recent [C-SSRS]",
    "PANEL.SURVEY.CSSRS",
    _CSSRS,
)
EPDS_PANEL = Loinc(
    "71354-5", "Edinburgh Postnatal Depression Scale [EPDS]", "PANEL.SURVEY.EPDS", _EPDS
)
EPDS_TOTAL = Loinc("99046-5", "Total score [EPDS]", "SURVEY.EPDS")
MDQ_PANEL = Loinc("85102-2", "Mood Disorder Questionnaire [MDQ]", "PANEL.SURVEY.MTLHLTH", _MDQ)
# Confirmed to exist, but not emitted: whether LOINC's MDQ total is the part-1
# count of "yes" answers that `instruments` records is not confirmed (VERIFY).
MDQ_TOTAL = Loinc("84773-1", "Total score [MDQ]", "SURVEY.MTLHLTH", _MDQ)

# ── Vital signs (R4 vital-signs profile "magic values", hl7.org/fhir/R4/observation-vitalsigns.html) ──
VITAL_SIGNS_PANEL = Loinc(
    "85353-1",
    "Vital signs, weight, height, head circumference, oxygen saturation and BMI panel",
    "PANEL.VITALS",
)
HEART_RATE = Loinc("8867-4", "Heart rate", "HRTRATE.ATOM")
RESPIRATORY_RATE = Loinc("9279-1", "Respiratory rate", "RESP.ATOM")
BLOOD_PRESSURE_PANEL = Loinc(
    "85354-9", "Blood pressure panel with all children optional", "PANEL.VITALS"
)
SYSTOLIC_BP = Loinc("8480-6", "Systolic blood pressure", "BP.ATOM")
DIASTOLIC_BP = Loinc("8462-4", "Diastolic blood pressure", "BP.ATOM")
BODY_TEMPERATURE = Loinc("8310-5", "Body temperature", "BDYTMP.ATOM")
# The profile's required code. 59408-5 (by pulse oximetry) MAY be added, but the
# method is not recorded with our measurements, so it is not emitted.
OXYGEN_SATURATION = Loinc("2708-6", "Oxygen saturation in Arterial blood", "CHEM")
OXYGEN_SATURATION_PULSE_OXIMETRY = Loinc(
    "59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry", "PULM"
)
BODY_WEIGHT = Loinc("29463-7", "Body weight", "BDYWGT.ATOM")
BODY_HEIGHT = Loinc("8302-2", "Body height", "BDYHGT.ATOM")
BMI = Loinc("39156-5", "Body mass index (BMI) [Ratio]", "BDYWGT.ATOM")
# Not a vital sign in R4: a point-of-care laboratory Observation.
GLUCOSE_BLOOD_MOLES = Loinc("15074-8", "Glucose [Moles/volume] in Blood", "CHEM")
GLUCOSE_BLOOD_MASS = Loinc("2339-0", "Glucose [Mass/volume] in Blood", "CHEM")

# ── Document types (Composition.type / DocumentReference.type) ──
DISCHARGE_SUMMARY = Loinc("18842-5", "Discharge Summary", "DOC.ONTOLOGY")
REFERRAL_NOTE = Loinc("57133-1", "Referral Note", "DOC.ONTOLOGY")
PROGRESS_NOTE = Loinc("11506-3", "Progress Note", "DOC.ONTOLOGY")
PSYCHIATRY_NOTE = Loinc("28628-6", "Psychiatry Note", "DOC.ONTOLOGY")
ADDICTION_PSYCHIATRY_NOTE = Loinc("75423-4", "Addiction Psychiatry Note", "DOC.ONTOLOGY")

# ── Social history ──
HISTORY_ALCOHOL_USE = Loinc("11331-6", "History of Alcohol use", "H&P.HX")
HISTORY_OTHER_NONMEDICAL_DRUG_USE = Loinc(
    "11343-1", "History of Other nonmedical drug use", "H&P.HX"
)
# Confirmed, not emitted: its answer is a smoking status, which a substance-use
# entry ("Tobacco", how often, how taken) does not record (LOINC.md).
TOBACCO_SMOKING_STATUS = Loinc("72166-2", "Tobacco smoking status", "H&P.HX")

# ── Laboratory tests in the order catalogue (dha_interop.LoincCodeIndex) ──
CBC_PANEL = Loinc("58410-2", "CBC panel - Blood by Automated count", "PANEL.HEM/BC")
GLUCOSE_SERUM_PLASMA_MASS = Loinc("2345-7", "Glucose [Mass/volume] in Serum or Plasma", "CHEM")
AST = Loinc(
    "1920-8",
    "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
    "CHEM",
)
ALT = Loinc(
    "1742-6",
    "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
    "CHEM",
)
TSH = Loinc("3016-3", "Thyrotropin [Units/volume] in Serum or Plasma", "CHEM")
URINE_DRUGS_OF_ABUSE_PANEL = Loinc(
    "69739-1", "Drugs of abuse panel - Urine by Screen method", "PANEL.DRUG/TOX"
)
URINE_DRUGS_OF_ABUSE_5_PANEL = Loinc(
    "65750-2", "Drugs of abuse 5 panel - Urine by Screen method", "PANEL.DRUG/TOX"
)

# The order catalogue rows (dha_interop.LoincCodeIndex) these codes confirm.
LAB_INDEX = (
    CBC_PANEL,
    GLUCOSE_SERUM_PLASMA_MASS,
    AST,
    ALT,
    TSH,
    URINE_DRUGS_OF_ABUSE_PANEL,
    URINE_DRUGS_OF_ABUSE_5_PANEL,
)

# Seeded into LoincCodeIndex by dha_interop 0003 as an "illustrative stub" and
# answered "Unknown code ... in the CodeSystem 'http://loinc.org' version
# '2.83'" by the lookups on 2026-11-09 and 2026-12-02. Kept (lab orders may reference them),
# never orderable again, never emitted as LOINC.
UNCONFIRMED_LAB_INDEX = {
    "80271-4": "Toxicology panel",
    "3400-2": "Amphetamine [Presence] in Urine",
    "3428-3": "Cannabinoids [Presence] in Urine",
    "3457-2": "Opiates [Presence] in Urine",
    "35659-6": "Alcohol [Presence] in Urine",
}

# Looked up and found, but must never be used.
DO_NOT_USE = {
    "34789-8": "Returned as 'Deprecated Psychiatry Note' (status DEPRECATED) — use 28628-6.",
}

ALL = tuple(value for value in list(globals().values()) if isinstance(value, Loinc))
BY_CODE = {entry.code: entry for entry in ALL}


def get(code):
    """The confirmed entry for `code`, or None — never a guess."""
    return BY_CODE.get(code)
