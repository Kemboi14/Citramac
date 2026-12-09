import hashlib
import secrets

import pyotp

from apps.tenancy.crypto import decrypt_value, encrypt_value


def generate_totp_secret():
    return pyotp.random_base32()


def enroll_totp(user):
    secret = generate_totp_secret()
    user.totp_secret_encrypted = encrypt_value(secret)
    user.totp_enrolled_at = None
    user.save(update_fields=["totp_secret_encrypted", "totp_enrolled_at"])
    return secret


def provision_recovery_codes(user):
    plaintext = [secrets.token_urlsafe(10) for _ in range(10)]
    user.mfa_recovery_codes = [
        hashlib.sha256(code.encode("utf-8")).hexdigest() for code in plaintext
    ]
    user.save(update_fields=["mfa_recovery_codes"])
    return plaintext


def verify_totp(user, code):
    secret = decrypt_value(user.totp_secret_encrypted)
    if not secret:
        return False
    return pyotp.TOTP(secret).verify(str(code), valid_window=1)


def consume_recovery_code(user, code):
    digest = hashlib.sha256(str(code).encode("utf-8")).hexdigest()
    if digest not in (user.mfa_recovery_codes or []):
        return False
    user.mfa_recovery_codes = [item for item in (user.mfa_recovery_codes or []) if item != digest]
    user.save(update_fields=["mfa_recovery_codes"])
    return True
