"""
Backfill for branch isolation of clients (guide.md 2026-12-03).

A client's registration branch is taken from their earliest episode of care,
else their earliest encounter, else their earliest appointment; in an
organisation with a single branch, that branch. A client none of these reaches
keeps no registration branch and stays visible across the organisation until
they are brought into a branch or open an episode at one.

Client-level clinical records written before today take the branch of their
own episode (care_pathway 0077) where they have one, else of the client's
episode that had started when they were written (the latest such episode),
else the client's registration branch. Nothing else is changed.
"""

from django.db import migrations

STAMPED_TABLES = [
    "care_pathway_assessmentattempt",
    "care_pathway_assessmenttooldecision",
    "care_pathway_capacityassessment",
    "care_pathway_clinicalalert",
    "care_pathway_clinicalfinding",
    "care_pathway_cosignrequest",
    "care_pathway_interventionrecord",
    "care_pathway_naloxonesupply",
    "care_pathway_oatenrolment",
    "care_pathway_observationentry",
    "care_pathway_observationlevelchange",
    "care_pathway_observerhandover",
    "care_pathway_outcomescore",
    "care_pathway_restrictivepracticeepisode",
    "care_pathway_riskproposal",
    "care_pathway_safetyplan",
    "care_pathway_therapyepisode",
    "care_pathway_visitconsent",
    "client_registry_attachment",
    "documents_partysignature",
    "mhp_program_biopsychosocialassessment",
    "mhp_program_clinicalreview",
    "mhp_program_psychotherapysession",
    "mhp_program_sudrehabplan",
    "mhp_program_supervisionrequest",
]

REGISTRATION_SQL = """
UPDATE client_registry_patient p SET registration_branch_id = s.branch_id FROM (
    SELECT DISTINCT ON (patient_id) patient_id, branch_id FROM care_pathway_episodeofcare
    WHERE branch_id IS NOT NULL ORDER BY patient_id, period_start
) s WHERE p.id = s.patient_id AND p.registration_branch_id IS NULL;

UPDATE client_registry_patient p SET registration_branch_id = s.branch_id FROM (
    SELECT DISTINCT ON (patient_id) patient_id, branch_id FROM clinical_encounter_encounter
    WHERE branch_id IS NOT NULL ORDER BY patient_id, created_at
) s WHERE p.id = s.patient_id AND p.registration_branch_id IS NULL;

UPDATE client_registry_patient p SET registration_branch_id = s.branch_id FROM (
    SELECT DISTINCT ON (patient_id) patient_id, branch_id FROM client_registry_appointment
    WHERE branch_id IS NOT NULL ORDER BY patient_id, created_at
) s WHERE p.id = s.patient_id AND p.registration_branch_id IS NULL;

UPDATE client_registry_patient p SET registration_branch_id = b.id
FROM tenancy_branch b
WHERE p.registration_branch_id IS NULL AND b.organization_id = p.organization_id
  AND (SELECT count(*) FROM tenancy_branch o WHERE o.organization_id = p.organization_id) = 1;
"""

# Tables that carry their own episode since care_pathway 0077.
EPISODE_TABLES = {
    "care_pathway_assessmentattempt",
    "care_pathway_assessmenttooldecision",
    "care_pathway_capacityassessment",
    "care_pathway_cosignrequest",
    "care_pathway_interventionrecord",
    "care_pathway_naloxonesupply",
    "care_pathway_oatenrolment",
    "care_pathway_observationentry",
    "care_pathway_observationlevelchange",
    "care_pathway_observerhandover",
    "care_pathway_outcomescore",
    "care_pathway_restrictivepracticeepisode",
    "care_pathway_riskproposal",
    "care_pathway_safetyplan",
    "care_pathway_therapyepisode",
    "care_pathway_visitconsent",
}

OWN_EPISODE = """(SELECT e.branch_id FROM care_pathway_episodeofcare e WHERE e.id = t.episode_id),
    """

RECORD_SQL = """
UPDATE {table} t SET branch_id = COALESCE(
    {own_episode}    (SELECT e.branch_id FROM care_pathway_episodeofcare e
     WHERE e.patient_id = t.patient_id AND e.branch_id IS NOT NULL
       AND e.period_start <= t.created_at
     ORDER BY e.period_start DESC LIMIT 1),
    (SELECT p.registration_branch_id FROM client_registry_patient p WHERE p.id = t.patient_id)
) WHERE t.branch_id IS NULL AND t.patient_id IS NOT NULL;
"""


def backfill(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        # The tables are RLS-forced: read and write every organisation's rows.
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
        cursor.execute(REGISTRATION_SQL)
        for table in STAMPED_TABLES:
            cursor.execute(
                RECORD_SQL.format(
                    table=table, own_episode=OWN_EPISODE if table in EPISODE_TABLES else ""
                )
            )


class Migration(migrations.Migration):
    dependencies = [
        ("client_registry", "0031_branch_isolation"),
        ("care_pathway", "0079_branch_isolation"),
        ("documents", "0007_branch_isolation"),
        ("mhp_program", "0012_branch_isolation"),
    ]

    # Reversing leaves the backfilled values; the columns go with 0031 / care_pathway 0079.
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
