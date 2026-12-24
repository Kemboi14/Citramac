# VPS scheduled backup and restore drill

DHA gap register G01–G07 and the backup-heartbeat part of G08. Status per gap:
`docs/security/DHA_GAP_TRACKER.md`.

Each single-node k3s server (demo, live) backs itself up. Nothing outside can
trigger a backup, and the server cannot read its own off-server copies.

| When | What | Unit |
|---|---|---|
| Nightly 01:30 UTC (04:30 EAT) | Backup, copied off the server | `citramac-backup.timer` |
| Sunday 03:30 UTC (06:30 EAT) | Restore drill of the newest backup | `citramac-backup-drill.timer` |
| Hourly, in the application | Heartbeat: alert if either is overdue or failed | Celery beat `check-backup-heartbeat` |

## Backup (`citramac-backup run`)

1. Refuses to start unless the vault (`infra/vps/vault`) is mounted, so a
   backup never lands on the plain disk. It waits for a running auto-deploy to
   finish, so it never dumps during a migration.
2. Dumps the database with `pg_dump --format=custom`, as the container's
   Postgres superuser. Row-level security hides no tenant's rows from it.
   The dump keeps owners and grants, because the application role
   (`citramac_app`) reaches its tables only through grants. The roles
   themselves are global, so they go in `roles.sql`, without passwords.
   Archives the uploaded files (`/opt/citramac/mediafiles`).
3. Checks that the dump reads back (`pg_restore --list`), then writes
   `SHA256SUMS` and a `manifest` (tables, checksum, size, Postgres version).
4. **Off the server:** encrypts each file with [age](https://age-encryption.org)
   to the public key(s) in `/etc/citramac-backup.recipients`, copies them with
   rclone to `OFFSITE_REMOTE`, and checks that the copy's sizes match.
   Unencrypted data never leaves the server.
5. Keeps the newest `KEEP_LOCAL` (7) sets in `/opt/citramac/backups`. The
   off-server store keeps the long history (see Retention).

## Restore drill (`citramac-backup drill [set]`)

The drill takes the newest set, or the one named, and does the following:

1. Checks its checksums.
2. Restores it into a scratch database (`drill_<time>`) in the Postgres pod,
   with owners and grants, as a real recovery would.
3. Checks that every table came back, and that `tenancy_organization`,
   `accounts_user` and `django_migrations` are not empty.
4. Checks that the uploaded-files archive reads back.
5. Checks that the off-server copy is still there, unchanged.
6. Records the restore time (the RTO), then drops the scratch database.

Before restoring, it makes sure there is free disk for six times the dump's
size, because the scratch copy goes on the same disk as the live database.

The weekly drill restores the copy kept on the server. The server cannot
decrypt the off-server copy, because the private key is not there. Restoring
from the off-server copy is the quarterly manual drill below.

## Heartbeat

Every run, whether it succeeds or fails, is recorded in the application as a
`BackupRun` (`manage.py record_backup_run`, append-only). The hourly check
(`apps/sysadmin_audit/backups.py`) alerts platform admins in-app, by email and
by SMS in any of these cases:

- there has been no successful backup for 26 hours (`BACKUP_MAX_AGE_HOURS`);
- the newest backup failed;
- the newest backup has no off-server copy;
- there has been no successful drill for 8 days (`BACKUP_DRILL_MAX_AGE_DAYS`);
- the newest drill failed.

A problem is raised again each day until it is fixed. Because the check alerts
on absence, it also catches a job that has stopped running altogether, for
example after a reboot with the vault left locked.

Until a server's job has reported once, the check stays quiet. Set
`BACKUP_HEARTBEAT_REQUIRED=true` in that overlay's backend settings once the
job is installed there, so that a server whose job never runs also raises an
alert.

## Setting up a server

```
# 1. Off the server, once: make the key pair. Keep the private key
#    (citramac-backup.key) off every server, in two places, like the vault passphrase.
age-keygen -o citramac-backup.key          # prints the public key: age1...

# 2. On the server, as root:
echo 'age1...' > /etc/citramac-backup.recipients
rclone config                              # add a remote, e.g. "offsite" (S3 / B2 / SFTP)
bash /opt/citramac/app/infra/vps/backup/install.sh
vi /etc/citramac-backup.env                # ENVIRONMENT_NAME, OFFSITE_REMOTE=offsite:citramac-backups/demo
citramac-backup run && citramac-backup drill
citramac-backup status
```

age 1.4 makes post-quantum keys (`age1pq1…`) by default. The server's `age`
must be able to encrypt to the key type you made: Debian / Ubuntu packages
older than 1.3 cannot handle post-quantum keys. Either install a current age
release on the server, or make a classic X25519 key with an older
`age-keygen`.

Give the server a credential for the off-server store that can write but not
delete or overwrite: an S3 / B2 application key without delete rights, or a
bucket with object lock. Then someone who takes over the server cannot also
destroy its backups. Set retention on the store itself (a lifecycle rule).

## Retention

- On the server: the newest 7 sets.
- Off the server: set by the store's lifecycle rule. Suggested: 35 daily sets,
  then the first set of each month for 12 months. Clinical-record retention is
  separate (`apps/retention`). A backup is not an archive.

## Quarterly drill from the off-server copy (manual)

On a machine that holds the private key, not on either server:

```
rclone copy offsite:citramac-backups/demo/citramac-<time>Z ./restore
cd restore && for f in *.age; do age -d -i citramac-backup.key -o "${f%.age}" "$f"; done
sha256sum -c SHA256SUMS
psql -f roles.sql postgres         # errors for roles that already exist are fine
createdb drill && pg_restore -d drill --exit-on-error db.dump
# check, record the time taken, then: dropdb drill; delete ./restore
```

Record the result with `record_backup_run --kind DRILL` on the server it came
from, adding `--detail "from off-server copy"`.

## Recovering a server

1. Bring up k3s and the vault on the replacement (`infra/vps/vault`, then
   `infra/vps/autodeploy/install.sh`), so that the Postgres pod is running and empty.
2. Get the set: from `/opt/citramac/backups` if the disk survived, otherwise
   from the off-server copy (decrypt as above, on a machine with the key, then
   copy it in).
3. Stop the application, then restore:
   ```
   citramac-autodeploy pause
   kubectl -n citramac scale deploy/citramac-backend deploy/citramac-celery-worker deploy/citramac-celery-beat --replicas=0
   # Roles first (an "already exists" error for the bootstrap role is fine),
   # then give citramac_app its password from the Secret's DATABASE_URL.
   kubectl -n citramac exec -i deploy/citramac-postgres -- sh -c 'psql -U "$POSTGRES_USER" -d postgres' < roles.sql
   kubectl -n citramac exec -it deploy/citramac-postgres -- sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "\\password citramac_app"'
   kubectl -n citramac exec -i deploy/citramac-postgres -- sh -c \
     'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --exit-on-error' < db.dump
   tar -C /opt/citramac/mediafiles -xzf media.tar.gz
   kubectl -n citramac scale deploy/citramac-backend deploy/citramac-celery-worker deploy/citramac-celery-beat --replicas=1
   citramac-autodeploy resume
   ```
4. Check `/healthz`, sign in, and compare record counts with the set's
   `manifest`. Data written after the set was taken is lost. With a nightly
   backup that is up to 24 hours (the RPO).

## Commands

```
citramac-backup run              # back up now
citramac-backup drill [set]      # restore drill now
citramac-backup list             # sets on this server
citramac-backup status           # last runs and the application's heartbeat
journalctl -u citramac-backup -u citramac-backup-drill
```
