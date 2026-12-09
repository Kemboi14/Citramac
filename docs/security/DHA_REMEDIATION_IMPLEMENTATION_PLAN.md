# CITRAMAC — DHA Gap Remediation Implementation Plan

**Plan date:** 2026-12-09
**Input:** DHA Gap Register & Remediation Plan, Version 1.1 (8 December 2026)
**Precondition:** implementation follows `guide.md`, including resource/profile/terminology confirmation before clinical-field changes.
**Execution rule:** controlled logical tasks, tests after each task, no production infrastructure change or destructive migration without explicit approval.

## Priority model

- **P0:** loss of PHI, backup/restore, account/crypto/audit integrity, public attachment exposure.
- **P1:** identity, transport, MFA, sessions, tenant/audit metadata, infrastructure resilience.
- **P2:** supply-chain, logging, documentation, availability and continuous testing.

## Cross-cutting dependencies

- **Database:** reversible migrations, tenant/RLS preservation, migration-role separation, PostgreSQL 16 WAL support.
- **Secrets:** no secret value in source/log/export; key identifiers for rotated credentials.
- **Tests:** Django unit/API/integration/tenant/audit/migration tests plus frontend, ZAP, k6 and Trivy evidence.
- **Clinical:** national identifier and emergency identifier changes require owner confirmation of FHIR/Patient.identifier mapping and HIE behavior; no new codes or canonical URIs are invented.

## Remediation backlog

