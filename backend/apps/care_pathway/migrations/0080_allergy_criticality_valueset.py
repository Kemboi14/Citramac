from django.db import migrations

# AllergyIntolerance.criticality, served (guide.md §4 "Terminology is served").
# HL7 allergy-intolerance-criticality, read from hl7.fhir.r4.core 4.0.1
# (CodeSystem-allergy-intolerance-criticality.json, system
# http://hl7.org/fhir/allergy-intolerance-criticality). Written out here so the
# migration stays reproducible; no local code is added.
CRITICALITY = (
    "allergy-criticality",
    "Allergy criticality (risk of a future serious reaction)",
    [
        ("low", "Low Risk"),
        ("high", "High Risk"),
        ("unable-to-assess", "Unable to Assess Risk"),
    ],
)


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    valueset_id, title, concepts = CRITICALITY
    valueset, _ = LocalValueSet.objects.get_or_create(id=valueset_id, defaults={"title": title})
    for order, (code, display) in enumerate(concepts):
        LocalConcept.objects.get_or_create(
            valueset=valueset, code=code, defaults={"display": display, "order": order}
        )


def unseed(apps, schema_editor):
    apps.get_model("care_pathway", "LocalValueSet").objects.filter(id=CRITICALITY[0]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("care_pathway", "0079_branch_isolation"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
