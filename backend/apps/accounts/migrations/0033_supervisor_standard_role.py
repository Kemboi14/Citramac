"""
Supervisor becomes a standard role again (owner, 2026-12-04), supervision-only:
Manage supervision requests and Receive risk alerts, nothing else, so it does
not open client records (Clinical Supervisor does).

- The starting definition holds exactly those two permissions.
- Every organisation without a Supervisor gets its own copy. An organisation
  that already has one (a legacy copy someone holds, or a custom role named
  "Supervisor") keeps it with its permissions, so nobody loses access.
"""

from django.db import migrations

KEY = "supervisor"
PERMISSIONS = ("clinical.supervision.manage", "clinical.risk_alerts.receive")
DESCRIPTION = (
    "Supervision only: takes, schedules and completes supervision requests and receives "
    "risk alerts. Does not open client records; Clinical Supervisor does. Organisations "
    "made before 2026-12-04 that already had a Supervisor role keep its permissions."
)
SCOPE_ORG_TEMPLATE = "ORG_TEMPLATE"


def _bypass_rls(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")


def forwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    Organization = apps.get_model("tenancy", "Organization")
    perms = list(Permission.objects.filter(codename__in=PERMISSIONS))
    definition = Role.objects.filter(organization__isnull=True, system_key=KEY).first()
    if definition is None:
        definition = Role.objects.create(
            name="Supervisor", scope=SCOPE_ORG_TEMPLATE, system_key=KEY
        )
    definition.description = DESCRIPTION
    definition.save(update_fields=["description"])
    definition.permissions.set(perms)
    for organization in Organization.objects.all():
        if Role.objects.filter(organization=organization, system_key=KEY).exists():
            continue
        named = Role.objects.filter(
            organization=organization, name__iexact="Supervisor", system_key=""
        ).first()
        if named is not None:
            named.system_key = KEY
            named.save(update_fields=["system_key"])
            continue
        role = Role.objects.create(
            organization=organization,
            name="Supervisor",
            scope=SCOPE_ORG_TEMPLATE,
            description=DESCRIPTION,
            system_key=KEY,
        )
        role.permissions.set(perms)


def backwards(apps, schema_editor):
    # Remove only the copies this made that nobody holds; the definition stays.
    _bypass_rls(schema_editor)
    Role = apps.get_model("accounts", "Role")
    for role in Role.objects.filter(
        organization__isnull=False, system_key=KEY, description=DESCRIPTION
    ):
        if not role.assignments.exists():
            role.permissions.clear()
            role.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0032_reports_moh_compile"),
        ("tenancy", "0030_branch_moh_facility_metadata"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
