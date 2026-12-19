"""
Roles and permissions that duplicated each other (owner's decision of
2026-12-19, guide.md):

1. Two permissions are folded into the one they were always given with:
   - records.identity.merge → records.registration (merging a temporary record
     is part of registration);
   - documents.financial → finance.manage (the invoice / statement document is
     part of managing billing).
   The folded permission is removed with its role links. No role is given the
   replacement it lacked: a role that held only the folded permission loses
   that one ability rather than gaining a wider one (least privilege). Each
   role that changes is listed in the migration's output.
2. "Admitting officer" is relabelled as what it allows.
3. Each organisation's legacy duplicate roles — Therapist (= Clinical
   Psychologist/Therapist) and Billing Clerk (= Cashier/Billing Clerk) — are
   merged into the standard role when, after step 1, both carry exactly the same
   permissions: every assignment moves across (same branches), and the
   duplicate is retired. Where an Org Admin made the two differ, nothing moves.
   The shared definitions (organization=None) are left alone.

Reverse: the folded permissions are recreated and given back to every role
holding their replacement; merged roles are not split again (the moved
assignments are indistinguishable from the others).
"""

from django.db import migrations

FOLDED = {
    "records.identity.merge": "records.registration",
    "documents.financial": "finance.manage",
}
MERGED_ROLES = {"therapist": "clinical_psychologist", "billing_clerk": "cashier"}
ADMITTING_OFFICER = "clinical.admitting_officer"
FOLDED_PERMISSION_TEXTS = {  # as they were before this migration, for the reverse
    "records.identity.merge": (
        "records",
        "Merge a temporary record into an identified client",
        "When an unidentified or unknown client is identified as someone already registered, merge the temporary record into theirs so the person keeps one history. Everything recorded under the temporary number moves to the client, the reason is recorded, and an Org Admin can reverse it. Org Admin can always merge.",
    ),
    "documents.financial": (
        "documents",
        "Authorise financial documents",
        "Prepare, approve, sign and release the invoice / pro-forma / statement of services document.",
    ),
}


def _bypass_rls(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.is_platform_admin', 'true', true)")


def _codenames(role):
    return set(role.permissions.values_list("codename", flat=True))


def forwards(apps, schema_editor):
    from apps.accounts.catalogue import PERMISSIONS

    _bypass_rls(schema_editor)
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RoleAssignment = apps.get_model("accounts", "RoleAssignment")
    User = apps.get_model("accounts", "User")

    # 1. Fold the duplicate permissions.
    for old, new in FOLDED.items():
        folded = Permission.objects.filter(codename=old).first()
        if folded is None:
            continue
        for role in Role.objects.filter(permissions=folded, organization__isnull=False):
            if not role.permissions.filter(codename=new).exists():
                print(
                    f"\n  accounts 0035: role {role.name!r} ({role.organization_id}) "
                    f"held {old} without {new}; it no longer has that ability."
                )
        folded.delete()

    # The texts of the permissions that changed, from the catalogue.
    for codename in (ADMITTING_OFFICER, *set(FOLDED.values())):
        _, module, label, description, scope, _ = next(p for p in PERMISSIONS if p[0] == codename)
        Permission.objects.filter(codename=codename).update(
            label=label, description=description, module=module
        )

    # 3. Merge each organisation's legacy duplicate roles.
    for legacy_key, standard_key in MERGED_ROLES.items():
        for legacy in Role.objects.filter(system_key=legacy_key, organization__isnull=False):
            standard = Role.objects.filter(
                organization_id=legacy.organization_id, system_key=standard_key
            ).first()
            if standard is None or _codenames(legacy) != _codenames(standard):
                if standard is not None:
                    print(
                        f"\n  accounts 0035: {legacy.name!r} and {standard.name!r} in "
                        f"{legacy.organization_id} have different permissions; not merged."
                    )
                continue
            for assignment in RoleAssignment.objects.filter(role=legacy):
                duplicate = RoleAssignment.objects.filter(
                    user_id=assignment.user_id, role=standard, branch_id=assignment.branch_id
                ).exists()
                if duplicate:
                    assignment.delete()
                else:
                    assignment.role = standard
                    assignment.save(update_fields=["role"])
            for user in User.objects.filter(roles=legacy):
                user.roles.remove(legacy)
                user.roles.add(standard)
            legacy.is_active = False
            legacy.save(update_fields=["is_active"])


def backwards(apps, schema_editor):
    _bypass_rls(schema_editor)
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    for old, new in FOLDED.items():
        module, label, description = FOLDED_PERMISSION_TEXTS[old]
        folded, _ = Permission.objects.update_or_create(
            codename=old,
            defaults={"label": label, "description": description, "module": module, "scope": "ORG"},
        )
        for role in Role.objects.filter(permissions__codename=new):
            role.permissions.add(folded)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0034_pharmacist_role_description")]

    operations = [migrations.RunPython(forwards, backwards)]
