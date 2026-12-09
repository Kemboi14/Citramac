from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("clinical_encounter", "0016_prescription_client_request_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="prescriptionitem",
            name="duration_days",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prescriptionitem",
            name="ends_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prescriptionitem",
            name="first_due_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="prescriptionitem",
            name="status",
            field=models.CharField(
                choices=[
                    ("active", "Active"),
                    ("on-hold", "On hold"),
                    ("stopped", "Stopped"),
                    ("entered-in-error", "Entered in error"),
                    ("completed", "Course complete"),
                ],
                default="active",
                max_length=20,
            ),
        ),
    ]
