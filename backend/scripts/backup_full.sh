#!/usr/bin/env bash
set -euo pipefail

: "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY must be set to an S3 restic repository}"
: "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE must point to a protected restic password file}"
: "${DATABASE_URL:?DATABASE_URL must be set}"

WORK_DIR="${BACKUP_WORK_DIR:-/var/backups/citramac}"
MEDIA_DIR="${CITRAMAC_MEDIA_DIR:-/opt/citramac/mediafiles}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$WORK_DIR"
chmod 700 "$WORK_DIR"

DUMP_FILE="$WORK_DIR/citramac-${TIMESTAMP}.dump"
pg_dump --format=custom --no-owner --no-privileges --dbname="$DATABASE_URL" --file="$DUMP_FILE"
sha256sum "$DUMP_FILE" >"$DUMP_FILE.sha256"

if test -d "$MEDIA_DIR"; then
  find "$MEDIA_DIR" -type f -exec sha256sum {} + >"$WORK_DIR/media-${TIMESTAMP}.sha256.txt" 2>/dev/null || true
fi

restic -r "$RESTIC_REPOSITORY" backup "$DUMP_FILE" "$DUMP_FILE.sha256" "$WORK_DIR/media-${TIMESTAMP}.sha256.txt" "$MEDIA_DIR"
restic -r "$RESTIC_REPOSITORY" forget --prune --keep-daily 30 --keep-weekly 12 --keep-monthly 36

if test -n "${BACKUP_HEARTBEAT_URL:-}"; then
  curl --fail --silent --show-error --max-time 10 "$BACKUP_HEARTBEAT_URL"
fi

logger -t citramac-backup "encrypted backup completed; dump_sha256=$(cut -d' ' -f1 "$DUMP_FILE.sha256")"
