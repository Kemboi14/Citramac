# CITRAMAC — DHA gap register tracker

Source: *CITRAMAC — DHA Gap Register & Remediation Plan*, v1.1, 8 December 2026.
Updated 2026-12-24. Statuses: NOT_STARTED, IN_PROGRESS, IMPLEMENTED, TESTED,
DEPLOYED, VERIFIED_EXTERNALLY, BLOCKED, MANAGEMENT_APPROVAL_REQUIRED.

A status says only what has been shown. **TESTED** means automated tests ran and
passed against PostgreSQL 18 as the non-superuser `citramac_app` role (row-level
security active), on 2026-12-09. Nothing here is **DEPLOYED** yet: deploy, then
update.

The first attempt at this programme (commits `ad637f2`, `95fd421`, `0c259be`) was
reverted in `2e5c204` before any deploy. It stopped sign-in issuing tokens,
blanked national IDs that statutory forms still read, and recorded every audit
outcome as PENDING. Nothing from it is counted below.

## Done in this pass

| Gap | Status | What | Evidence |
|---|---|---|---|
| G21 | TESTED | Client and emergency-contact ID numbers, passport, phone, email and address, and `PatientIdentifier.value`, reach the audit trail only as a keyed HMAC-SHA256 fingerprint (`signals.MODEL_PII_FIELDS`). All existing fingerprints (secrets, clinical content) are now keyed too: an unkeyed hash of an 8-digit ID is reversed by trying every value. | `sysadmin_audit/test_dha_controls.py::PersonalDataFingerprintTests` |
| G22 | TESTED | `AuditSeal`: every 15 min the rows of the last sealed period are hashed in order and sealed with HMAC-SHA256 over the previous seal. A daily check recomputes every seal and alerts platform admins in-app, by email and SMS. Seals are append-only (ORM + trigger). The key is outside the database (`AUDIT_SEAL_KEY`, else derived from `SECRET_KEY`), and rotation is supported (`AUDIT_SEAL_PREVIOUS_KEYS`). No lock on the write path. | `AuditSealTests`: seal/verify, back-dated row, edited row, key rotation, append-only, alert |
| G24 | TESTED | `ACCOUNT_LOCKED` when an email first exceeds the password limit, then once per refusal while locked. Also when an account reaches the daily wrong-code cap. | `SignInEventTests` |
| G25 | TESTED | `MFA_FAILED` for wrong and expired codes, at sign-in and for activation / reset. Never the code. | `SignInEventTests` |
| G26 | TESTED | `ACCESS_DENIED` for every 403: route and method, never the payload. A 401 is not logged here: an expired access token is refused every 15 minutes in normal use. | `AccessDeniedAndSessionTests` |
| G27 | TESTED | Every auto-created many-to-many in our apps (user roles, user branches, role permissions, care-plan goals and participants, discharge diagnoses, programme eligibility) logs ADD / REMOVE / CLEAR with the ids. | `ManyToManyAuditTests` |
| G28 | TESTED | `session_id` (a `sid` claim minted at sign-in, kept across rotation, never a token), `outcome` (SUCCESS / FAILURE / DENIED; rows from before this change stay blank), `environment` (`ENVIRONMENT_NAME`, set per overlay: demo, live, staging, production), `service` (api / background). `request_id` now reaches sign-in events (it was always empty). | `RuntimeFieldTests`, `SignInEventTests`, `AccessDeniedAndSessionTests` |
| G09 | IN_PROGRESS | Demo: k3s state (Postgres, Redis, Secrets, images), pod volumes and logs, uploaded files and every database dump moved into a LUKS2 container (AES-256-XTS, Argon2id), unlocked by a passphrase held off the server (`infra/vps/vault/`). k3s and auto-deploy can't start while it is locked. Live: not started. Plain copies on demo not yet purged. | On demo, 2026-12-09: record counts and `/healthz` matched before and after; a lock / unlock cycle with the passphrase; k3s refused to start while locked. |
| G43 | IMPLEMENTED | Redis pinned to `7.4.12@sha256:6b645a37…b738` (digest read from the Docker registry) in CI, Compose and the VPS manifest. | `kustomize build` of every overlay. Proven when deployed. |

## Done 2026-12-14

IMPLEMENTED, not yet TESTED as defined above: the database tests were not run
against PostgreSQL in this pass (DB-free tests, lint, bandit and
`makemigrations --check` were).

| Gap | Status | What | Evidence |
|---|---|---|---|
| G19 | IMPLEMENTED | Every API view is throttled by default: 600/min per signed-in user, 120/min per address before sign-in (`THROTTLE_USER`, `THROTTLE_ANON`). Views with their own throttle keep it. Throttles now key on the address our proxies saw (`NUM_PROXIES` = `TRUSTED_PROXY_COUNT`); before, DRF keyed on the whole client-supplied `X-Forwarded-For`, so the HIE callback limit could be dodged by changing the header. | `test_client_ip.py::ApiThrottleTests` (passed, no DB needed) |
| G20 | IMPLEMENTED | `script-src 'self'` on every response except the Django Admin and `/api/v1/docs/` (Swagger UI), which keep `'unsafe-inline'`. Inline styles stay: the document previews carry a `<style>` block. | `SecurityHeadersExtraTests`; checked per path with the middleware directly |
| G31 | IMPLEMENTED | `backend/gunicorn.conf.py`: the master writes `SYSTEM_START` when ready and `SYSTEM_STOP` on exit (no organisation; host and pid). A failed write is logged and never blocks start or stop. `sysadmin_audit 0015`. Super Admin audit log can filter them. | `SystemEventTests`; hook run with the database down |
| G33 | IMPLEMENTED | Every CSV / Excel download (`documents.tabular.respond`) writes an `EXPORT` row with its format and row count per sheet. The client billing CSV export now records its row count. | `test_tabular.py::RespondTests` |

