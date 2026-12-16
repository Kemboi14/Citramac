from django.db import migrations

OLD_DESCRIPTION = "Pharmacy and dispensing. Has no permissions until an Org Admin gives it some."
NEW_DESCRIPTION = (
    "Pharmacy and dispensing. Starts with permission to dispense medication; additional "
    "permissions may be assigned by an Org Admin."
)


def _bypass_rls(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")


def forwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    Role = apps.get_model("accounts", "Role")
    Role.objects.filter(system_key="pharmacist", description=OLD_DESCRIPTION).update(
        description=NEW_DESCRIPTION
    )


def backwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    Role = apps.get_model("accounts", "Role")
    Role.objects.filter(system_key="pharmacist", description=NEW_DESCRIPTION).update(
        description=OLD_DESCRIPTION
    )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0033_supervisor_standard_role"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
