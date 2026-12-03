"""
New permission records.registration (2026-12-03, owner's decision): the Client
Registry and registration open only to holders, as every other module opens only
to its permission's holders (apps.accounts.module_access). Until now anyone
signed in could open them.

Given to every role that had a reason to use the registry, so nobody who used it
loses it: the Front Desk and Records Officer definitions and copies, and every
role (custom ones included) that records clinical care, merges records or
prepares administrative documents. An Org Admin can give it to any other role.
"""

from django.db import migrations
from django.db.models import Q

CODENAME = "records.registration"
ROLE_KEYS = ("front_desk", "records_officer")
USED_THE_REGISTRY = (
    "clinical.care.record",
    "records.identity.merge",
    "documents.administrative",
)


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
    roles = Role.objects.filter(
        Q(system_key__in=ROLE_KEYS) | Q(permissions__codename__in=USED_THE_REGISTRY)
    ).distinct()
    for role in roles:
        role.permissions.add(perm)


def backwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    apps.get_model("accounts", "Permission").objects.filter(codename=CODENAME).delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0030_signature_specimen")]

    operations = [migrations.RunPython(forwards, backwards)]