## Done 2026-12-24: backups (G01–G07, G08 backup heartbeat)

The owner's 2026-12-09 hold on backups was lifted on 2026-12-24. The register's own wording
for G01–G07 was not in the repo when this was done. The work covers scheduled
backups, encryption, off-server copies, retention, restore drills, RTO / RPO
and monitoring. Check each row against the register before treating it as
closed. IMPLEMENTED, not TESTED as defined above: the database tests ran on
PostgreSQL **16** (not 18) as the non-superuser `citramac_app`. Not installed on
either server. Runbook: `infra/vps/backup/README.md`.

| Gap | Status | What | Evidence |
|---|---|---|---|
| G01–G07 | IMPLEMENTED | `infra/vps/backup/citramac-backup` runs from systemd timers (nightly backup 01:30 UTC; Sunday restore drill 03:30 UTC). It does the following: (1) refuses to run unless the vault is mounted, and waits out an auto-deploy; (2) `pg_dump` (custom format, with owners and grants, as the container superuser so RLS hides nothing), roles without passwords, and the uploaded files; (3) `SHA256SUMS` and a manifest; (4) each file encrypted with age to a public key whose private half is held off the server, copied off with rclone, and the copy's sizes checked; (5) the newest 7 sets kept on the server, longer retention on the store (write-only credential / object lock advised). The drill restores the newest set into a scratch database with owners and grants. It checks the checksums, the table count, the core tables, the uploads archive and the off-server copy, records the restore time (the RTO), then drops the scratch database. A quarterly manual drill from the off-server copy, and a full server recovery procedure, are in the runbook. RPO: 24 hours. | End-to-end, 2026-12-24, on a local PostgreSQL 16 with kubectl stood in: backup (227 tables), off-server copy, drill passed (97 s), decrypting the off-server copy with the private key and checking its checksums. Failure paths each recorded as FAILURE: no vault, a tampered dump, a missing off-server copy, no age key. |
| G08 (backups) | IMPLEMENTED | Every run is recorded as an append-only `BackupRun` (`manage.py record_backup_run`; ORM + trigger, `sysadmin_audit 0016`). The hourly `check_backup_heartbeat` alerts platform admins in-app, by email and SMS when: there has been no successful backup for 26 h; the newest backup failed or has no off-server copy; there has been no successful drill for 8 days; or the newest drill failed. It alerts once a day per problem. It stays quiet until a server first reports, unless `BACKUP_HEARTBEAT_REQUIRED` is set. | `sysadmin_audit/test_backups.py` (14 tests, PostgreSQL 16 as `citramac_app`); the full `sysadmin_audit` suite passed (78) |

To finish: install on demo, then live (`infra/vps/backup/install.sh`). Choose
the off-server store and give it a write-only credential. Keep the age private
key off the servers, in two places. Set `BACKUP_HEARTBEAT_REQUIRED=true` in each
overlay. Run the first drill, then update these rows to DEPLOYED.

## Not started: needs a decision before code

| Gap | Decision needed |
|---|---|
| G10 | Encrypting national / passport numbers must also cover `PatientIdentifier.value`, the HIE lookup, duplicate search, MHA forms and the subject-access export, or the plaintext stays where FHIR reads it. A wrong migration loses identity data from signed records (§3 item 7). Needs a design confirmed first. |
| G12 | ES256 (ECDSA) is not post-quantum: Shor's algorithm breaks it. Today's HS256 with a 256-bit secret keeps 128-bit strength against a quantum adversary. ES256 only helps if a service other than the API must verify tokens without being able to mint them, and no such service exists. Recommendation: keep HS256 with a dedicated ≥256-bit `JWT_SIGNING_KEY`. Ask DHA to accept that, or to name a PQ signature (ML-DSA, once JOSE support exists). |
| G15 | TLS 1.3 with hybrid post-quantum key exchange (X25519MLKEM768) on the host nginx protects patient data in transit against "record now, decrypt later". Needs OpenSSL ≥ 3.5 on both servers. Server change, needs access. |
| G17 | TOTP must be checked at sign-in, with re-authentication to re-enrol and a recovery-code flow. Decide the policy: optional, or required per role. |
| G18 | An idle timeout that the app's own background refresh can't extend needs the frontend to refresh only on user activity. Decide the timeouts; per-organisation `SecurityPolicy` values exist today. |
| G23 | Migrations already run under a separate role (`MIGRATION_DATABASE_URL`), but that URL is in the Secret every backend pod loads. Move it to a Secret only the migrate pod reads. Server change. |

## Not started

G08 (other than backups), G11, G13, G14, G16, G29, G30, G32, G34–G42, G44.
