# CITRAMAC — DHA Gap Register Initial Codebase Audit

**Audit date:** 2026-12-09
**Basis:** CITRAMAC — DHA Gap Register & Remediation Plan, Version 1.1, dated 8 December 2026
**Scope:** repository source, Django configuration, PostgreSQL/RLS architecture, frontend, Docker/Kubernetes, Terraform, CI/CD, deployment scripts and existing security documentation references.
**Status:** Stage 1 repository audit only. No production code or infrastructure has been changed.

## 1. Executive findings

CITRAMAC already has substantial security and clinical-workflow foundations, including tenant-scoped models, PostgreSQL RLS migrations, JWT sign-in, OTP, Redis-backed auth controls, append-only audit entries, attachment preview/download authorization, Prometheus/Kubernetes health probes, container scanning and deployment promotion workflows. The most significant gaps are operational and cryptographic hardening rather than missing application skeletons:

1. **Backups are local and incomplete.** `backend/scripts/backup_db.sh` creates a custom-format PostgreSQL dump, but has no encryption, off-site object storage, Object Lock, retention, media backup, checksum verification or heartbeat.
2. **Audit immutability is partial.** The application blocks ORM mutation and PostgreSQL has an append-only trigger, but audit rows have no hash chain, concurrency-safe chain fields or integrity verification task.
3. **Sensitive identifiers are plaintext.** Patient national ID/passport fields and emergency-contact ID/phone fields are Django `CharField`s with no field-level authenticated encryption or blind index.
4. **JWTs use SimpleJWT defaults rather than ES256.** The project has short-lived access and rotated refresh tokens, but no P-256 ES256 key configuration or migration/runbook found.
5. **Internal traffic and in-cluster services are not fully protected.** Database/Redis URLs, Compose and VPS Redis use plain `postgres://`/`redis://` patterns, and Redis is not authenticated/TLS-protected.
6. **Server and application media are filesystem-local.** This is compatible with authenticated attachment APIs, but direct nginx exposure and backup/storage isolation require configuration hardening.
7. **Automation coverage exists but acceptance gates are incomplete.** CI has FHIR, tenant, lint, dependency, secret and Trivy image scanning components, but no 80% coverage failure gate, Playwright, k6 or ZAP baseline found.
8. **Multiple external dependencies remain.** Standby hosting, provider storage, secrets-manager accounts, certificates, WAL/PITR services, DNS, central logging, team identities, legal/management decisions and external penetration testing cannot be resolved only from this repository.

## 2. Architecture audit

### Application

- Django 5 / Django REST Framework in `backend/`.
- React 19 / TypeScript / Vite in `frontend/`.
- Celery for worker/beat tasks, Redis for broker/cache/rate limits.
- PostgreSQL with one app per healthcare domain and shared FHIR-oriented clinical resources.
- Binding clinical specification: `guide.md`; FHIR R4 4.0.1 and Kenya Core 1.0.0 conformance gates are in CI.

Relevant paths:

- `backend/config/settings/base.py`
- `backend/config/settings/{dev,staging,production,test}.py`
- `backend/config/middleware.py`
- `backend/config/exceptions.py`
- `backend/config/urls.py`
- `backend/apps/tenancy/`
- `backend/apps/accounts/`
- `backend/apps/sysadmin_audit/`
- `backend/apps/client_registry/`
- `backend/apps/security/`
- `frontend/src/`

### Tenant isolation

- TenantScoped models and organization/branch context are implemented in `backend/apps/tenancy/`.
- PostgreSQL RLS migrations exist throughout domain apps.
- `TenantMiddleware` binds organization context and sets `app.current_org_id` before application queries.
- JWT authentication rebinds tenant context in `apps.accounts.authentication.TenantAwareJWTAuthentication`.
- Tenant-isolation tests are a dedicated CI gate.
- Existing source also uses PostgreSQL/ORM operations that require review against RLS and audit-trigger behavior.

Migration risk: adding field ciphertext and blind-index columns is data-migration-sensitive; it must preserve HIE search and existing identifiers. Adding audit-chain fields, append-only rules and least-privilege roles must occur in reversible migrations with explicit test databases.

### Authentication and sessions

- Multi-step activation/login is in `backend/apps/accounts/auth_views.py`.
- OTP is database-backed where applicable and Redis-backed where counters/cooldowns are required.
- Access tokens are 15 minutes; refresh tokens rotate and are blacklisted after rotation.
- Session and CSRF cookie settings are hardened in production/staging.
- `SecurityPolicy` exposes password, MFA adoption, account lockout and session policy concepts.
- Existing login lockout and OTP attempt controls are cache/DB-aware but not yet mapped completely to the required named audit events.

