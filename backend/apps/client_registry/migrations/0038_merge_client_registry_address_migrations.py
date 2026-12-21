from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("client_registry", "0036_structured_address_power_of_attorney"),
        ("client_registry", "0037_patientaddress"),
    ]

    operations = [
        migrations.AlterField(
            model_name="patient",
            name="address_format",
            field=models.CharField(
                blank=True,
                choices=[
                    ("LOCAL", "Kenya (PO Box, town and county)"),
                    ("INTERNATIONAL", "International"),
                ],
                max_length=16,
            ),
        ),
    ]
