# DR-03 — Selective Database and Attachment Restoration

## Roles
- Request owner: PENDING MANAGEMENT ASSIGNMENT
- Database approver: PENDING MANAGEMENT ASSIGNMENT
- Media approver: PENDING MANAGEMENT ASSIGNMENT
- Auditor: PENDING MANAGEMENT ASSIGNMENT

## Scope
This runbook restores a database table, tenant record or attachment set into an isolated scratch environment. It never overwrites production data directly.

## Database restoration
1. Record the organization, branch, object IDs, requested time and approver.
2. Restore a custom-format dump into a scratch database using `backend/scripts/restore_db.sh`.
3. Verify backup SHA-256 against the recorded manifest.
4. Selectively restore only approved objects through `pg_restore` or an audited migration/script.
5. Verify RLS, tenant context and audit metadata after import.
6. Obtain dual approval before applying to production.

## Attachment restoration
1. Identify attachment IDs and original storage paths.
2. Restore a read-only copy from restic into scratch media storage.
3. Verify file count, permissions and SHA-256 inventory.
4. Confirm the attachment belongs to the approved organization/patient/branch.
5. Restore through the application API or controlled storage operation; never expose a direct public URL.

## Rollback
Delete the scratch restored copy after approval and preserve the restoration log. Production changes are rolled back by retaining the original object snapshot and reversing only the approved operation.
