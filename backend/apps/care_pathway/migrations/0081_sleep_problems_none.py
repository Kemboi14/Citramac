from django.db import migrations

VALUESET = "intake-sleep-problems"


def forwards(apps, schema_editor):
    from apps.care_pathway.intake_schema import option_valuesets

    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    title, concepts = option_valuesets()[VALUESET]
    valueset, _ = LocalValueSet.objects.get_or_create(id=VALUESET, defaults={"title": title})
    for order, (code, display) in enumerate(concepts):
        LocalConcept.objects.update_or_create(
            valueset=valueset,
            code=code,
            defaults={"display": display, "order": order, "active": True},
        )


def backwards(apps, schema_editor):
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    LocalConcept.objects.filter(valueset_id=VALUESET, code="NONE").update(active=False)


class Migration(migrations.Migration):
    """Sleep problems: "None" can be recorded (2026-12-07)."""

    dependencies = [("care_pathway", "0080_allergy_criticality_valueset")]
    operations = [migrations.RunPython(forwards, backwards)]
