from django.db import migrations

# Served drop-downs for the laboratory workflow (guide.md §4 "Terminology is
# served"). Both are HL7 code systems read from hl7.fhir.r4.core 4.0.1:
# request-priority (R4 ServiceRequest.priority) and v2-0490 (specimen reject
# reason, R4 Specimen.status unsatisfactory). The lists are written out here,
# as in apps.lims.models, so the migration stays reproducible.
PRIORITY = (
    "lab-order-priority",
    "Laboratory order priority",
    [("routine", "Routine"), ("urgent", "Urgent"), ("asap", "ASAP"), ("stat", "STAT")],
)
REJECT = (
    "specimen-reject-reason",
    "Specimen reject reason",
    [
        ("EX", "Expired"),
        ("QS", "Quantity not sufficient"),
        ("RA", "Missing patient ID number"),
        ("RB", "Broken container"),
        ("RC", "Clotting"),
        ("RD", "Missing collection date"),
        ("RE", "Missing patient name"),
        ("RH", "Hemolysis"),
        ("RI", "Identification problem"),
        ("RM", "Labeling"),
        ("RN", "Contamination"),
        ("RP", "Missing phlebotomist ID"),
        ("RR", "Improper storage"),
        ("RS", "Name misspelling"),
    ],
)


def seed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    for valueset_id, title, concepts in (PRIORITY, REJECT):
        valueset, _ = LocalValueSet.objects.get_or_create(id=valueset_id, defaults={"title": title})
        for order, (code, display) in enumerate(concepts):
            LocalConcept.objects.get_or_create(
                valueset=valueset, code=code, defaults={"display": display, "order": order}
            )


def unseed(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalValueSet.objects.filter(id__in=[PRIORITY[0], REJECT[0]]).delete()


class Migration(migrations.Migration):
    dependencies = [("care_pathway", "0075_merge_20261130_1306")]

    operations = [migrations.RunPython(seed, unseed)]
