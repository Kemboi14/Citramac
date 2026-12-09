# DR-01 — Production Server Rebuild and Restoration

## Roles
- Incident commander: PENDING MANAGEMENT ASSIGNMENT
- Database recovery lead: PENDING MANAGEMENT ASSIGNMENT
- Application recovery lead: PENDING MANAGEMENT ASSIGNMENT
- Media recovery lead: PENDING MANAGEMENT ASSIGNMENT
- Communications lead: PENDING MANAGEMENT ASSIGNMENT

## Objectives
- RTO: 24 hours — management approval pending
- RPO: 24 hours — management approval pending

## Escalation
Escalate to the incident commander immediately after data-integrity or ransomware risk is identified. Use approved out-of-band communication; never send secrets or PHI in chat/email.

## Recovery steps
1. Provision a clean server and approved network controls.
2. Restore encryption, database, application and backup credentials through the approved secrets manager; never copy secrets into ordinary backups.
3. Provision PostgreSQL and Redis on isolated networks.
4. Restore the latest verified custom-format PostgreSQL dump using `backend/scripts/restore_db.sh` into an isolated scratch database.
5. Restore `/opt/citramac/mediafiles` to the same directory structure and permissions using `backend/scripts/verify_restore.py` and restic restore.
6. Deploy the exact scanned image digest approved for restoration.
7. Run migrations only through the isolated migration credential.
8. Run application, database, Redis, attachment and tenant-isolation smoke tests.
9. Update DNS only after application verification.

## Verification
- PostgreSQL row counts and sample de-identified integrity checks.
- Media inventory SHA-256 comparison.
- `/healthz` and authenticated attachment preview/download tests.
- Tenant cross-organization denial tests.

## Rollback
Stop traffic, retain the rebuilt environment as evidence, restore DNS to the prior environment, and escalate provider/database corruption rather than deleting restored data.
