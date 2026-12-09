from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("client_registry", "0033_allergy_criticality")]

    operations = [
        migrations.AddField(
            model_name="attachment",
            name="sha256",
            field=models.CharField(blank=True, editable=False, max_length=64),
        )
    ]
