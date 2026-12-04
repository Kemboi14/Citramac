from django.db import migrations, models


class Migration(migrations.Migration):
    """AllergyRecord.criticality → AllergyIntolerance.criticality (guide.md 2026-12-04).
    Blank on existing rows: never derived from severity."""

    dependencies = [
        ("client_registry", "0032_branch_isolation_backfill"),
    ]

    operations = [
        migrations.AddField(
            model_name="allergyrecord",
            name="criticality",
            field=models.CharField(blank=True, max_length=20),
        ),
    ]
