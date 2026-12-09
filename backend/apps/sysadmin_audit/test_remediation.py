from django.test import SimpleTestCase, TestCase

from apps.sysadmin_audit.models import AuditLogEntry
from apps.sysadmin_audit.signals import _serialize


class AuditPiiRedactionTests(SimpleTestCase):
    def test_patient_identity_fields_are_fingerprinted(self):
        class Meta:
            concrete_fields = []
            label_lower = "client_registry.patient"

        class Patient:
            _meta = Meta()
            national_id = "12345678"
            passport_number = "AB123456"
            contact_phone = "+254700000000"
            contact_email = "patient@example.test"
            address = "Private address"

        data = _serialize(
            Patient(),
            [
                "national_id",
                "passport_number",
                "contact_phone",
                "contact_email",
                "address",
            ],
        )
        for value in data.values():
            self.assertTrue(value.startswith("[encrypted "))
            self.assertNotIn("12345678", value)
            self.assertNotIn("AB123456", value)


class AuditHashChainTests(TestCase):
    def test_entries_have_valid_sha256_links(self):
        first = AuditLogEntry.objects.create(
            action=AuditLogEntry.ACTION_LOGIN, model="accounts.user"
        )
        second = AuditLogEntry.objects.create(
            action=AuditLogEntry.ACTION_LOGOUT, model="accounts.user"
        )

        self.assertEqual(first.prev_hash, "GENESIS")
        self.assertEqual(second.prev_hash, first.entry_hash)
        self.assertEqual(len(second.entry_hash), 64)
