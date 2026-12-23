"""
Platform roles stay on the platform; each organisation owns its roles
(apps.accounts.catalogue "Roles", apps.accounts.roles).
"""

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Branch, Organization

from .access import has_permission, is_org_admin, set_assignments
from .catalogue import ORGANISATION_ROLES
from .models import Permission, Role, User
from .tokens import issue_tokens

STANDARD_KEYS = {key for key, _, _, _, legacy in ORGANISATION_ROLES if not legacy}
LEGACY_KEYS = {key for key, _, _, _, legacy in ORGANISATION_ROLES if legacy}


def _codenames(role):
    return set(role.permissions.values_list("codename", flat=True))


class OrganisationOwnedRolesTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(name="Amani", slug="amani-roles")
            self.other = Organization.objects.create(name="Tumaini", slug="tumaini-roles")
            self.branch = Branch.objects.create(
                organization=self.org, name="Main", facility_level="L4"
            )
            self.thika = Branch.objects.create(
                organization=self.org, name="Thika", facility_level="L4"
            )
            self.admin = User.objects.create_user(
                email="admin@amani.test", organization=self.org, is_active=True
            )
            self.own = lambda key, org=None: Role.objects.get(
                organization=org or self.org, system_key=key
            )
            set_assignments(self.admin, [(self.own("org_admin"), None)])
            self.super_admin = User.objects.create_superuser(email="root@platform.test")
        self.token, _ = issue_tokens(self.admin)
        self.super_token, _ = issue_tokens(self.super_admin)

    def auth(self, token=None):
        return {"HTTP_AUTHORIZATION": f"Bearer {token or self.token}"}

    def test_a_new_organisation_gets_its_own_copy_of_each_standard_role(self):
        with platform_admin_context():
            keys = set(
                Role.objects.filter(organization=self.org).values_list("system_key", flat=True)
            )
            self.assertEqual(keys, STANDARD_KEYS)
            for key in STANDARD_KEYS:
                definition = Role.objects.get(organization__isnull=True, system_key=key)
                self.assertEqual(_codenames(self.own(key)), _codenames(definition), key)
        self.assertFalse(keys & LEGACY_KEYS)

    def test_one_organisations_changes_never_reach_another(self):
        with platform_admin_context():
            mine = self.own("psychiatrist")
            theirs = self.own("psychiatrist", self.other)
            definition = Role.objects.get(organization__isnull=True, system_key="psychiatrist")
            before = _codenames(theirs)
        response = self.client.patch(
            reverse("role-detail", args=[mine.id]),
            {"name": "Consultant Psychiatrist", "permissions": []},
            format="json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            mine.refresh_from_db()
            self.assertEqual(mine.name, "Consultant Psychiatrist")
            self.assertEqual(mine.system_key, "psychiatrist")
            self.assertEqual(_codenames(mine), set())
            self.assertEqual(_codenames(theirs), before)
            self.assertEqual(_codenames(definition), before)
            self.assertEqual(theirs.name, "Psychiatrist")

    def test_another_organisations_role_is_out_of_reach(self):
        with platform_admin_context():
            theirs = self.own("nurse", self.other)
        response = self.client.patch(
            reverse("role-detail", args=[theirs.id]),
            {"permissions": []},
            format="json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 404)

    def test_names_of_administrator_roles_are_reserved_and_names_are_unique(self):
        for name in ("Org Admin", "org admin", "Auditor", "Super Admin", "nurse"):
            response = self.client.post(
                reverse("role-list"), {"name": name}, format="json", **self.auth()
            )
            self.assertEqual(response.status_code, 400, name)
            self.assertIn("name", response.data)

    def test_administrator_power_follows_the_key_not_the_name(self):
        with platform_admin_context():
            lookalike = Role.objects.create(name="Org Admin Nairobi", organization=self.org)
            person = User.objects.create_user(
                email="lookalike@amani.test", organization=self.org, is_active=True
            )
            set_assignments(person, [(lookalike, None)])
            renamed = self.own("org_admin")
        self.assertFalse(is_org_admin(person))
        self.assertTrue(is_org_admin(self.admin))
        self.assertTrue(renamed.is_locked)

    def test_a_standard_definition_id_lands_on_the_organisations_own_copy(self):
        with platform_admin_context():
            definition = Role.objects.get(organization__isnull=True, system_key="nurse")
        response = self.client.post(
            reverse("staff-list"),
            {
                "email": "nurse@amani.test",
                "first_name": "Ann",
                "last_name": "Mutua",
                "role": definition.id,
            },
            format="json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 201, response.data)
        with platform_admin_context():
            staff = User.objects.get(email="nurse@amani.test")
            self.assertEqual(list(staff.roles.all()), [self.own("nurse")])

    def test_staff_cannot_be_given_another_organisations_or_a_platform_role(self):
        with platform_admin_context():
            theirs = self.own("nurse", self.other)
            support = Role.objects.get(organization__isnull=True, system_key="support_agent")
        for role in (theirs, support):
            response = self.client.post(
                reverse("staff-list"),
                {
                    "email": f"x{role.id}@amani.test",
                    "first_name": "X",
                    "last_name": "Y",
                    "role": role.id,
                },
                format="json",
                **self.auth(),
            )
            self.assertEqual(response.status_code, 400, role.name)

    def test_retire_only_when_nobody_holds_it_and_retired_roles_cannot_be_given(self):
        with platform_admin_context():
            nurse = self.own("nurse")
            holder = User.objects.create_user(
                email="holder@amani.test", organization=self.org, is_active=True
            )
            set_assignments(holder, [(nurse, self.branch)])
        refused = self.client.post(reverse("role-retire", args=[nurse.id]), **self.auth())
        self.assertEqual(refused.status_code, 400)
        self.assertIn("1 person holds", str(refused.data))

        with platform_admin_context():
            set_assignments(holder, [(self.own("doctor"), self.branch)])
        retired = self.client.post(reverse("role-retire", args=[nurse.id]), **self.auth())
        self.assertEqual(retired.status_code, 200, retired.data)
        self.assertFalse(retired.data["is_active"])

        given = self.client.patch(
            reverse("staff-detail", args=[holder.id]),
            {"assignments": [{"role": nurse.id, "branch": str(self.branch.id)}]},
            format="json",
            **self.auth(),
        )
        self.assertEqual(given.status_code, 400)
        self.assertIn("retired", str(given.data))

        back = self.client.post(reverse("role-reactivate", args=[nurse.id]), **self.auth())
        self.assertTrue(back.data["is_active"])
        with platform_admin_context():
            self.assertTrue(Role.objects.filter(pk=nurse.pk).exists())

    def test_built_in_roles_cannot_be_retired_or_copied(self):
        with platform_admin_context():
            admin_role = self.own("org_admin")
        self.assertEqual(
            self.client.post(
                reverse("role-retire", args=[admin_role.id]), **self.auth()
            ).status_code,
            400,
        )
        copied = self.client.post(
            reverse("role-list"),
            {"name": "Deputy", "copy_from": admin_role.id},
            format="json",
            **self.auth(),
        )
        self.assertEqual(copied.status_code, 400)

    def test_copy_a_role_and_list_who_holds_one(self):
        with platform_admin_context():
            psychiatrist = self.own("psychiatrist")
            ezekiel = User.objects.create_user(
                email="ezekiel@amani.test",
                first_name="Ezekiel",
                organization=self.org,
                is_active=True,
            )
            set_assignments(ezekiel, [(psychiatrist, self.branch), (psychiatrist, self.thika)])
        copied = self.client.post(
            reverse("role-list"),
            {"name": "Locum Psychiatrist", "copy_from": psychiatrist.id},
            format="json",
            **self.auth(),
        )
        self.assertEqual(copied.status_code, 201, copied.data)
        self.assertEqual(
            set(copied.data["permissions"]),
            set(psychiatrist.permissions.values_list("id", flat=True)),
        )
        self.assertEqual(copied.data["kind"], "custom")

        members = self.client.get(reverse("role-members", args=[psychiatrist.id]), **self.auth())
        self.assertEqual(members.status_code, 200)
        self.assertEqual(
            [(m["email"], m["branches"]) for m in members.data],
            [("ezekiel@amani.test", ["Main", "Thika"])],
        )

    def test_permission_changes_are_audited(self):
        with platform_admin_context():
            doctor = self.own("doctor")
            unmask = Permission.objects.get(codename="clinical.identity_numbers.unmask")
            ids = list(doctor.permissions.values_list("id", flat=True)) + [unmask.id]
        response = self.client.patch(
            reverse("role-detail", args=[doctor.id]),
            {"permissions": ids},
            format="json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            entry = AuditLogEntry.objects.filter(
                model="accounts.role",
                object_id=str(doctor.id),
                action="UPDATE",
                field_diff__has_key="permissions_added",
            ).latest("timestamp")
        self.assertEqual(
            entry.field_diff["permissions_added"]["new"], ["clinical.identity_numbers.unmask"]
        )
        self.assertEqual(entry.organization_id, self.org.id)

    def test_permissions_apply_per_organisation_copy(self):
        with platform_admin_context():
            person = User.objects.create_user(
                email="doc@amani.test", organization=self.org, is_active=True
            )
            set_assignments(person, [(self.own("doctor"), None)])
        self.assertTrue(has_permission(person, "clinical.medication.prescribe"))
        with platform_admin_context():
            self.own("doctor").permissions.clear()
        self.assertFalse(has_permission(person, "clinical.medication.prescribe"))

    def test_platform_roles_take_only_platform_permissions(self):
        with platform_admin_context():
            support = Role.objects.get(organization__isnull=True, system_key="support_agent")
            org_perm = Permission.objects.get(codename="clinical.care.record")
        response = self.client.patch(
            reverse("role-detail", args=[support.id]),
            {"permissions": [org_perm.id]},
            format="json",
            **self.auth(self.super_token),
        )
        self.assertEqual(response.status_code, 400)

    def test_platform_staff_get_platform_roles_only_and_never_super_admin(self):
        with platform_admin_context():
            nurse = self.own("nurse")
            super_role = Role.objects.get(organization__isnull=True, system_key="super_admin")
            support = Role.objects.get(organization__isnull=True, system_key="support_agent")
        for role, expected in ((nurse, 400), (super_role, 400), (support, 201)):
            response = self.client.post(
                reverse("platform-staff-list"),
                {
                    "email": f"p{role.id}@softlink.test",
                    "first_name": "P",
                    "last_name": "T",
                    "role": role.id,
                },
                format="json",
                **self.auth(self.super_token),
            )
            self.assertEqual(response.status_code, expected, role.name)


class _RolesFixture(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(name="Amani", slug="amani-dup-roles")
            self.branch = Branch.objects.create(
                organization=self.org, name="Main", facility_level="L4"
            )
            self.own = lambda key: Role.objects.get(organization=self.org, system_key=key)

    def _legacy_copy(self, key, standard_key, permissions=None):
        definition = Role.objects.get(organization__isnull=True, system_key=key)
        legacy = Role.objects.create(
            organization=self.org,
            name=definition.name,
            scope=Role.SCOPE_ORG_TEMPLATE,
            system_key=key,
        )
        legacy.permissions.set(
            permissions if permissions is not None else self.own(standard_key).permissions.all()
        )
        return legacy

    def _run_migration(self):
        import importlib

        from django.apps import apps
        from django.db import connection

        module = importlib.import_module(
            "apps.accounts.migrations.0035_fold_duplicate_permissions_and_roles"
        )
        module.forwards(apps, type("Editor", (), {"connection": connection})())


class DuplicateRolesAndNamesTests(_RolesFixture):
    """2026-12-19: duplicate roles merged, folded permissions, and configured role
    names that survive a rename (apps.accounts.access.role_names)."""

    def test_a_duplicate_role_with_the_same_permissions_is_merged_and_retired(self):
        with platform_admin_context():
            therapist = self._legacy_copy("therapist", "clinical_psychologist")
            user = User.objects.create_user(
                email="t@amani-dup.test", organization=self.org, is_active=True
            )
            set_assignments(user, [(therapist, self.branch)])
            self._run_migration()
            therapist.refresh_from_db()
            user.refresh_from_db()
            standard = self.own("clinical_psychologist")
            self.assertFalse(therapist.is_active)
            self.assertEqual(list(user.roles.all()), [standard])
            self.assertEqual(
                [(a.role_id, a.branch_id) for a in user.role_assignments.all()],
                [(standard.id, self.branch.id)],
            )

    def test_a_duplicate_role_an_org_admin_made_different_is_left_alone(self):
        with platform_admin_context():
            clerk = self._legacy_copy(
                "billing_clerk",
                "cashier",
                permissions=Permission.objects.filter(codename="records.registration"),
            )
            user = User.objects.create_user(
                email="c@amani-dup.test", organization=self.org, is_active=True
            )
            set_assignments(user, [(clerk, None)])
            self._run_migration()
            clerk.refresh_from_db()
            self.assertTrue(clerk.is_active)
            self.assertEqual(list(user.roles.all()), [clerk])

    def test_a_renamed_role_still_answers_to_its_standard_and_merged_names(self):
        from .access import role_names, roles_named

        with platform_admin_context():
            psychiatrist = self.own("psychiatrist")
            psychiatrist.name = "Consultant"
            psychiatrist.save(update_fields=["name"])
            psychologist = self.own("clinical_psychologist")
            self.assertEqual(role_names([psychiatrist]), {"consultant", "psychiatrist"})
            self.assertIn("therapist", role_names([psychologist]))
        self.assertEqual(roles_named(self.org.id, ["Psychiatrist"]), [psychiatrist])
        self.assertEqual(roles_named(self.org.id, ["consultant"]), [psychiatrist])
        self.assertEqual(roles_named(self.org.id, ["Therapist"]), [psychologist])
        self.assertEqual(roles_named(self.org.id, [""]), [])

    def test_every_catalogue_text_fits_its_column(self):
        from .catalogue import PERMISSIONS

        label_max = Permission._meta.get_field("label").max_length
        description_max = Permission._meta.get_field("description").max_length
        for codename, _, label, description, _, _ in PERMISSIONS:
            self.assertLessEqual(len(label), label_max, codename)
            self.assertLessEqual(len(description), description_max, codename)

    def test_folded_permissions_come_with_their_replacement(self):
        from apps.client_registry.identity import may_merge

        with platform_admin_context():
            user = User.objects.create_user(
                email="f@amani-dup.test", organization=self.org, is_active=True
            )
            set_assignments(user, [(self.own("front_desk"), None)])
            self.assertFalse(
                Permission.objects.filter(
                    codename__in=["records.identity.merge", "documents.financial"]
                ).exists()
            )
            self.assertTrue(may_merge(user))
            label = Permission.objects.get(codename="clinical.admitting_officer").label
        self.assertEqual(label, "Decide admissions as the admitting officer")
        from apps.documents.catalogue import group_permission

        self.assertEqual(group_permission("BILLING"), "finance.manage")


class LegalFormSignersAndTeamsTests(_RolesFixture):
    """Who may sign a statutory form and who sees a team's task, by permission or
    by a role name that survives the Org Admin renaming the role."""

    def _psychiatrist(self, rename=None):
        with platform_admin_context():
            role = self.own("psychiatrist")
            if rename:
                role.name = rename
                role.save(update_fields=["name"])
            user = User.objects.create_user(
                email=f"p{rename or ''}@amani-dup.test".replace(" ", ""),
                organization=self.org,
                is_active=True,
            )
            set_assignments(user, [(role, None)])
        return user

    def test_a_signer_role_matches_after_the_role_is_renamed(self):
        from apps.care_pathway.legal_forms import _may_sign

        user = self._psychiatrist(rename="Consultant")
        self.assertTrue(_may_sign(user, {"signer_roles": ["Psychiatrist"]}))
        self.assertFalse(_may_sign(user, {"signer_roles": ["Nurse"]}))

    def test_a_signer_permission_is_enough(self):
        from apps.care_pathway.legal_forms import _may_sign

        user = self._psychiatrist()
        self.assertTrue(_may_sign(user, {"signer_permissions": ["clinical.cosign"]}))
        self.assertFalse(_may_sign(user, {"signer_permissions": ["pharmacy.dispense"]}))

    def test_psychiatry_team_tasks_reach_psychiatrists_whatever_the_role_is_called(self):
        from apps.care_pathway.psychiatric_review import OWNER
        from apps.care_pathway.task_teams import team_roles, user_teams

        user = self._psychiatrist(rename="Consultant")
        teams = user_teams(user)
        self.assertIn(OWNER.lower(), teams)
        self.assertIn("psychiatrist", teams)
        with platform_admin_context():
            self.assertEqual(team_roles(self.org.id, OWNER), [self.own("psychiatrist")])
            self.assertEqual(team_roles(self.org.id, "Psychiatrist"), [self.own("psychiatrist")])


class MergedRoleLookupTests(_RolesFixture):
    """A merged legacy role (catalogue.MERGED_ROLES) is looked up as the standard
    role it was merged into: never its retired copy, never a new legacy copy."""

    def _retired(self, key, standard_key):
        legacy = self._legacy_copy(key, standard_key)
        legacy.is_active = False
        legacy.save(update_fields=["is_active"])
        return legacy

    def test_a_merged_key_gives_the_standard_role_and_makes_no_legacy_copy(self):
        from .roles import organization_role

        with platform_admin_context():
            self.assertEqual(
                organization_role(self.org, "therapist"), self.own("clinical_psychologist")
            )
            self.assertEqual(organization_role(self.org, "billing_clerk"), self.own("cashier"))
            self.assertFalse(
                Role.objects.filter(
                    organization=self.org, system_key__in=["therapist", "billing_clerk"]
                ).exists()
            )

    def test_a_retired_legacy_copy_is_never_returned(self):
        from .roles import organization_role, organization_role_named, own_role

        with platform_admin_context():
            self._retired("therapist", "clinical_psychologist")
            self._retired("billing_clerk", "cashier")
            psychologist, cashier = self.own("clinical_psychologist"), self.own("cashier")
            definition = Role.objects.get(organization__isnull=True, system_key="therapist")
            self.assertEqual(organization_role(self.org, "therapist"), psychologist)
            self.assertEqual(own_role(self.org, definition), psychologist)
            self.assertEqual(organization_role_named(self.org, "Therapist"), psychologist)
            self.assertEqual(organization_role_named(self.org, "billing clerk"), cashier)

    def test_an_older_client_sending_a_merged_definition_gets_the_standard_role(self):
        from .serializers import validate_assignments

        with platform_admin_context():
            self._retired("therapist", "clinical_psychologist")
            definition = Role.objects.get(organization__isnull=True, system_key="therapist")
            pairs = validate_assignments([{"role": definition}], self.org)
            self.assertEqual(pairs[0][0], self.own("clinical_psychologist"))

    def test_a_named_lookup_never_gives_a_retired_role(self):
        from .roles import organization_role_named

        with platform_admin_context():
            radiologist = self.own("radiologist")
            radiologist.is_active = False
            radiologist.save(update_fields=["is_active"])
            self.assertIsNone(organization_role_named(self.org, "Radiologist"))


class FoldedCodenameTests(_RolesFixture):
    """A folded permission's old codename (catalogue.FOLDED_PERMISSIONS) is read
    as its replacement wherever a codename is checked."""

    def _holder(self, key):
        with platform_admin_context():
            user = User.objects.create_user(
                email=f"{key}@amani-fold.test", organization=self.org, is_active=True
            )
            set_assignments(user, [(self.own(key), None)])
        return user

    def test_an_old_codename_means_its_replacement(self):
        from .access import users_with_permission

        desk, cashier = self._holder("front_desk"), self._holder("cashier")
        self.assertTrue(has_permission(desk, "records.identity.merge"))
        self.assertTrue(has_permission(cashier, "documents.financial"))
        self.assertFalse(has_permission(desk, "documents.financial"))
        with platform_admin_context():
            self.assertEqual(
                list(users_with_permission(["documents.financial"], self.org.id)), [cashier]
            )

    def test_a_legal_form_naming_an_old_codename_still_has_signers(self):
        from apps.care_pathway.legal_forms import _may_sign

        desk = self._holder("front_desk")
        self.assertTrue(_may_sign(desk, {"signer_permissions": ["records.identity.merge"]}))
        self.assertFalse(_may_sign(desk, {"signer_permissions": ["documents.financial"]}))
