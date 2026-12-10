"""
Tamper evidence for the audit trail (DHA gap register G22).

The trail is already append-only (ORM guards plus a database trigger), but a
database owner can still disable a trigger. Sealing makes such a change
detectable after the fact:

- `seal()` (every 15 minutes) hashes, in order, every row written in the period
  since the last seal, and stores HMAC-SHA256(key, previous seal, period, count,
  row hashes) as a new AuditSeal.
- `verify()` (daily) checks each seal links to the one before, and recomputes
  seals from their rows: the last week's, and every older seal once in 28 days. A row edited, deleted or back-dated into a sealed period,
  or a seal altered or removed, fails, and platform admins are told.

The key comes from AUDIT_SEAL_KEY (else is derived from SECRET_KEY), never the
database, so whoever changed rows cannot re-seal them. Each seal hash is also
written to the application log, a copy outside the database. HMAC-SHA256 with
a 256-bit key keeps 128-bit strength against a quantum adversary (Grover), so
the scheme needs no change for post-quantum safety.

Threat model limit: someone holding both the database and the key (a full
application-server compromise) can rewrite history and re-seal it. The log
copies of seal hashes are what catch that, once logs are shipped off the
server (G29).

Rows are sealed only once they are SEAL_LAG old, so a row written by a
transaction that commits late still falls in an unsealed period. A
transaction open longer than SEAL_LAG (Celery's hard limit is 30 minutes)
would surface at verification as a mismatch to investigate.
"""

import hashlib
import hmac
import json
from datetime import timedelta

import structlog
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from .models import AuditLogEntry, AuditSeal

logger = structlog.get_logger(__name__)

SEAL_LAG = timedelta(hours=1)
GENESIS = "0" * 64
# Hash version 1: the row fields covered. Never change in place; add a version.
HASHED_FIELDS = {
    1: (
        "id",
        "timestamp",
        "organization_id",
        "branch_id",
        "actor_user_id",
        "actor_role",
        "action",
        "model",
        "object_id",
        "field_diff",
        "source_ip",
        "request_id",
        "session_id",
        "outcome",
        "environment",
        "service",
    )
}
CURRENT_VERSION = 1


def _key():
    configured = getattr(settings, "AUDIT_SEAL_KEY", "")
    if configured:
        return configured.encode()
    return hmac.new(settings.SECRET_KEY.encode(), b"citramac:audit-seal:v1", "sha256").digest()


def key_id(key=None):
    return hashlib.sha256(key or _key()).hexdigest()[:16]


def _known_keys():
    """The current key plus retired ones (AUDIT_SEAL_PREVIOUS_KEYS, comma
    separated), so seals made before a rotation still verify."""
    keys = [_key()] + [
        k.strip().encode()
        for k in getattr(settings, "AUDIT_SEAL_PREVIOUS_KEYS", "").split(",")
        if k.strip()
    ]
    return {key_id(k): k for k in keys}


def row_hash(values, version=CURRENT_VERSION):
    canonical = json.dumps(
        {name: values[name] for name in HASHED_FIELDS[version]},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode()).digest()


def _rows(period_start, period_end, version):
    rows = AuditLogEntry.objects.filter(timestamp__lte=period_end)
    if period_start is not None:
        rows = rows.filter(timestamp__gt=period_start)
    return (
        rows.order_by("timestamp", "id").values(*HASHED_FIELDS[version]).iterator(chunk_size=2000)
    )


def _compute(key, prev_seal_hash, period_start, period_end, version):
    mac = hmac.new(key, digestmod="sha256")
    header = f"{prev_seal_hash}|{period_start.isoformat() if period_start else ''}|{period_end.isoformat()}"
    mac.update(header.encode())
    count = 0
    for values in _rows(period_start, period_end, version):
        mac.update(row_hash(values, version))
        count += 1
    mac.update(f"|{count}".encode())
    return mac.hexdigest(), count


def seal(now=None):
    """Seal everything written up to SEAL_LAG ago. Returns the new seal, or
    None when nothing has been written since the last one."""
    period_end = (now or timezone.now()) - SEAL_LAG
    with transaction.atomic():
        # One sealer at a time, the first seal included (no row to lock yet).
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('citramac:audit-seal'))")
        last = AuditSeal.objects.order_by("-period_end").first()
        if last is not None and last.period_end >= period_end:
            return None
        period_start = last.period_end if last else None
        prev = last.seal_hash if last else GENESIS
        key = _key()
        digest, count = _compute(key, prev, period_start, period_end, CURRENT_VERSION)
        if count == 0 and last is not None:
            return None
        new = AuditSeal.objects.create(
            period_start=period_start,
            period_end=period_end,
            entry_count=count,
            prev_seal_hash=prev,
            seal_hash=digest,
            key_id=key_id(key),
            hash_version=CURRENT_VERSION,
        )
    # The log copy is the anchor outside the database.
    logger.info(
        "audit_seal",
        seal_hash=new.seal_hash,
        period_end=new.period_end.isoformat(),
        entry_count=count,
    )
    return new


# The nightly check re-reads the rows of the last week, and of one in every
# ROW_CYCLE_DAYS days of older seals, so every seal's rows are re-read within
# that cycle while the nightly work stays a small slice of a growing trail
# (re-reading everything would eventually outrun the task's time limit).
RECENT_DAYS = 7
ROW_CYCLE_DAYS = 28


def verify(full=True, today=None):
    """Check every seal's link to the one before and its key; recompute the seal
    from its rows for all seals (`full`) or, nightly, the slice described above.
    Returns {"ok", "checked", "problems"}; problems name the seal period and
    what failed, never row content."""
    keys = _known_keys()
    problems = []
    prev = GENESIS
    checked = 0
    today = today or timezone.now().date()
    recent_from = today - timedelta(days=RECENT_DAYS)
    for s in AuditSeal.objects.order_by("period_end").iterator():
        checked += 1
        period = s.period_end.isoformat()
        if s.prev_seal_hash != prev:
            problems.append({"period_end": period, "problem": "chain broken"})
        day = s.period_end.date()
        rows_due = (
            full
            or day >= recent_from
            or day.toordinal() % ROW_CYCLE_DAYS == today.toordinal() % ROW_CYCLE_DAYS
        )
        key = keys.get(s.key_id)
        if key is None:
            problems.append({"period_end": period, "problem": "sealed under an unknown key"})
        elif not rows_due:
            pass
        else:
            digest, count = _compute(
                key, s.prev_seal_hash, s.period_start, s.period_end, s.hash_version
            )
            if not hmac.compare_digest(digest, s.seal_hash):
                problems.append(
                    {
                        "period_end": period,
                        "problem": "rows do not match seal",
                        "sealed_count": s.entry_count,
                        "current_count": count,
                    }
                )
        prev = s.seal_hash
    if problems:
        logger.critical(
            "audit_chain_integrity_failure", problems=problems[:50], count=len(problems)
        )
    return {"ok": not problems, "checked": checked, "problems": problems}
