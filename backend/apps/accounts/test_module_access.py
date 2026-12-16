"""Each module opens only to its permission's holders (guide.md 2026-12-03): a
Pharmacist sees the pharmacy only, Front Desk the registry only, and Org Admin
keeps the access it had."""

from django.test import SimpleTestCase
from django.urls import reverse

from apps.client_registry.models import Patient
from apps.tenancy.context import platform_admin_context

from .catalogue import CODENAMES
from .models import Role
from .module_access import CLINICAL, FIND_CLIENT, PHARMACY, REGISTRATION, RULES, rule_for
from .test_branch_access import BranchAccessTestCase


class RuleTests(SimpleTestCase):
    def test_the_longest_prefix_wins(self):
        self.assertEqual(rule_for("/api/v1/care/clients/abc/snapshot/")[0], (CLINICAL,))
        self.assertEqual(rule_for("/api/v1/care/clients/abc/banner/")[0], FIND_CLIENT)
        self.assertEqual(rule_for("/api/v1/care/clients/abc/prescribing/")[0], (CLINICAL, PHARMACY))
        self.assertEqual(rule_for("/api/v1/care/clients/abc/prescribing/")[1], (CLINICAL,))
        self.assertEqual(rule_for("/api/v1/care/registration/search/")[0], FIND_CLIENT)
        self.assertEqual(
            rule_for("/api/v1/care/registration/abc/new-episode/")[1], (REGISTRATION, CLINICAL)
        )

    def test_routes_no_module_owns_keep_their_own_checks(self):
        for path in ("/api/v1/me/profile/", "/api/v1/notifications/", "/api/v1/platform/branding/"):
            self.assertIsNone(rule_for(path), path)
        self.assertEqual(rule_for("/api/v1/care/valuesets/"), (None, None))

    def test_every_module_access_rule_uses_catalogued_permissions(self):
        used = {
            codename
            for _, read_permissions, write_permissions in RULES
            for permissions in (read_permissions, write_permissions)
            if permissions
            for codename in permissions
        }
        self.assertEqual(used - CODENAMES, set())


class ModuleAccessTests(BranchAccessTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.pharmacist = self._user(
                "pharmacist@cafric.test",
                [(Role.objects.get(name="Pharmacist", organization__isnull=True), self.thika)],
            )
            self.front_desk = self._user(
                "desk@cafric.test",
                [(Role.objects.get(name="Front Desk", organization__isnull=True), self.thika)],
            )
            self.client_at_thika = Patient.objects.create(
                organization=self.org,
                first_name="Brian",
                last_name="Otieno",
                gender="MALE",
                registration_branch=self.thika,
            )

    def get(self, user, url, **params):
        return self.client.get(url, params, **self.auth(user, self.thika.id))

    def test_a_pharmacist_opens_the_pharmacy_and_nothing_else(self):
        pk = self.client_at_thika.pk
        for url in (
            reverse("pharmacy-store-list"),
            reverse("care-prescribing", args=[pk]),
            reverse("care-client-banner", args=[pk]),
        ):
            self.assertEqual(self.get(self.pharmacist, url).status_code, 200, url)
        found = self.get(self.pharmacist, reverse("care-registration-search"), q="Otieno")
        self.assertEqual(found.status_code, 200)
        for url in (
            reverse("care-dashboard"),
            reverse("care-client-snapshot", args=[pk]),
            reverse("patient-list"),
            reverse("appointment-list"),
            reverse("care-reports"),
        ):
            self.assertEqual(self.get(self.pharmacist, url).status_code, 403, url)

    def test_a_pharmacist_reads_orders_but_cannot_prescribe(self):
        response = self.client.post(
            reverse("care-prescribing", args=[self.client_at_thika.pk]),
            {},
            format="json",
            **self.auth(self.pharmacist, self.thika.id),
        )
        self.assertEqual(response.status_code, 403)

    def test_front_desk_opens_the_registry_but_not_the_clinical_record(self):
        self.assertEqual(self.get(self.front_desk, reverse("patient-list")).status_code, 200)
        self.assertEqual(self.get(self.front_desk, reverse("appointment-list")).status_code, 200)
        self.assertEqual(
            self.get(
                self.front_desk, reverse("care-client-snapshot", args=[self.client_at_thika.pk])
            ).status_code,
            403,
        )
        self.assertEqual(self.get(self.front_desk, reverse("pharmacy-store-list")).status_code, 403)

    def test_org_admin_keeps_its_access(self):
        self.assertNotEqual(self.get(self.admin, reverse("care-dashboard")).status_code, 403)
        self.assertNotEqual(self.get(self.admin, reverse("pharmacy-store-list")).status_code, 403)

    def test_clinicians_keep_the_registry_and_the_record(self):
        self.assertEqual(self.get(self.nurse, reverse("patient-list")).status_code, 200)
        self.assertEqual(
            self.get(
                self.nurse, reverse("care-client-snapshot", args=[self.client_at_thika.pk])
            ).status_code,
            200,
        )
