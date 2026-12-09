# DHA — Encryption Implementation Specification

## Implemented code
- AES-256-GCM envelopes for credentials and TOTP/field secrets, with key identifier and 12-byte random nonce.
- Backward-compatible Fernet decryption for existing credential ciphertext.
- HMAC-SHA256 blind indexes for patient national ID, passport and emergency contact ID.
- AES-GCM migration fields and reversible migration code prepared.
- Attachment SHA-256 integrity fields and preview/download verification.

## Key management
- `FIELD_ENCRYPTION_KEY` and `FIELD_ENCRYPTION_KEY_ID` remain environment/secret-manager sourced.
- JWT signing uses ES256 in production settings; private and public keys must be supplied as approved P-256 secret values.
- Key rotation is overlap-compatible only after key-inventory and migration approval.

## Verification pending
- Migration executed against real data.
- Key recovery exercised by two custodians.
- PostgreSQL/Redis TLS with certificate verification demonstrated.
- Disk/provider encryption evidence captured.
