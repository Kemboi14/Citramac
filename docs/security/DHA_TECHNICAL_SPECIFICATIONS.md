# DHA — Technical Specifications Document

**Status:** repository evidence prepared; production decisions pending.

## Core stack
- Django/DRF backend, PostgreSQL, Redis/Celery, React/Vite frontend.
- FHIR R4 4.0.1 contract; Kenya Core and HL7 validation gates.
- PostgreSQL RLS and organization/branch tenant context.
- JWT authentication with 15-minute access and rotating refresh tokens.
- TOTP-capable account fields and email/SMS OTP fallback.

## External placeholders
- `VERIFY_ME_GRAYLOG_HOST`
- `VERIFY_ME_CITRAMAC_WAL_BACKUP_BUCKET`
- `VERIFY_ME_S3_ENDPOINT`
- `VERIFY_ME_REGION`
- JWT P-256 private/public keys
- Deployed certificate and hostname inventory

No external service is represented as deployed without environment evidence.
