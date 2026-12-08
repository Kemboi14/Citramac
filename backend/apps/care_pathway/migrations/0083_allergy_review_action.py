# The "Allergy review" task action, raised when a clinician records a suspected
# allergy (allergy_review.py, guide.md 2026-12-08). Local code, served with the
# other task actions in `triage-action`.

from django.db import migrations


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    actions = LocalValueSet.objects.filter(id="triage-action").first()
    if actions:
        LocalConcept.objects.get_or_create(
            valueset=actions,
            code="allergy_review",
            defaults={
                "display": "Allergy review",
                "order": LocalConcept.objects.filter(valueset=actions).count(),
            },
        )


def unseed(apps, schema_editor):
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    CareTask = apps.get_model("care_pathway", "CareTask")
    if not CareTask.objects.filter(action_code="allergy_review").exists():
        LocalConcept.objects.filter(valueset_id="triage-action", code="allergy_review").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("care_pathway", "0082_intake_risk_tasks"),
        ("client_registry", "0034_allergy_status_suspected"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
