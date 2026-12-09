"""A depot given in clinic is a MAR entry with no admission: it carries its
patient and the visit's encounter instead. Existing entries take their patient
from their admission."""

import django.db.models.deletion
from django.db import migrations, models


def _bypass_rls(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")


def backfill_patient(apps, schema_editor):
    _bypass_rls(schema_editor)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "UPDATE ipd_ward_medicationadministration m SET patient_id = a.patient_id "
            "FROM ipd_ward_admission a WHERE m.admission_id = a.id AND m.patient_id IS NULL"
        )
        # Fire the deferred FK checks now, or the NOT NULL change below fails
        # with "pending trigger events".
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [
        ("ipd_ward", "0015_mar_allergy_override_reason"),
        ("clinical_encounter", "0017_prescription_course_and_depot"),
        ("client_registry", "0035_allergy_branch_and_dedup"),
    ]

    operations = [
        migrations.AddField(
            model_name="medicationadministration",
            name="patient",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="client_registry.patient",
            ),
        ),
        migrations.AddField(
            model_name="medicationadministration",
            name="encounter",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="clinical_encounter.encounter",
            ),
        ),
        migrations.AlterField(
            model_name="medicationadministration",
            name="admission",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="mar_entries",
                to="ipd_ward.admission",
            ),
        ),
        migrations.RunPython(backfill_patient, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="medicationadministration",
            name="patient",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="client_registry.patient",
            ),
        ),
    ]
