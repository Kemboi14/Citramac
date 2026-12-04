"""
FHIR R4 view of a stored MOH 705 summary — read-time from the snapshot.

Same mapping as the NACADA and Clinical reports (apps.mhp_program.nacada_fhir):
one summary `MeasureReport`, reporter = the branch, one `group` per section,
one `stratifier` per breakdown, plus a `Provenance` for who compiled it. The
counts are exact, so no stratum carries data-absent-reason. No patient data and
no EpisodeOfCare hook.

The Measure canonical and the indicator / breakdown / row code systems are
local (`urn:citramac:`). VERIFY with the county HRIO / KHIS: whether MOH
publishes a Measure or code list for MOH 705. The ICD-11 rows carry the code as
text in a local row system, not the WHO ICD-11 system URI. The rows are a
tally, not a Condition.
"""

from apps.mhp_program import nacada_fhir

MEASURE_CANONICAL = "urn:citramac:measure:moh-705"
SYSTEMS = (
    "urn:citramac:codesystem:moh-705-indicator",
    "urn:citramac:codesystem:moh-705-stratifier",
    "urn:citramac:codesystem:moh-705-stratum",
)


def build_bundle(report_id, summary, generated_at, branch_id, compiled_by):
    return nacada_fhir.build_bundle(
        report_id,
        summary,
        generated_at,
        branch_id,
        compiled_by,
        measure=f"{MEASURE_CANONICAL}:{summary['report_code']}",
        systems=SYSTEMS,
    )


def bundle_for(report):
    return build_bundle(
        report.id,
        report.summary_data,
        report.compiled_at.isoformat(),
        report.branch_id,
        report.compiled_by.get_full_name() if report.compiled_by else None,
    )
