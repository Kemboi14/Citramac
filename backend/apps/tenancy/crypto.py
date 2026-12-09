"""
Symmetric encryption for at-rest secrets that must never be stored in
plaintext — e.g. Branch.sha_api_credentials_encrypted (docs/04-MULTI-TENANCY.md
§4.5: "DHA/SHA credentials ... stored encrypted"). Uses Fernet (AES-128-CBC +
HMAC, authenticated) keyed from settings.FIELD_ENCRYPTION_KEY.

Deliberately app-layer symmetric encryption rather than a DB-level pgcrypto
column: it keeps the key out of the database entirely (a stolen DB dump alone
can't decrypt), matching the same "defense in depth" posture as the RLS
policies in apps/tenancy/rls.py.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings


def _fernet():
    return Fernet(settings.FIELD_ENCRYPTION_KEY)


def _aes_key():
    raw = str(settings.FIELD_ENCRYPTION_KEY).encode("utf-8")
    try:
        decoded = base64.urlsafe_b64decode(raw)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass  # nosec B110 — unsupported base64 formats intentionally fall back to SHA-256
    return hashlib.sha256(raw).digest()


def encrypt_value(plaintext: str) -> str:
    if not plaintext:
        return ""
    import os

    key_id = getattr(settings, "FIELD_ENCRYPTION_KEY_ID", "k1")
    nonce = os.urandom(12)
    ciphertext = AESGCM(_aes_key()).encrypt(
        nonce,
        plaintext.encode("utf-8"),
        key_id.encode("ascii"),
    )
    return "gcm:v1:{kid}:{nonce}:{ciphertext}".format(
        kid=key_id,
        nonce=base64.urlsafe_b64encode(nonce).decode("ascii"),
        ciphertext=base64.urlsafe_b64encode(ciphertext).decode("ascii"),
    )


def decrypt_value(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    if ciphertext.startswith("gcm:v1:"):
        try:
            _, _, key_id, nonce_b64, ciphertext_b64 = ciphertext.split(":", 4)
            nonce = base64.urlsafe_b64decode(nonce_b64)
            encrypted = base64.urlsafe_b64decode(ciphertext_b64)
            plaintext = AESGCM(_aes_key()).decrypt(
                nonce,
                encrypted,
                key_id.encode("ascii"),
            )
            return plaintext.decode("utf-8")
        except Exception:
            return ""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return ""
