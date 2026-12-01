"""
An allergy may be coded to a Kenya Core active ingredient (the drug index's
INGREDIENT rows, loaded by dha_interop 0009). Optional and additive: every
existing record keeps its free-text substance and has no code.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("client_registry", "0025_appointment_message_consent"),
        ("dha_interop", "0009_kenya_core_terminology"),
    ]

    operations = [
        migrations.AddField(
            model_name="allergyrecord",
            name="substance_code",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="dha_interop.nationaldrugindex",
            ),
        ),
    ]