### Audit trail

- `backend/apps/sysadmin_audit/models.py` has append-only queryset and model save/delete protections.
- Migration `0006_append_only_trigger.py` rejects SQL UPDATE/DELETE on the audit table.
- `backend/apps/sysadmin_audit/signals.py` audits local-app writes and hashes/redacts selected clinical or encrypted fields.
- `AuditMiddleware` supplies request IP/request ID and client-record read events.
- Some sensitive PII classes are not yet fully covered in `MODEL_CONTENT_FIELDS` (national ID, passport, phone, email, address and emergency identifiers/contact fields require explicit review).

### Media and attachments

- Attachments use Django `FileField(upload_to="attachments/%Y/%m/")` in `backend/apps/client_registry/models.py`.
- Patient avatars use `avatars/patients/%Y/%m/`.
- `MEDIA_ROOT` is `/app/mediafiles` in containers and `/opt/citramac/mediafiles` is mounted by production Compose.
- Preview/download is implemented through authenticated API endpoints in `attachment_access.py` and `AttachmentViewSet`.
- `DEBUG=True` Django static serving exists only for development; production frontend nginx has no explicit `/media/` route. This is a positive default, but host-level proxy/nginx and ingress routing must still be verified.
- Integrity hashes and corruption verification are not currently model fields or download checks.

### Infrastructure

- Docker Compose exists for development and production single-server deployment.
- Kubernetes Kustomize overlays exist for dev/staging/production/VPS/live.
- An nginx Ingress is the current controller class in `infra/k8s/base/ingress.yaml`; migration is prepared but not replaced.
- VPS and Compose Redis use floating `redis:7` tags in some locations.
- PostgreSQL volumes and host paths exist, but provider/disk encryption is not evidenced by repository configuration.
- Kubernetes external secrets integrate AWS Secrets Manager by remote key.
- Prometheus, Alertmanager and Grafana manifests exist, but alert coverage and notification delivery require environment verification.
- Terraform includes EKS/RDS/VPC/storage modules and environment overlays, with AWS EKS pipeline disabled unless explicitly enabled.

### CI/CD

- CI runs tenant, FHIR, HL7 validator, secret scan, Bandit, pip-audit, frontend audit/build/tests and migrations check.
- Trivy image scanning is implemented for GitHub Actions builds; production/staging AWS promotion is gated by environment and workflow settings.
- Build/scan workflow currently requires repository variable `AWS_PIPELINE_ENABLED=true` and external AWS credentials to enable EKS/Staging/Production jobs.
- CI coverage report is generated but `--cov-fail-under=80` is not configured.
- No Playwright, k6 or OWASP ZAP baseline workflow was found.

## 3. Existing implementation by area

| Area | Existing implementation | Evidence | Key limitation |
|---|---|---|---|
| Database | PostgreSQL 16; RLS migrations; tenant middleware | `infra/k8s/overlays/vps/postgres.yaml`, `backend/apps/tenancy/rls.py`, tenancy middleware | Runtime/migration owner separation, TLS, WAL/PITR remain |
| Authentication | Multi-step OTP login; JWT access/refresh; lockout controls | `auth_views.py`, `authentication.py`, `throttling.py`, `tokens.py` | ES256, TOTP, session 8-hour absolute server-side binding not complete |
| Encryption | Fernet for credentials; Django secret key settings | `apps/tenancy/crypto.py`, settings, test coverage | Credential migration to AES-GCM incomplete; national/ID fields plaintext |
| Audit | Signals, append-only model, DB trigger, request metadata | `sysadmin_audit/` | No hash chain, outcome/service/environment/session fields, complete PII redaction |
| Media | Authenticated preview/download; approval workflow | `attachment_access.py`, `AttachmentViewSet` | No checksum, PDF signing, public-route evidence, avatar authorization |
| Backup | Custom-format `pg_dump` and scratch restore script | `backend/scripts/{backup_db.sh,restore_db.sh,verify_restore.py}` | No encryption, off-site transfer, media, retention, checksum, heartbeat or schedule |
| Monitoring | `/healthz`, Prometheus, Grafana, Alertmanager | `config/urls.py`, `config/metrics.py`, `infra/k8s/base/monitoring/` | DB-only health check; Redis/backup/certs/notification rules need verification |
| Deployment | Docker/Kubernetes/Terraform/CI promotion | `.github/workflows/*`, `infra/k8s/*`, `infra/terraform/*` | AWS pipeline not provisioned; no warm standby evidence; no replacement ingress evidence |
| Testing | Extensive Django tests, tenant isolation, FHIR conformance | `backend/apps/**/tests.py`, CI | 80% gate and E2E/load/ZAP/DR tests remain |

