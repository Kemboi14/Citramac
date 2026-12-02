"""Platform feedback (owner request 2026-12-02) — apps.tenancy.feedback."""

from django.db import DatabaseError, transaction
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.accounts.tokens import issue_tokens
from apps.tenancy.context import clear_tenant_context, platform_admin_context

from .models import Branch, Organization, PlatformFeedback

PASSWORD = "Password123!"  # pragma: allowlist secret


class PlatformFeedbackTests(APITestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Amani Wellness", slug="amani-fb", facility_type="CLINIC"
            )
            self.other_org = Organization.objects.create(
                name="Other Clinic", slug="other-fb", facility_type="CLINIC"
            )
            self.branch = Branch.objects.create(
                organization=self.org, name="Chiromo", facility_level="L4"
            )
            self.nurse = User.objects.create_user(
                email="nurse@amani-fb.test",
                password=PASSWORD,
                organization=self.org,
                primary_branch=self.branch,
                first_name="Wanjiku",
                last_name="Otieno",
                is_active=True,
            )
            self.nurse.branch_access.add(self.branch)
            self.other = User.objects.create_user(
                email="staff@other-fb.test",
                password=PASSWORD,
                organization=self.other_org,
                first_name="Kip",
                last_name="Rono",
                is_active=True,
            )
            self.super_admin = User.objects.create_superuser(
                email="root-fb@platform.test", password=PASSWORD
            )
        self.url = reverse("platform-feedback-mine")
        self.all_url = reverse("platform-feedback-all")

    def _auth(self, user):
        access, _ = issue_tokens(user)
        return {"HTTP_AUTHORIZATION": f"Bearer {access}"}

    def _give(self, user, **overrides):
        body = {
            "role_designation": "Psychiatric nurse",
            "years_of_practice": 6,
            "rating": 4,
            "works_well": "Triage is quick.",
            "needs_improvement": "",
            "follow_up": "",
            **overrides,
        }
        return self.client.post(self.url, body, format="json", **self._auth(user))

    def test_feedback_is_given_in_the_signed_in_name_at_their_branch(self):
        response = self._give(self.nurse, name="Someone Else")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["name"], "Wanjiku Otieno")
        with platform_admin_context():
            row = PlatformFeedback.all_objects.get()
        self.assertEqual(row.submitted_by_id, self.nurse.id)
        self.assertEqual(row.organization_id, self.org.id)
        self.assertEqual(row.branch_id, self.branch.id)

    def test_needs_role_years_and_some_feedback(self):
        self.assertEqual(self._give(self.nurse, role_designation=" ").status_code, 400)
        self.assertEqual(self._give(self.nurse, years_of_practice=None).status_code, 400)
        self.assertEqual(self._give(self.nurse, years_of_practice=-1).status_code, 400)
        self.assertEqual(self._give(self.nurse, years_of_practice=71).status_code, 400)
        self.assertEqual(self._give(self.nurse, works_well="  ").status_code, 400)
        self.assertEqual(self._give(self.nurse, rating=0).status_code, 400)
        self.assertEqual(self._give(self.nurse, rating=6).status_code, 400)
        self.assertEqual(self._give(self.nurse, rating=None).status_code, 400)
        body_without_rating = self.client.post(
            self.url,
            {"role_designation": "Nurse", "years_of_practice": 2, "works_well": "Good."},
            format="json",
            **self._auth(self.nurse),
        )
        self.assertEqual(body_without_rating.status_code, 400)
        self.assertEqual(self._give(self.nurse, years_of_practice=0).status_code, 201)

    def test_form_starts_with_the_signed_in_name(self):
        self._give(self.nurse)
        response = self.client.get(self.url, **self._auth(self.nurse))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["name"], "Wanjiku Otieno")
        self.assertNotIn("submissions", response.data)

    def test_super_admin_sees_every_organisation_and_can_filter(self):
        self._give(self.nurse)
        self._give(self.other, works_well="Billing is clear.")
        response = self.client.get(self.all_url, **self._auth(self.super_admin))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(
            {o["name"] for o in response.data["organizations"]}, {"Amani Wellness", "Other Clinic"}
        )
        filtered = self.client.get(
            self.all_url, {"organization": str(self.org.id)}, **self._auth(self.super_admin)
        )
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual(filtered.data["results"][0]["branch_name"], "Chiromo")
        searched = self.client.get(self.all_url, {"q": "billing"}, **self._auth(self.super_admin))
        listed = searched.data["results"][0]
        self.assertEqual(listed["organization_name"], "Other Clinic")
        self.assertEqual(listed["rating"], 4)
        self.assertNotIn("works_well", listed)

        detail = self.client.get(
            reverse("platform-feedback-detail", args=[listed["id"]]),
            **self._auth(self.super_admin),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["works_well"], "Billing is clear.")
        self.assertEqual(
            self.client.get(
                reverse("platform-feedback-detail", args=[listed["id"]]),
                **self._auth(self.nurse),
            ).status_code,
            403,
        )

    def test_only_super_admin_reads_all_and_super_admin_does_not_give(self):
        self.assertEqual(self.client.get(self.all_url, **self._auth(self.nurse)).status_code, 403)
        self.assertEqual(self._give(self.super_admin).status_code, 403)

    def test_feedback_is_never_edited_or_deleted(self):
        self._give(self.nurse)
        with platform_admin_context():
            row = PlatformFeedback.all_objects.get()
            row.works_well = "changed"
            with self.assertRaises(DatabaseError), transaction.atomic():
                row.save()
            with self.assertRaises(DatabaseError), transaction.atomic():
                row.delete()
