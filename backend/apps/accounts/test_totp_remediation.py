from django.test import SimpleTestCase

from apps.accounts.totp import consume_recovery_code, verify_totp


class TotpRecoveryTests(SimpleTestCase):
    def test_totp_and_recovery_helpers_reject_invalid_values(self):
        class User:
            totp_secret_encrypted = ""
            mfa_recovery_codes = []

        user = User()
        self.assertFalse(verify_totp(user, "000000"))
        self.assertFalse(consume_recovery_code(user, "invalid-code"))