| Gap | P | Existing implementation | Required changes | Files/areas affected | Dependencies/migration | Test requirements | Deployment/external action |
|---|---|---|---|---|---|---|---|
| G01 | P0 | Local custom-format pg_dump | Restic/secure encrypted backup, pg_dump custom format, S3 Object Lock, SHA-256, retention, logging, heartbeat, systemd timer | `backend/scripts/`, `infra/`, `docs/security/` | Object-store credentials, bucket policy; no schema migration | checksum, failure, restore and retention tests | S3 provider, off-site location, schedule, service account |
| G02 | P0 | `/opt/citramac/mediafiles` Compose volume; media models | Include `attachments/`, avatars, documents; permissions/structure; completeness manifest; restore verification | backup scripts, Docker/K8s volume/PVC, verify script | Storage mount/PVC | file inventory, checksum, restore and visibility tests | Operator deploy; storage provider; off-site location |
| G03 | P0 | External Secrets/secret env | Secrets inventory, two-custodian recovery, rotation/recovery runbook, external KMS/Vault/Infisical preparation | secret manifests, env examples, docs | Existing Fernet/JWT keys | secret redaction, recovery/rotation tests where feasible | Custodians, secrets manager, approved key owners |
| G04 | P0 | Restore scratch database script and restore verifier | Fresh-server procedure, RTO/RPO report, media/config restore, functional verification, structured test report | DR scripts/docs/security | Requires G01/G02/G06 | restore, app smoke, data-age and duration recording | Management approval for RTO/RPO and actual test environment |
| G05 | P1 | Docker/K8s/Terraform skeleton | Secondary environment, PostgreSQL standby/managed replica, warm failover, DNS/runbook | `infra/k8s/`, Terraform, DNS/deployment docs | G04/G06 and provider accounts | failover/reconnect and rollback tests | Hosting provider; do not claim deployed until provisioned |
| G06 | P0 | No WAL archive | WAL-G/pgBackRest, independent archive, TLS creds, PITR timestamp procedure, archive monitoring | Postgres manifests/scripts/docs | Separate storage and credentials | simulated PITR and archive-failure tests | Backup storage, database admin, approved test date |
| G07 | P0 | No runbooks | DR-01 server rebuild, DR-02 ransomware, DR-03 selective restore | `docs/security/runbooks/` | G01-G06 | tabletop or drill evidence | Management names roles/alternates/escalation/communications |
| G08 | P0 | `/healthz`, Prometheus, Alertmanager, Grafana | Redis/DB/app/backup/cert checks, heartbeat, email/SMS routes, alert thresholds, storm suppression | health endpoint, metrics, monitoring manifests, tasks | SMTP/SMS credentials and Alertmanager routing | health, heartbeat, alert, failure-delivery tests | Recipients, credentials, provider routing |
| G09 | P1 | Volume/PVC/RDS declarations | Document/evidence disk/db/media encryption; encrypted volume options; verification procedures | infra Terraform/K8s/Compose/docs | Provider encryption capabilities | infrastructure verification script/policy tests | Cloud/provider evidence; management approval |
| G10 | P0 | Plain patient national/passport fields and emergency ID field | AES-256-GCM ciphertext/key ID/nonce, HMAC blind indexes, migration, rotation, serializers/log/export/audit redaction | client registry models/serializers/views/identity/HIE/audit/tests/migration | Key management and existing identifiers; reversible migration | encrypt/decrypt/tamper/nonce/key rotation/blind search/migration tests | Clinical/HIE owner confirmation; KMS key rollout |
| G11 | P1 | TLS ingress/cert-manager and HTTPS settings | PostgreSQL `sslmode=verify-full`; Redis `rediss://` auth/TLS cert verify; internal traffic restrictions | settings, Compose/K8s, DB/Redis manifests | CA/cert provisioning | connection-rejection and TLS verification tests | Provider certificates/CA; DNS/hosts |
| G12 | P1 | SimpleJWT, 15m access, refresh rotation | ES256 P-256 config, public verification key, private-key KMS, rotation overlap and tests | auth settings/tokens/tests/deployment docs | Keypair and external key storage | issue/verify/expiry/invalid signature/rotation tests | Secure key generation, transition announcement, existing-token overlap decision |
| G13 | P1 | AWS ExternalSecret | Vault/Infisical/KMS integration, key inventory, audit, access restrictions, credential/key recovery and rotation | external secrets, secrets docs, scripts | G03/G10/G12/G14 | secret fetch/denied-access/audit tests | Cloud/KMS account, custodians and access policy |
| G14 | P1 | Fernet credential encryption | AES-256-GCM envelope with key identifier; backward Fernet decrypt, re-encrypt/reconcile, legacy removal gate | `apps/tenancy/crypto.py`, credential models/serializers, migration | G13 and encrypted data migration | compatibility, tamper, migration, key rotation tests | Migration window and key backup; no legacy removal until verification |
| G15 | P1 | Cert-manager and nginx security headers | TLS 1.3 policy, cipher suite review, obsolete protocol removal, expiry monitor and testssl instructions | ingress/nginx configs, monitoring/docs | Certificate and controller support | config and testssl evidence | TLS test against deployed host |
| G16 | P1 | Authenticated attachment preview/download | SHA-256 model/on-upload; verify before return; pyHanko PDF signing/verification; signing key KMS | attachment models/views/printing/docs | G13/G14/G36 | checksum corruption/signature/verify tests | Signing policy/key provider and legal approval |
| G17 | P1 | Email/SMS OTP, `mfa_enabled` | django-otp TOTP enrollment QR, encrypted secrets, recovery codes, reset, fallback policy/audit | accounts/security models/views/serializers/frontend/tests | Maintained package and secret protection | enrollment, valid/invalid/expired/recovery/reset tests | MFA policy/approved fallback and communications |
| G18 | P1 | 15m access, 7d refresh, 1h Django session | Server-side 15m idle and 8h absolute for refresh/API, session start/id, password/security-change invalidation | auth views/tokens/middleware/security models/frontend/tests | G12 and G17 | idle, absolute, refresh replay, reset/invalidation tests | Cookie/token deployment strategy |
| G19 | P1 | Redis/cache auth throttles and HIE throttle classes | DRF scopes for anonymous/auth/auth endpoints/MFA/reset/HIE, Redis cache, policy docs | DRF settings/throttles/auth views/HIE views/tests | Redis availability; G11 | per-IP/user/endpoint limit and fail behavior tests | Redis/TLS deployment |
| G20 | P1 | CSP middleware but unsafe-inline | Remove unsafe-inline; nonce/hash support for audited Django Admin/Swagger/SPA where needed; test | CSP middleware, Swagger/admin configs, nginx CSP, frontend/tests | CSP-compatible templates | browser CSP violations and Playwright tests | Staging host verification |
| G21 | P0 | Partial audit content/secret fingerprinting | Explicit PII field map for national ID, passport, phone, email, address, emergency fields; preserve field-changed evidence | `sysadmin_audit/signals.py`, tests | G10 | PII diff assertions and serializer/audit tests | No external action |
| G22 | P0 | Append-only ORM + DB trigger | `prev_hash`, `entry_hash`, concurrent chain writer/advisory lock or trigger, migration, daily verifier, alert | audit models/migrations/signals/tasks/tests | Existing trigger; PostgreSQL | chain/mutation/concurrency/backfill/verifier tests | Alert routing; DB owner role evidence |
| G23 | P0 | RLS and External Secrets, app DB owner role in CI | Separate runtime/migration/owner roles; grant minimal privileges; mount migration secret only migration job | RLS migrations, deployment manifests, DB bootstrap docs | G09/G22 and provider role provisioning | negative privilege, RLS and migration test | DBA/provider approval and rollout |
| G24 | P0 | Lockout counters/cache | ACCOUNT_LOCKED at threshold and repeat responses with user/request context, no secrets | auth views/audit/tests | G28 | threshold/repeated-event tests | No external action |
| G25 | P0 | OTP verify failure counters | MFA_FAILED for wrong/expired/other verification; no code values | auth views/audit/tests | G17/G28 | wrong/expired/rejected MFA tests | No external action |
| G26 | P0 | Custom DRF exception handler | ACCESS_DENIED integration with user/org/request/method/endpoint/time/outcome, no payload | exceptions/middleware/audit/tests | G28 | DRF permission and tenant denial tests | No external action |
| G27 | P1 | Generic signals may miss M2M changes | Explicit m2m_changed audit for roles, branch access and Role.permissions | accounts/audit models/signals/tests | G28 | operation/ID/actor/org tests | No external action |
| G28 | P1 | Audit request ID/source IP | Add session_id, outcome, environment, service; consistent request ID sign-in/out/fail/API | audit models/middleware/auth/audit/tests/migration | G22 | sign-in/out/fail/normal API metadata tests | Environment/service identifiers config |
| G29 | P1 | Structlog JSON; Prometheus | Fluent Bit/Graylog integration, transport TLS, retention/redaction, app/infra/auth/audit shipping | logging config, infra monitoring/docs | Central log provider | transport, redaction, retention tests | Log platform account/DNS/cert/storage policy |
| G30 | P1 | Comments for some bulk operations; erasure explicit audit | Inventory nine real bypass operations and replace/save or explicit audit event | domain services/views/tasks/tests | G21/G22 | operation-specific audit tests | Review owner approval for behavior changes |
| G31 | P1 | Gunicorn | SYSTEM_START/STOP lifecycle hooks, audit/structured log, Celery/worker context | Gunicorn config, Django app startup, infra config/tests | G29 | lifecycle event tests | Deployment hooks verification |
| G32 | P1 | Terraform/CI actions | Audited cert/firewall/secret/Terraform changes; forward to central audit/log | CI, Terraform, scripts, audit integration/docs | G29/G28 | workflow and event tests | Cloud audit log integration and approvals |
| G33 | P1 | Export actions exist | Audit every CSV/XLSX including billing: type/user/time/count/org/filters/outcome; no dataset | all export views/serializers/tasks/audit/tests | G28/G21 | export API tests and audit assertions | No external action |
| G34 | P1 | `retention` app | Partitions, retention tiers, encrypted archive, checksum/retrieval/controlled access; legal period | retention app/migrations/tasks/storage/docs | G22/G29 and management decision | archive integrity/retrieval/access/partition tests | Legal/regulatory retention approval |
| G35 | P1 | Security alerts/Alertmanager | Periodic audit alert evaluation, thresholds, dedupe, recipients, delivery failure records | security/audit/tasks/monitoring/templates/tests | G24-G26/G29/G08 | threshold/dedupe/delivery-failure tests | Recipient and email/SMS credentials |
| G36 | P0 | Authenticated attachment/preview endpoints | Block `/media/` public routes, protect avatars, tenant/branch/IDOR tests, preserve previews | nginx/ingress, Django views, models/tests, URLs | G21/G16 | tenant/branch/outsider/direct-media tests | Host nginx/ingress verification |
| G37 | P1 | Docker and 2-replica deployment skeleton | 99.9% options and evidence: managed DB, warm standby/multi-location, monitor target | infra docs/Terraform/K8s | G05/G08/G09 | SLO, failover and monitoring tests | Funding/provider/management approval |
| G38 | P1 | nginx ingress in K8s | Prepare Traefik/Gateway API replacement, preserve routing/TLS/headers/rate/health, dual-run/rollback | ingress manifests and overlays/docs/tests | Controller installed in test cluster | deployment, TLS, route, rollback tests | Cluster replacement approval |
| G39 | P1 | CI Django/FHIR/tests | Add coverage 80% gate, OWASP ZAP, Playwright, k6, external-Pentest scope | CI, frontend, scripts, test assets/docs | G20/G36 | actual suite results | ZAP target; staging access; pen-test vendor |
| G40 | P1 | Trivy and SHA tags | Same deployed digest as scanned; provenance/SLSA/signature policy; scan gate | build/deploy workflows | G41 | digest verification and scan exception tests | Registry signing/key/infrastructure |
| G41 | P1 | Staging and manual production workflows | Demo smoke/integration, observation window/manual approval, exact SHA/digest, rollback, prevent unapproved parallel | workflows, staging/production docs/tests | G39/G40 | promotion gate and rollback tests | GitHub environments/reviewer settings and staging evidence |
| G42 | P1 | AI settings and `psy_ai.py` | Provider inventory/data map/minimization/access, legal/DPA/cross-border review, default-off/approval gate | AI module/settings/views/docs/tests | Management/legal | disabled-default, authorization, provider-payload tests | DPA, privacy/legal approval and provider inventory |
| G43 | P1 | Redis 7 references | Pin supported Redis/Valkey immutable digest across Compose/K8s/CI; auth/TLS later | Compose/K8s/workflows | G11/G08 | image/policy/startup tests | Registry availability and upgrade test |
| G44 | P1 | Seven DHA docs removed; no placeholders found | Complete Audit Trail, Technical Specs, Encryption, Architecture, DR Plan, DR Test, Backup/Recovery; mark unresolved decisions explicitly | `docs/security/*` and seven DHA docs | All gaps and management decisions | document completeness/link evidence check | Management/legal/provider/technical approvals |

