"""
Branch regulators: Kenya Core's kenya-regulatory-body bodies are added beside
KMPDC, NACADA and PPB (dha_interop/terminology/KENYA_CORE.md). Choices only — no
column or stored value changes.
"""

from django.db import migrations, models

REGULATOR_CHOICES = [
    ("KMPDC", "Kenya Medical Practitioners and Dentists Council (KMPDC)"),
    ("NACADA", "NACADA"),
    ("PPB", "Pharmacy and Poisons Board (PPB)"),
    ("NCK", "Nursing Council of Kenya (NCK)"),
    ("COC", "Clinical Officers Council (COC)"),
    ("KMLTTB", "Kenya Medical Laboratory Technicians and Technologists Board (KMLTTB)"),
    ("OTCK", "Occupational Therapy Council of Kenya"),
    ("PCK", "Physiotherapy Council of Kenya"),
    ("KNDI", "Kenya Nutritionists and Dietitians Institute (KNDI)"),
    ("CPB", "Kenya Counsellors and Psychologists Board (KCPB)"),
    ("RBK", "Radiographers Board of Kenya (RBK)"),
    ("KEHSPC", "Kenya Environmental Health and Sanitation Practitioners Council (KEHSPC)"),
    ("KMTC", "Kenya Medical Training College (KMTC)"),
    ("OTHER", "Other (name it)"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0023_branch_regulatory_records"),
    ]

    operations = [
        migrations.AlterField(
            model_name="branchregulatoryrecord",
            name="regulator",
            field=models.CharField(choices=REGULATOR_CHOICES, max_length=8),
        ),
    ]
