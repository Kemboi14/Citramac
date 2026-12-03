"""Clients are seen only at their branches (guide.md 2026-12-03): registered there,
brought in there, or in care there. Another branch finds them only by an exact
identifier, learns where they are registered and nothing else, and brings them
in with a reason."""

from django.urls import reverse

from apps.accounts.test_branch_access import BranchAccessTestCase
from apps.care_pathway.models import ClinicalAlert, EpisodeOfCare
from apps.client_registry.identity import sync_identifiers
from apps.client_registry.models import Patient, PatientBranchLink
from apps.tenancy.context import platform_admin_context


class ClientBranchIsolationTests(BranchAccessTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.ruiru_nurse = self._user(
                "ruiru.nurse@cafric.test", [(self.nurse_role, self.ruiru)]
            )
            self.thika_client = Patient.objects.create(
                organization=self.org,
                first_name="Brian",
                last_name="Otieno",
                gender="MALE",
                date_of_birth="1990-05-02",
                national_id="27123456",
                registration_branch=self.thika,
            )
            sync_identifiers(self.thika_client)

    def search(self, user, branch, q):
        response = self.client.get(
            reverse("care-registration-search"), {"q": q}, **self.auth(user, branch.id)
        )
        self.assertEqual(response.status_code, 200, response.data)
        return {row["id"] for row in response.data["results"]}

    def test_a_client_is_found_only_at_the_branch_they_were_registered_at(self):
        self.assertIn(str(self.thika_client.pk), self.search(self.nurse, self.thika, "Otieno"))
        self.assertNotIn(
            str(self.thika_client.pk), self.search(self.ruiru_nurse, self.ruiru, "Otieno")
        )
        response = self.client.get(
            reverse("care-client-banner", args=[self.thika_client.pk]),
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(response.status_code, 404)

    def test_an_episode_at_a_branch_makes_the_client_visible_there(self):
        with platform_admin_context():
            EpisodeOfCare.objects.create(
                organization=self.org, patient=self.thika_client, branch=self.ruiru
            )
        self.assertIn(
            str(self.thika_client.pk), self.search(self.ruiru_nurse, self.ruiru, "Otieno")
        )

    def test_a_client_registered_before_branches_were_recorded_is_seen_everywhere(self):
        with platform_admin_context():
            legacy = Patient.objects.create(
                organization=self.org, first_name="Grace", last_name="Wanjiru", gender="FEMALE"
            )
        self.assertIsNone(legacy.registration_branch_id)
        self.assertIn(str(legacy.pk), self.search(self.ruiru_nurse, self.ruiru, "Wanjiru"))

    def test_another_branch_learns_only_where_an_identifier_is_registered(self):
        response = self.client.post(
            reverse("care-registration-duplicate-check"),
            {
                "first_name": "Brian",
                "last_name": "Otieno",
                "id_document_type": "NATIONAL_ID",
                "id_document_number": "27123456",
            },
            format="json",
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["matches"], [])
        [elsewhere] = response.data["elsewhere"]
        self.assertEqual(elsewhere["branch"], "Thika")
        self.assertEqual(elsewhere["identifier_kind"], "NATIONAL_ID")
        self.assertEqual(elsewhere["identifier_value"], "27123456")
        self.assertNotIn("name", elsewhere)
        self.assertNotIn("client", elsewhere)

    def test_a_probable_match_at_another_branch_is_never_shown(self):
        response = self.client.post(
            reverse("care-registration-duplicate-check"),
            {
                "first_name": "Brian",
                "last_name": "Otieno",
                "date_of_birth": "1990-05-02",
                "sex": "MALE",
            },
            format="json",
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["matches"], [])
        self.assertEqual(response.data["elsewhere"], [])

    def test_bringing_a_client_in_needs_a_reason_and_is_recorded(self):
        url = reverse("care-registration-bring-to-branch")
        payload = {"kind": "NATIONAL_ID", "value": "27123456"}
        refused = self.client.post(
            url,
            {**payload, "reason": " "},
            format="json",
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("reason", refused.data)

        response = self.client.post(
            url,
            {**payload, "reason": "Transferred for inpatient care"},
            format="json",
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], str(self.thika_client.pk))
        with platform_admin_context():
            link = PatientBranchLink.objects.get(patient=self.thika_client)
        self.assertEqual(link.branch_id, self.ruiru.id)
        self.assertEqual(link.matched_identifier_kind, "NATIONAL_ID")
        self.assertIn(
            str(self.thika_client.pk), self.search(self.ruiru_nurse, self.ruiru, "Otieno")
        )

    def test_an_unknown_identifier_brings_no_one_in(self):
        response = self.client.post(
            reverse("care-registration-bring-to-branch"),
            {"kind": "NATIONAL_ID", "value": "99999999", "reason": "Walked in"},
            format="json",
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(response.status_code, 400)
        with platform_admin_context():
            self.assertFalse(PatientBranchLink.objects.exists())

    def test_an_alert_from_another_branch_follows_the_client_without_who_raised_it(self):
        with platform_admin_context():
            EpisodeOfCare.objects.create(
                organization=self.org, patient=self.thika_client, branch=self.ruiru
            )
            ClinicalAlert.objects.create(
                organization=self.org,
                patient=self.thika_client,
                branch=self.thika,
                alert_code="SUICIDE_RISK",
                label="Suicide risk",
                raised_by=self.nurse,
            )
        here = self.client.get(
            reverse("care-client-snapshot", args=[self.thika_client.pk]),
            **self.auth(self.ruiru_nurse, self.ruiru.id),
        )
        self.assertEqual(here.status_code, 200, here.data)
        [alert] = here.data["alerts"]
        self.assertEqual(alert["label"], "Suicide risk")
        self.assertTrue(alert["raised_elsewhere"])
        self.assertEqual(alert["raised_by"], "")

        at_thika = self.client.get(
            reverse("care-client-snapshot", args=[self.thika_client.pk]),
            **self.auth(self.nurse, self.thika.id),
        )
        [alert] = at_thika.data["alerts"]
        self.assertFalse(alert["raised_elsewhere"])
        self.assertNotEqual(alert["raised_by"], "")
