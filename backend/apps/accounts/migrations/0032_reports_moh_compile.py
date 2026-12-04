"""
New permission reports.moh.compile (guide.md 2026-12-04): the MOH 204 / 240
registers and the MOH 705A / 705B summaries. Given to the Records Officer
definition and every organisation's copy of it; an Org Admin can give it to
any other role (and always holds the access itself).
"""

from django.db import migrations

CODENAME = "reports.moh.compile"
ROLE_KEYS = ("records_officer",)


def _bypass_rls(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")


def forwards(apps, schema_editor):
    from apps.accounts.catalogue import PERMISSIONS

    _bypass_rls(schema_editor)
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    _, module, label, description, scope, _ = next(p for p in PERMISSIONS if p[0] == CODENAME)
    perm, _ = Permission.objects.update_or_create(
        codename=CODENAME,
        defaults={"label": label, "description": description, "module": module, "scope": scope},
    )
    for role in Role.objects.filter(system_key__in=ROLE_KEYS):
        role.permissions.add(perm)


def backwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    apps.get_model("accounts", "Permission").objects.filter(codename=CODENAME).delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0031_records_registration")]

    operations = [migrations.RunPython(forwards, backwards)]
