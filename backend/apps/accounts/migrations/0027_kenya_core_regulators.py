"""
Practitioner regulators are Kenya Core's kenya-regulatory-body bodies
(dha_interop/terminology/KENYA_CORE.md): CPB is labelled with Kenya Core's
display, and the bodies Kenya Core lists that were missing are added. Choices
only — no column or stored value changes.
"""

from django.db import migrations, models

REGULATOR_CHOICES = [
    ("KMPDC", "Kenya Medical Practitioners and Dentists Council (KMPDC)"),
    ("COC", "Clinical Officers Council (COC)"),
    ("NCK", "Nursing Council of Kenya (NCK)"),
    ("CPB", "Kenya Counsellors and Psychologists Board (KCPB)"),
    ("PPB", "Pharmacy and Poisons Board (PPB)"),
    ("KMLTTB", "Kenya Medical Laboratory Technicians and Technologists Board (KMLTTB)"),
    ("OTCK", "Occupational Therapy Council of Kenya"),
    ("PCK", "Physiotherapy Council of Kenya"),
    ("KNDI", "Kenya Nutritionists and Dietitians Institute (KNDI)"),
    ("RBK", "Radiographers Board of Kenya (RBK)"),
    ("KEHSPC", "Kenya Environmental Health and Sanitation Practitioners Council (KEHSPC)"),
    ("KMTC", "Kenya Medical Training College (KMTC)"),
    ("OTHER", "Other (name it)"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0026_practitioner_documents"),
    ]

    operations = [
        migrations.AlterField(
            model_name="practitionercredential",
            name="regulator",
            field=models.CharField(blank=True, choices=REGULATOR_CHOICES, max_length=8),
        ),
        migrations.AlterField(
            model_name="practitionercredentialitem",
            name="regulator",
            field=models.CharField(blank=True, choices=REGULATOR_CHOICES, max_length=8),
        ),
    ]
