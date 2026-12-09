from django.test import SimpleTestCase, override_settings

from apps.tenancy.crypto import decrypt_value, encrypt_value


class AesGcmCredentialEncryptionTests(SimpleTestCase):
    @override_settings(
        FIELD_ENCRYPTION_KEY="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        FIELD_ENCRYPTION_KEY_ID="k-test",
    )
    def test_encrypt_decrypt_and_unique_nonce(self):
        first = encrypt_value("sensitive credential")
        second = encrypt_value("sensitive credential")

        self.assertTrue(first.startswith("gcm:v1:k-test:"))
        self.assertNotEqual(first, second)
        self.assertEqual(decrypt_value(first), "sensitive credential")
        self.assertEqual(decrypt_value(second), "sensitive credential")

    @override_settings(
        FIELD_ENCRYPTION_KEY="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        FIELD_ENCRYPTION_KEY_ID="k-test",
    )
    def test_tampering_is_rejected(self):
        ciphertext = encrypt_value("sensitive credential")
        tampered = ciphertext[:-4] + ("AAAA" if not ciphertext.endswith("AAAA") else "BBBB")

        self.assertEqual(decrypt_value(tampered), "")
