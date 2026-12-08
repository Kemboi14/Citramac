# Allergy records are branch-owned and active suspected records cannot be duplicated.

import django.db.models.deletion
from django.db import migrations, models


def backfill_branch(apps, schema_editor):
    AllergyRecord = apps.get_model("client_registry", "AllergyRecord")
    EpisodeOfCare = apps.get_model("care_pathway", "EpisodeOfCare")
    for record in (
        AllergyRecord.objects.filter(branch__isnull=True).select_related("patient").iterator()
    ):
        branch_id = None
        episode = (
            EpisodeOfCare.objects.filter(patient_id=record.patient_id)
            .exclude(branch_id=None)
            .order_by("-period_start")
            .first()
        )
        if episode is not None:
            branch_id = episode.branch_id
        elif record.patient.registration_branch_id:
            branch_id = record.patient.registration_branch_id
        if branch_id:
            AllergyRecord.objects.filter(pk=record.pk).update(branch_id=branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ("client_registry", "0034_allergy_status_suspected"),
        ("care_pathway", "0083_allergy_review_action"),
    ]

    operations = [
        migrations.AddField(
            model_name="allergyrecord",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="tenancy.branch",
            ),
        ),
        migrations.RunPython(backfill_branch, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="allergyrecord",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    suspected=True,
                    verification_status="UNCONFIRMED",
                    clinical_status="ACTIVE",
                ),
                fields=("patient", "substance"),
                name="uniq_active_suspected_allergy",
            ),
        ),
    ]
