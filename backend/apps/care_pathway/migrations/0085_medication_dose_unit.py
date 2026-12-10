from django.db import migrations

# Served units for a structured dose (guide.md §4 "Terminology is served").
# UCUM codes and displays read from hl7.fhir.r4.core 4.0.1
# ValueSet-ucum-common.json (system http://unitsofmeasure.org). Only codes in
# that set; a dose in any other unit stays as text. No local code is added.
DOSE_UNITS = (
    "medication-dose-unit",
    "Dose unit (UCUM)",
    [
        ("mg", "milligram"),
        ("g", "gram"),
        ("ug", "microgram"),
        ("mL", "milliliter"),
        ("[iU]", "international unit"),
        ("mmol", "millimole"),
        ("meq", "milliequivalent"),
        ("{tbl}", "tablets"),
    ],
)


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    valueset_id, title, concepts = DOSE_UNITS
    valueset, _ = LocalValueSet.objects.get_or_create(id=valueset_id, defaults={"title": title})
    for order, (code, display) in enumerate(concepts):
        LocalConcept.objects.get_or_create(
            valueset=valueset, code=code, defaults={"display": display, "order": order}
        )


def unseed(apps, schema_editor):
    apps.get_model("care_pathway", "LocalValueSet").objects.filter(id=DOSE_UNITS[0]).delete()


class Migration(migrations.Migration):
    dependencies = [("care_pathway", "0084_allergy_review_task_dedup")]
    operations = [migrations.RunPython(seed, unseed)]
