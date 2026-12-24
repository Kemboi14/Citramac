"""Record one run of the server's backup job or restore drill as a BackupRun.

Called by infra/vps/backup/citramac-backup after every run, success or not:

    python manage.py record_backup_run --kind BACKUP --outcome SUCCESS \\
        --started 2026-12-24T01:30:00Z --finished 2026-12-24T01:34:10Z \\
        --name citramac-20261224T013000Z --sha256 <hex> --size 123456 --offsite COPIED

With --check it also prints the heartbeat result (apps.sysadmin_audit.backups),
for `citramac-backup status`.
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from ... import backups
from ...models import BackupRun


def _when(value, flag):
    parsed = parse_datetime(value)
    if parsed is None or parsed.tzinfo is None:
        raise CommandError(
            f"{flag} must be an ISO-8601 time with a zone, e.g. 2026-12-24T01:30:00Z"
        )
    return parsed


class Command(BaseCommand):
    help = "Record a backup or restore-drill run reported by the server's backup job."

    def add_arguments(self, parser):
        parser.add_argument("--kind", choices=[k for k, _ in BackupRun.KIND_CHOICES])
        parser.add_argument("--outcome", choices=[o for o, _ in BackupRun.OUTCOME_CHOICES])
        parser.add_argument("--started")
        parser.add_argument("--finished")
        parser.add_argument("--host", default="")
        parser.add_argument("--environment", default="")
        parser.add_argument("--name", default="")
        parser.add_argument("--sha256", default="")
        parser.add_argument("--size", type=int)
        parser.add_argument(
            "--offsite",
            choices=[o for o, _ in BackupRun.OFFSITE_CHOICES],
            default=BackupRun.OFFSITE_NOT_APPLICABLE,
        )
        parser.add_argument("--tables", type=int)
        parser.add_argument("--detail", default="")
        parser.add_argument(
            "--check", action="store_true", help="Print the heartbeat check (JSON)."
        )

    def handle(self, *args, **opts):
        if opts["kind"]:
            for flag in ("outcome", "started", "finished"):
                if not opts[flag]:
                    raise CommandError(f"--{flag} is required with --kind")
            sha = opts["sha256"].lower()
            if sha and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
                raise CommandError("--sha256 must be 64 hex characters")
            started = _when(opts["started"], "--started")
            finished = _when(opts["finished"], "--finished")
            if finished < started:
                raise CommandError("--finished is before --started")
            run = BackupRun.objects.create(
                kind=opts["kind"],
                outcome=opts["outcome"],
                started_at=started,
                finished_at=finished,
                host=opts["host"][:100],
                environment=opts["environment"][:30],
                backup_name=opts["name"][:200],
                dump_sha256=sha,
                size_bytes=opts["size"],
                offsite=opts["offsite"],
                tables_restored=opts["tables"],
                detail=opts["detail"][:500],
            )
            self.stdout.write(f"recorded {run.kind} {run.outcome} ({run.duration_seconds}s)")
        elif not opts["check"]:
            raise CommandError("give --kind (record a run) and/or --check")

        if opts["check"]:
            result = backups.check()
            self.stdout.write(
                json.dumps(
                    {
                        "ok": result["ok"],
                        "problems": result["problems"],
                        "last_backup": result["last_backup"]
                        and result["last_backup"].finished_at.isoformat(),
                        "last_drill": result["last_drill"]
                        and result["last_drill"].finished_at.isoformat(),
                    }
                )
            )