## 4. Gap-to-source mapping

| Gap | Current source/evidence | Assessment | Status |
|---|---|---|---|
| G01 | `backend/scripts/backup_db.sh` | Local custom-format dump only | IN_PROGRESS |
| G02 | `infra/docker-compose.prod.yml`, attachment/photo models | Media volume exists | IN_PROGRESS |
| G03 | ExternalSecrets manifest, production secret settings | Central-secret preparation exists | IN_PROGRESS |
| G04 | `verify_restore.py`, restore script | Selective restore prep; no documented DR test | IN_PROGRESS |
| G05 | VPS/Kubernetes/Terraform structures | Single/warm standby options not provisioned or verified | NOT_STARTED |
| G06 | No WAL-G/pgBackRest/WAL archive configuration found | Missing | NOT_STARTED |
| G07 | No DR-01/02/03 runbooks found | Missing | NOT_STARTED |
| G08 | Health, Prometheus, Alertmanager manifests | Partial monitoring; Redis/backups/certs/SMTP/SMS alerts incomplete | IN_PROGRESS |
| G09 | Docker volume, K8s manifests, Terraform RDS/storage modules | Provider/disk encryption not evidenced | IN_PROGRESS |
| G10 | `Patient.national_id`, `passport_number`, `EmergencyContact.id_number` | Plaintext fields | NOT_STARTED |
| G11 | HTTPS/Kubernetes URLs; external-secret and config maps | Postgres/Redis TLS verification missing | IN_PROGRESS |
| G12 | `SIMPLE_JWT` 15-minute access; HS256 default; refresh rotation | No ES256 key pair/config/migration | IN_PROGRESS |
| G13 | AWS External Secrets + SecretStore; no key inventory | Partial central secrets | IN_PROGRESS |
| G14 | `apps/tenancy/crypto.py` uses Fernet | AES-GCM migration missing | NOT_STARTED |
| G15 | TLS ingress/cert-manager, nginx headers | TLS version/cipher/testssl evidence missing | IN_PROGRESS |
| G16 | Attachment preview/download authorization | No checksum/signature verification or pyHanko found | IN_PROGRESS |
| G17 | Email/SMS OTP/MFA flag | No django-otp/TOTP enrollment/recovery codes found | IN_PROGRESS |
| G18 | 15-minute access, 7-day refresh, Django session age 1h | Refresh remains configurable 7 days; absolute idle server enforcement incomplete | IN_PROGRESS |
| G19 | Cache/OTP/HIE throttles | No complete DRF anonymous/auth/MFA/password reset global policy | IN_PROGRESS |
| G20 | `SecurityHeadersMiddleware`, nginx security headers | CSP unsafe-inline, no nonce/hash path | IN_PROGRESS |
| G21 | `sysadmin_audit/signals.py` | Some content redaction; PII model fields need explicit coverage | IN_PROGRESS |
| G22 | Append-only model and trigger | No prev_hash/entry_hash, verification or chain alert | IN_PROGRESS |
| G23 | ExternalSecret and RLS model | No evidence of owner/runtime/migration separate DB roles | IN_PROGRESS |
| G24 | Account lockout counters | No named ACCOUNT_LOCKED audit event at threshold/repetition found | IN_PROGRESS |
| G25 | OTP verification failures | No named MFA_FAILED with expired/wrong/other reasons found | IN_PROGRESS |
| G26 | Custom DRF exception handler | No access-denied audit event integration found | NOT_STARTED |
| G27 | Generic model signals plus M2M save behavior | Many-to-many role/branch/permission changes need explicit audit tests | IN_PROGRESS |
| G28 | Audit has request_id/source_ip; no session/outcome/environment/service | Missing fields | NOT_STARTED |
| G29 | Structlog JSON; Prometheus/Grafana | No shipping/central retention/redaction evidence | IN_PROGRESS |
| G30 | Generic signal audit; known application `.update()` operations | Nine+ operations require explicit replacement/explicit audit review | IN_PROGRESS |
| G31 | Gunicorn Docker; no lifecycle hook audit found | Missing SYSTEM_START/STOP | NOT_STARTED |
| G32 | Terraform/CI infrastructure workflows | No application audit events for cert/firewall/secrets/Terraform found | NOT_STARTED |
| G33 | Some export endpoints and export view/action coverage | Billing/CSV/XLSX complete audit metadata needs inventory | IN_PROGRESS |
| G34 | Retention app exists | No encryption/archive/partition/retrieval strategy evidence | IN_PROGRESS |
| G35 | Security alerts and Alertmanager config | No event-threshold delivery/delivery-failure audit pipeline found | IN_PROGRESS |
| G36 | Authenticated attachment preview/download | Public-route exposure mostly avoided; avatars and host nginx need evidence/tests | IN_PROGRESS |
| G37 | Docker and 2-replica K8s structures | No 99.9% deployment evidence or warm standby | IN_PROGRESS |
| G38 | nginx ingress controller | Replacement migration/verification missing | IN_PROGRESS |
| G39 | CI tests/FHIR/Trivy/dependencies | No 80% gate, Playwright, k6, ZAP baseline found | IN_PROGRESS |
| G40 | Trivy build scan and immutable SHA tags | Signed/provenance and exact production image verification need hardening | IN_PROGRESS |
| G41 | Staging and manual production promotion | 24-hour observation/approval and exact-digest promotion need formal implementation | IN_PROGRESS |
| G42 | `care_pathway/psy_ai.py`, platform AI setting | Provider/data/legal controls require review | IN_PROGRESS |
| G43 | Docker/CI/K8s Redis references | Redis tags float (`redis:7`) in Compose/Kubernetes/CI | NOT_STARTED |
| G44 | No `docs/security/` before this audit | Seven DHA documents/placeholders need resolution | IN_PROGRESS |