## Implementation sequence

### Stage 3 — Phase 0

Implement G01/G02/G03/G08/G09/G21/G24/G25/G26/G36 in that order. G36 and G21 should precede field-level PII migration. G01-G03 require external provider decisions but code-side scripts and runbooks can proceed.

### Stage 4 — Phase 1

Implement G04/G06/G07/G10/G11/G12/G15/G17/G18/G19/G22/G23/G27/G28/G35/G39 (CI portion). Clinical identifier migration waits for owner confirmation. ES256/TOTP/session changes require backward-compatibility tests.

### Stage 5 — Phase 2

Implement G05/G13/G14/G16/G20/G29/G30/G31/G32/G33/G34/G37/G38/G40/G41/G42/G43. G44 proceeds throughout and closes only as evidence/decisions are accepted.

## Testing baseline

Before changes:

- `pytest --ds=config.settings.test` for relevant Django suites
- tenant-isolation and FHIR gates
- frontend `npm run build`, `npm run lint`, `npm test`
- CI formatting/secrets/dependency gates

After each logical task:

- relevant Django unit/API/tenant/audit/migration suite
- configuration/Kustomize/Terraform validation as applicable
- no claim of external deployment or penetration-test completion

## Status handling

Only `TESTED` may follow actual passing relevant automated/documented tests. `DEPLOYED` and `VERIFIED_EXTERNALLY` require evidence outside this repository. Management decisions remain `MANAGEMENT_APPROVAL_REQUIRED` until signed.
