import hashlib
import hmac

from django.conf import settings

from apps.tenancy.crypto import decrypt_value, encrypt_value


def encrypt_identifier(value):
    return encrypt_value(str(value).strip()) if value else ""


def decrypt_identifier(ciphertext):
    return decrypt_value(ciphertext) if ciphertext else ""


def blind_index(value):
    if not value:
        return ""
    key = str(settings.FIELD_ENCRYPTION_KEY).encode("utf-8")
    normalized = str(value).strip().casefold()
    return hmac.new(key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
