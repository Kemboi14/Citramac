"""
Kenya Core medicines in the national drug index (terminology/KENYA_CORE.md).

Adds the code system, kind, active flag and source version to NationalDrugIndex,
then loads every generic product (generic-products-cs) and active ingredient
(active-components-cs) from the vendored ke.fhir.core package. Existing rows are
local entries (kind LOCAL, no code system) and are not rewritten.

Reverse removes the columns only; the loaded rows stay as plain index entries
(prescriptions may already reference them). Re-applying adopts them again,
because their name is exactly the Kenya Core display.
"""

from django.db import migrations, models


def load_kenya_core(apps, schema_editor):
    from apps.dha_interop.terminology.kenya_core_drugs import load

    stats = load(apps.get_model("dha_interop", "NationalDrugIndex"))
    for conflict in stats["conflicts"]:
        print(f"  Kenya Core drug index: {conflict}")


class Migration(migrations.Migration):
    dependencies = [
        ("dha_interop", "0008_icd11_mms_release"),
    ]

    operations = [
        migrations.AddField(
            model_name="nationaldrugindex",
            name="code_system",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="nationaldrugindex",
            name="kind",
            field=models.CharField(
                choices=[
                    ("PRODUCT", "Generic product"),
                    ("INGREDIENT", "Active ingredient"),
                    ("LOCAL", "Local entry"),
                ],
                default="LOCAL",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="nationaldrugindex",
            name="active",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="nationaldrugindex",
            name="source_version",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.RunPython(load_kenya_core, migrations.RunPython.noop),
    ]
