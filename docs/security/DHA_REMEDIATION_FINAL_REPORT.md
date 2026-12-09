# CITRAMAC — DHA Remediation Final Report

**Report date:** 2026-12-09
**Source:** DHA Gap Register & Remediation Plan, Version 1.1, dated 8 December 2026

## Executive summary

Repository-side remediation progressed across audit, authentication, attachment, encryption, sessions, backup and infrastructure preparation. No production deployment or live infrastructure change was performed. No external penetration test or live DR test is claimed.

## Implementation evidence

- Audit PII redaction in `backend/apps/sysadmin_audit/signals.py`.
- Named lockout/MFA/access-denied actions and migration in `backend/apps/sysadmin_audit/` and `backend/apps/accounts/`.
- Audit metadata and SHA-256 chain fields implemented in audit models, middleware and migrations.
- M2M role/branch/permission audit handlers in `backend/apps/accounts/apps.py`.
- AES-GCM credential encryption with Fernet backward compatibility in `backend/apps/tenancy/crypto.py`.
- TOTP enrollment, confirmation, recovery codes and reset endpoints added.
- Patient identity encryption/blind-index fields and reversible migration added.
- Attachment SHA-256 field, migration and preview/download verification added.
- Refresh-token idle/absolute expiration enforcement added.
- Restic backup script, systemd timer/service and pgBackRest preparation added.
- Redis exact tags pinned; TLS 1.3 ingress annotation and public-media blocks added.
- Coverage gate, Playwright smoke, k6 smoke and ZAP baseline preparation added.

## Test evidence

Passed locally with UV:
- Django system check: no issues.
- Python compileall: passed.
- Focused database-independent remediation tests: 4 passed via UV with pytest-django explicitly loaded.

Database-dependent tests could not run locally because no PostgreSQL/Redis service is available and Docker was not started or installed. CI PostgreSQL/Redis services remain the server-side test environment.

## Database migrations created

- `backend/apps/sysadmin_audit/migrations/0012_security_audit_actions.py`
- `backend/apps/sysadmin_audit/migrations/0013_audit_metadata.py`
- `backend/apps/sysadmin_audit/migrations/0014_audit_hash_chain.py`
- `backend/apps/accounts/migrations/0034_totp_mfa.py`
- `backend/apps/security/migrations/0005_session_token_defaults.py`
- `backend/apps/client_registry/migrations/0034_attachment_sha256.py`
- `backend/apps/client_registry/migrations/0035_encrypted_patient_identifiers.py`

## Outstanding external dependencies

- Live off-site S3/restic bucket, credentials, Object Lock and heartbeat.
- WAL/PITR provider configuration and real restore test.
- Standby hosting, managed PostgreSQL and warm failover.
- P-256 JWT keys and secure key rotation.
- PostgreSQL/Redis TLS certificates and `verify-full`/certificate verification.
- DR team names and alternates.
- Central Graylog/Fluent Bit endpoint and notification recipients.
- Disk/provider encryption evidence.
- Traefik/Gateway replacement verification.
- External penetration testing and DHA approval.

## Management decisions required

- RTO/RPO approval for 24-hour objectives.
- Audit and backup retention periods.
- TOTP fallback/reset policy.
- 99.9% availability commitment funding/evidence.
- AI provider data-processing agreement and cross-border transfer approval.
- DHA identifier systems, legal/statutory citations and HIE mapping decisions.

## Current readiness assessment

Repository-side security controls are substantially improved, but production DHA readiness cannot be declared verified until database migrations, server tests, live backup/restore/PITR, standby infrastructure, TLS, central logging, external testing and management approvals are evidenced.
