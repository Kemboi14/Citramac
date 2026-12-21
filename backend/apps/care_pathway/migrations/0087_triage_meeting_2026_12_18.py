"""Triage options from the clinical meeting of 2026-12-18: orientation in four
options, "Parent" as its own information source, "Other" chaperone, the named
observer's role and the belongings-check items. Codes are kept; only labels
change, so signed triages keep their meaning."""

from django.db import migrations

CONCEPTS = {
    "triage-orientation": (
        "Orientation",
        [
            ("oriented", "Oriented to time, place and person"),
            ("partial", "Partially oriented"),
            ("disoriented", "Disoriented"),
            ("unable", "Unable to assess"),
        ],
    ),
    "triage-informant": (
        "Who is providing the information?",
        [
            ("client", "Client"),
            ("family", "Family"),
            ("parent", "Parent"),
            ("friend", "Friend"),
            ("police", "Police"),
            ("ambulance", "Ambulance"),
            ("healthcare_professional", "Healthcare professional"),
            ("employer_school", "Employer/school"),
            ("other", "Other"),
        ],
    ),
    "triage-v4-chaperone": (
        "Chaperone",
        [
            ("accepted", "Offered — accepted"),
            ("declined", "Offered — declined"),
            ("not_offered", "Not yet offered"),
            ("other", "Other"),
        ],
    ),
    "triage-observer-role": (
        "Named observer — role",
        [("staff", "Staff member"), ("family", "Family member"), ("other", "Other")],
    ),
    "triage-belongings-item": (
        "Items removed",
        [
            ("none", "None"),
            ("sharps", "Sharp objects (blades, razors, scissors)"),
            ("ligatures", "Belts, cords, laces or straps"),
            ("medicines", "Medicines"),
            ("substances", "Alcohol or other substances"),
            ("lighters", "Lighters or matches"),
            ("glass", "Glass items"),
            ("plastic_bags", "Plastic bags"),
            ("cables", "Phone chargers and cables"),
            ("other", "Other"),
        ],
    ),
}

OLD_LABELS = {
    ("triage-orientation", "oriented"): "Appears oriented",
    ("triage-orientation", "disoriented"): "Disoriented/confused",
    ("triage-informant", "family"): "Family/parent",
}
ADDED = {
    ("triage-orientation", "partial"),
    ("triage-informant", "parent"),
    ("triage-v4-chaperone", "other"),
}


def forwards(apps, schema_editor):
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    for valueset_id, (title, concepts) in CONCEPTS.items():
        valueset, _ = LocalValueSet.objects.get_or_create(id=valueset_id, defaults={"title": title})
        for order, (code, display) in enumerate(concepts):
            LocalConcept.objects.update_or_create(
                valueset=valueset,
                code=code,
                defaults={"display": display, "order": order, "active": True},
            )


def backwards(apps, schema_editor):
    LocalConcept = apps.get_model("care_pathway", "LocalConcept")
    for (valueset_id, code), display in OLD_LABELS.items():
        LocalConcept.objects.filter(valueset_id=valueset_id, code=code).update(display=display)
    for valueset_id, code in ADDED:
        LocalConcept.objects.filter(valueset_id=valueset_id, code=code).update(active=False)
    LocalConcept.objects.filter(
        valueset_id__in=("triage-observer-role", "triage-belongings-item")
    ).update(active=False)


class Migration(migrations.Migration):
    dependencies = [("care_pathway", "0086_therapy_course_type")]
    operations = [migrations.RunPython(forwards, backwards)]
