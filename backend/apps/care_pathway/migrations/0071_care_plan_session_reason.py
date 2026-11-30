from django.db import migrations


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    valueset = LocalValueSet.objects.filter(id="follow-up-reason").first()
    if valueset is None:
        return
    last = LocalConcept.objects.filter(valueset=valueset).count()
    LocalConcept.objects.get_or_create(
        valueset=valueset,
        code="CARE_PLAN_SESSION",
        defaults={"display": "Care-plan session", "order": last},
    )


def unseed(apps, schema_editor):
    apps.get_model("care_pathway", "LocalConcept").objects.filter(
        valueset_id="follow-up-reason", code="CARE_PLAN_SESSION"
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("care_pathway", "0070_care_plan_goals_and_delivery")]

    operations = [migrations.RunPython(seed, unseed)]
