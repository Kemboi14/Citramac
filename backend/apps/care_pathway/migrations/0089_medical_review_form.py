from django.db import migrations, models

# The medical review form (owner decision 2026-12-28), served (guide.md §4
# "Terminology is served"). Local codes. VERIFY: SNOMED CT mappings before any
# are emitted in FHIR.
VALUESETS = (
    (
        "medical-review-reason",
        "Medical review — reason",
        [
            ("ADMISSION", "Admission"),
            ("PHYSICAL_SYMPTOMS", "Physical symptoms"),
            ("ABNORMAL_VITALS", "Abnormal vital signs"),
            ("WITHDRAWAL_INTOXICATION", "Withdrawal or intoxication"),
            ("INJURY", "Injury"),
            ("MEDICINE_SIDE_EFFECT", "Medicine side effect"),
            ("ROUTINE_MONITORING", "Routine monitoring"),
        ],
    ),
    (
        "medical-review-physical-cause",
        "Medical review — physical cause",
        [
            ("LIKELY", "Likely"),
            ("UNLIKELY", "Unlikely"),
            ("NOT_YET_KNOWN", "Not yet known"),
        ],
    ),
    (
        "medical-review-outcome",
        "Medical review — outcome",
        [
            ("FIT_FOR_CARE_HERE", "Fit for care here"),
            ("TREAT_AND_RE_REVIEW", "Treat and re-review"),
            ("TRANSFER", "Transfer"),
        ],
    ),
)


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    for valueset_id, title, concepts in VALUESETS:
        valueset, _ = LocalValueSet.objects.get_or_create(id=valueset_id, defaults={"title": title})
        for order, (code, display) in enumerate(concepts):
            LocalConcept.objects.get_or_create(
                valueset=valueset, code=code, defaults={"display": display, "order": order}
            )


def unseed(apps, schema_editor):
    apps.get_model("care_pathway", "LocalValueSet").objects.filter(
        id__in=[v[0] for v in VALUESETS]
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("care_pathway", "0088_safety_plan_deferral")]

    operations = [
        migrations.AddField(
            model_name="interventionrecord",
            name="medical_review",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AlterField(
            model_name="interventionrecord",
            name="next_action",
            field=models.TextField(blank=True),
        ),
        migrations.RunPython(seed, unseed),
    ]
