# CITRAMAC — DHA Gap Register Tracker

**Updated:** 2026-12-09
**Source:** DHA Gap Register & Remediation Plan, Version 1.1, dated 8 December 2026

Status meanings: `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED`, `TESTED`, `DEPLOYED`, `VERIFIED_EXTERNALLY`, `BLOCKED`, `MANAGEMENT_APPROVAL_REQUIRED`.

| Gap | Status | Implementation/evidence | Tests | Deployment/external dependency |
|---|---|---|---|---|
| G01 | IN_PROGRESS | Existing custom-format pg_dump script; encrypted restic/object-lock automation pending | Not yet executed | S3-compatible provider, off-site location, credentials |
| G02 | IN_PROGRESS | Media volume and attachment APIs exist | Existing attachment tests | Add off-site media backup and restore drill |
| G03 | IN_PROGRESS | AWS External Secrets and KMS-oriented manifests exist | No dedicated key recovery test yet | Custodians, secrets manager, cloud credentials |
| G04 | IN_PROGRESS | Restore and verifier scripts exist | No formal DR test yet | Server/provider, management RTO/RPO approval |
| G05 | NOT_STARTED | No standby environment evidence | None | Provider and standby infrastructure |
| G06 | IN_PROGRESS | WAL archive/PITR configuration in progress; code/config/runbook preparation exists | None | WAL storage, DB credentials, PITR test environment |
| G07 | IN_PROGRESS | Audit plan identifies runbooks; code/config/runbook preparation exists | None | Management team names and alternates |
| G08 | IN_PROGRESS | Health, Prometheus, Grafana, Alertmanager manifests exist | Existing health tests | SMTP/SMS recipients, provider credentials |
| G09 | IN_PROGRESS | Volume/PVC/RDS definitions exist | None | Provider encryption evidence |
| G10 | IN_PROGRESS | Plain identifier fields exist; ciphertext/blind-index fields and reversible migration added | No encryption tests yet | Owner/HIE identifier confirmation and field-key rollout |
| G11 | IN_PROGRESS | HTTPS ingress exists | No internal TLS verification yet | Certificates and CA verification |
| G12 | IN_PROGRESS | SimpleJWT 15-minute access and rotating refresh | Existing token lifetime tests | P-256 private key/KMS and transition |
| G13 | IN_PROGRESS | AWS External Secrets manifest exists | None | Vault/Infisical/cloud KMS and account |
| G14 | IMPLEMENTED (source) | Fernet credential implementation exists; AES-GCM new ciphertext with Fernet fallback | Existing encrypted credential tests | AES-GCM migration and key inventory |
| G15 | IN_PROGRESS | Ingress TLS/cert-manager exists | No testssl evidence yet | Deployed host and TLS policy |
| G16 | IN_PROGRESS | Approved attachment downloads exist; SHA-256 upload/download verification added | Existing attachment authorization tests | pyHanko signing key and PDF verification policy |
| G17 | IN_PROGRESS | Email/SMS OTP exists; TOTP fields, QR, verify, recovery code and reset endpoints added | Existing OTP tests | TOTP policy, recovery policy, MFA package |
| G18 | IN_PROGRESS | 15-minute access, refresh rotation; 8-hour absolute/15-minute idle claims and refresh checks added | Existing lifetime tests | 8-hour absolute idle revocation tests |
| G19 | IN_PROGRESS | Auth/HIE cache throttles exist | Existing throttle tests | Redis-backed production verification |
| G20 | IN_PROGRESS | CSP middleware and security headers exist | Header tests exist | Remove unsafe-inline and browser verification |
| G21 | IMPLEMENTED (source) | Partial audit redaction exists; PII fields fingerprinted in audit diffs | Existing encrypted/clinical redaction tests | Complete PII field redaction and tests |
| G22 | IN_PROGRESS | Append-only ORM/model/DB trigger exist; chain fields, migration and task added | Existing mutation tests | Hash chain migration/verification/alert |
| G23 | IN_PROGRESS | RLS and secret manifests exist | Tenant isolation tests | Separate database owners/runtime/migration roles |
| G24 | IMPLEMENTED (source) | Login lockout exists; named account lockout/MFA-failure/access-denied actions and request metadata | Existing lockout tests | Named ACCOUNT_LOCKED event evidence |
| G25 | IMPLEMENTED (source) | OTP failures exist; named account lockout/MFA-failure/access-denied actions and request metadata | Existing OTP failure tests | Named MFA_FAILED event evidence |
| G26 | IMPLEMENTED (source) | DRF custom exception handler exists; named account lockout/MFA-failure/access-denied actions and request metadata | Existing exception tests | ACCESS_DENIED audit integration |
| G27 | IMPLEMENTED (source) | Generic model signals exist; m2m role/branch/permission audit handlers added | No dedicated M2M tests yet | Role/branch/permission m2m audit |
| G28 | IMPLEMENTED (source) | Request IP/request ID exist; audit metadata fields and middleware session hashing added | Partial audit metadata tests | session/outcome/environment/service fields |
| G29 | IN_PROGRESS | Structlog/Prometheus manifests exist | Partial logging tests | Fluent Bit/Graylog provider and account |
| G30 | IN_PROGRESS | Generic signal plus some explicit audit writes | Existing audit tests | Inventory/replace remaining bulk bypasses |
| G31 | NOT_STARTED | No lifecycle audit integration found | None | Gunicorn lifecycle hooks and deployment |
| G32 | NOT_STARTED | No infrastructure audit event integration found | None | Cloud audit/CI integration |
| G33 | IN_PROGRESS | Some export actions exist | Partial export tests | Complete CSV/XLSX/billing audit metadata |
| G34 | IN_PROGRESS | Retention app exists | Existing retention tests | Partition/archive/legal-period decision |
| G35 | IN_PROGRESS | Security evaluation and Alertmanager exist | Partial alert tests | Periodic event thresholds and delivery failure |
| G36 | IN_PROGRESS | Authenticated attachment APIs exist; nginx/Ingress blocks added; authenticated API preview/download and upload tests remain | Existing attachment authorization tests | Block public host `/media/` and verify avatars |
| G37 | IN_PROGRESS | Docker and 2-replica K8s options exist | Existing rollout structure | Warm standby/managed PostgreSQL/SLO evidence |
| G38 | IN_PROGRESS | nginx ingress controller exists | No replacement test yet | Traefik/Gateway API and verified migration |
| G39 | IN_PROGRESS | Django/Playwright unit base, FHIR, dependency gates exist; coverage gate and test assets/configuration added | CI tests execute | 80% gate, ZAP, k6, Playwright CI and pen-test scope |
| G40 | IN_PROGRESS | Trivy image scan exists | Scan workflow defined | Signed/provenance exact-digest production evidence |
| G41 | IN_PROGRESS | Staging/manual production workflows exist | Deployment gates exist | 24-hour/approval settings and exact digest evidence |
| G42 | IN_PROGRESS | AI setting integration exists | Existing AI tests | Provider/DPA/privacy approval; feature remains controlled |
| G43 | IMPLEMENTED (source) | Redis float tags exist; Redis exact tag pinned across CI, Compose and VPS Kubernetes | None | Pinned immutable Redis/Valkey image |
| G44 | IN_PROGRESS | Initial audit/plan and tracker exist | Document inventory pending | Management decisions and external evidence |

### 2026-12-09 test evidence

- Django system check: PASSED.
- Migration dry-run: PASSED — no missing model migrations detected; PostgreSQL migration history not available locally.
- Ruff remediation lint: PASSED.
- Focused UV crypto/TOTP/PII tests: 4 PASSED.
- Database-backed hash-chain, tenant, attachment, and migration tests: NOT RUN locally; CI PostgreSQL/Redis execution remains required.