## 5. Critical implementation risks

- **FHIR/clinical behavior:** no field or clinical workflow change should proceed without guide.md confirmation of resource/profile/terminology binding and reversibility. National-ID encryption is identity data but may affect HIE matching and serializers.
- **Encryption migration:** existing Fernet ciphertext must remain decryptable while AES-GCM migration is added. Never rotate `FIELD_ENCRYPTION_KEY` before migration and recovery validation.
- **Database roles:** the existing migration role setup in CI uses a single app role with `CREATEDB`, so production least privilege must be designed separately.
- **Audit chain:** retroactive chain backfill needs a deterministic migration and concurrent-write strategy. Existing audit trigger should be retained during rollout.
- **Session changes:** refresh cookies and existing refresh tokens require overlap/transition behavior before ES256 and refresh lifetime changes.
- **Media:** nginx/ingress/static routing must be tested, because preview responses currently return files from the Django API and must not break.
- **DR:** no live backup or standby can be claimed until credentials, provider and target systems exist.

## 6. External dependencies and management decisions

- PostgreSQL and object-storage provider, regions and S3-compatible credentials.
- Backup repository passwords and two authorized backup custodians.
- P-256 JWT private key, KMS/Vault/Infisical integration and key inventory.
- TOTP recovery-policy approval and fallback policy.
- RTO/RPO confirmation, though gap targets are RTO 24h/RPO 24h pending management approval.
- DR team names and alternates, escalation and communication channels.
- Audit retention period and legal/regulatory approval.
- 99.9% availability target and managed PostgreSQL/standby funding.
- Central logging target and recipients for email/SMS alerts.
- Certificate and hostname inventory.
- DHA/HIE identifier systems, external AI provider/DPA/cross-border transfer approval.
- Independent penetration tester and DHA submission evidence.

## 7. Proposed controlled sequence

1. **Phase 0 code hardening:** audit PII redaction, lockout/MFA/access-denied events, attachment access, local backup scripts and operational heartbeat/monitoring preparation.
2. **Identity and transport:** AES-GCM blind-index migration, ES256, PostgreSQL/Redis TLS, CSP, TOTP and server-side session limits.
3. **Audit integrity:** hash chain, separate DB roles, session/outcome metadata, M2M audit, export audit and integrity verification.
4. **Infrastructure resilience:** restic/retention/object lock, WAL-PITR, standby Terraform, DR runbooks, centralized logging and alert rules.
5. **Supply chain and operations:** Redis pinning, ingress migration preparation, exact immutable promotion, PDF signing/checksum, Retention/AI controls and test gates.
6. **Documentation and verification:** complete seven DHA documents, generate tracker/final report and run actual automated test suites.

This audit establishes the evidence base. No implementation beyond the requested Stage 1 documentation is started in this step.
