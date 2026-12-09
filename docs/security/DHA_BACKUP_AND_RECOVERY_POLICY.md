# DHA — Backup and Recovery Policy

## Database
- Nightly custom-format `pg_dump` via `backend/scripts/backup_full.sh`.
- Restic encrypted repository in independent S3-compatible object storage.
- SHA-256 dump and media inventory verification.
- Object Lock: REQUIRED in the provider bucket; configure and verify externally.
- Retention: 30 daily, 12 weekly, 36 monthly; PENDING MANAGEMENT APPROVAL.

## Media
- `/opt/citramac/mediafiles` and container-mounted media volumes are included.
- Upload structure and permissions are preserved; direct public media URLs are blocked.

## Secrets
- No secret values in source, ordinary backups or logs.
- Secret-manager custodians and key recovery: PENDING MANAGEMENT ASSIGNMENT.

## Heartbeat and alerts
- Optional `BACKUP_HEARTBEAT_URL` is called after successful backup and retention cleanup.
- Failures remain visible in system logs and backup monitoring; provider alert routing PENDING.

## Restore
- All restores must use an isolated scratch database and verify data integrity before production application.
- `RTO=24h/RPO=24h` remain target objectives subject to management approval.
