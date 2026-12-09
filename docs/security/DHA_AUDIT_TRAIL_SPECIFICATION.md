# DHA — Audit Trail Specification

**Status:** IMPLEMENTED/PARTIAL; management decisions required.

- Append-only ORM protection and PostgreSQL trigger: implemented.
- PII field redaction: implemented for national ID, passport, phone, email, address and emergency identifier fields.
- Hash chain `prev_hash`/`entry_hash`: implemented with migration and daily verifier preparation.
- Metadata: session ID, outcome, environment, service and request ID fields implemented.
- Account lockout, MFA failure and access-denied actions: implemented in code and migration.
- Many-to-many role/branch/permission audit: implemented.

**Remaining evidence:** PostgreSQL migration execution, concurrent-write test, daily verifier pass, centralized delivery and retention approval.

No audit row may contain a plaintext authentication code, password, OTP, patient ID number or request payload.
