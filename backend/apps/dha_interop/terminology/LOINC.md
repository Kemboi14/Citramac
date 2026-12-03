# LOINC in CITRAMAC

`loinc.py` is the only place a LOINC code is written down (guide.md §6).

## Where each code comes from

Every code was confirmed by HL7's public terminology server:

    https://tx.fhir.org/r4/CodeSystem/$lookup?system=http://loinc.org&code=<code>

The display is copied exactly as the server returned it (HL7's validator
compares displays), with the LOINC version and status it reported. First
checked 2026-11-09; re-checked in full 2026-12-02: all codes ACTIVE in 2.83,
displays unchanged. The five `UNCONFIRMED_LAB_INDEX` stub codes were "Unknown
code" both times; 34789-8 is DEPRECATED (`DO_NOT_USE`).

## Adding a code

1. Look it up with the URL above. Only a code the server returns, with status
   ACTIVE, is added, with its display exactly as returned.
2. Add it to `loinc.py` with its CLASS and any third-party copyright the lookup
   returned. `test_terminology.py` checks the format and LOINC's check digit.
3. Using it in a FHIR resource is a separate decision, confirmed by the owner and
   recorded in guide.md (§7), with a published example run through HL7's validator.

## Licence

LOINC is free to use with attribution (`loinc.NOTICE`, the text the R4
specification gives at hl7.org/fhir/R4/loinc.html). Instruments with their own
copyright (PHQ-9, GAD-7, AUDIT, DAST-10, C-SSRS, EPDS, MDQ) carry it in
`third_party_copyright`; using the instrument itself is a separate licence
question for each facility.

The full LOINC Table File (loinc.org, needs a sign-in and licence acceptance)
is still awaited; when it arrives, codes can be checked against it as well.
