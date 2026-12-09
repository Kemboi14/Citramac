from django.db import migrations, models


def encrypt_existing_identifiers(apps, schema_editor):
    from apps.client_registry.identifier_crypto import blind_index, encrypt_identifier

    Patient = apps.get_model("client_registry", "Patient")
    EmergencyContact = apps.get_model("client_registry", "EmergencyContact")

    for patient in Patient.objects.all().iterator(chunk_size=500):
        updates = {}
        if patient.national_id:
            updates["national_id_encrypted"] = encrypt_identifier(patient.national_id)
            updates["national_id_index"] = blind_index(patient.national_id)
            updates["national_id"] = ""
        if patient.passport_number:
            updates["passport_number_encrypted"] = encrypt_identifier(patient.passport_number)
            updates["passport_number_index"] = blind_index(patient.passport_number)
            updates["passport_number"] = ""
        if updates:
            Patient.objects.filter(pk=patient.pk).update(**updates)

    for contact in EmergencyContact.objects.all().iterator(chunk_size=500):
        if contact.id_number:
            EmergencyContact.objects.filter(pk=contact.pk).update(
                id_number_encrypted=encrypt_identifier(contact.id_number),
                id_number_index=blind_index(contact.id_number),
                id_number="",
            )


def reverse_encrypted_identifiers(apps, schema_editor):
    Patient = apps.get_model("client_registry", "Patient")
    EmergencyContact = apps.get_model("client_registry", "EmergencyContact")

    from apps.tenancy.crypto import decrypt_value

    for patient in Patient.objects.all().iterator(chunk_size=500):
        updates = {
            "national_id": decrypt_value(patient.national_id_encrypted),
            "passport_number": decrypt_value(patient.passport_number_encrypted),
            "national_id_encrypted": "",
            "national_id_index": "",
            "passport_number_encrypted": "",
            "passport_number_index": "",
        }
        Patient.objects.filter(pk=patient.pk).update(**updates)

    for contact in EmergencyContact.objects.all().iterator(chunk_size=500):
        EmergencyContact.objects.filter(pk=contact.pk).update(
            id_number=decrypt_value(contact.id_number_encrypted),
            id_number_encrypted="",
            id_number_index="",
        )


class Migration(migrations.Migration):
    dependencies = [
        ("client_registry", "0034_attachment_sha256"),
        ("client_registry", "0035_allergy_branch_and_dedup"),
    ]

    operations = [
        migrations.AddField(model_name="patient", name="national_id_encrypted", field=models.TextField(blank=True)),
        migrations.AddField(model_name="patient", name="national_id_index", field=models.CharField(blank=True, db_index=True, max_length=64)),
        migrations.AddField(model_name="patient", name="passport_number_encrypted", field=models.TextField(blank=True)),
        migrations.AddField(model_name="patient", name="passport_number_index", field=models.CharField(blank=True, db_index=True, max_length=64)),
        migrations.AddField(model_name="emergencycontact", name="id_number_encrypted", field=models.TextField(blank=True)),
        migrations.AddField(model_name="emergencycontact", name="id_number_index", field=models.CharField(blank=True, db_index=True, max_length=64)),
        migrations.RunPython(encrypt_existing_identifiers, reverse_encrypted_identifiers),
    ]
