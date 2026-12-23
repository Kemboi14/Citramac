"""
Transport for the DHA Health Information Exchange middleware — the one API
that serves the registries, SHA eligibility and benefits, e-claims and
preauthorisation, claim consent, status callbacks and the Shared Health
Record. Every path, parameter and field used here and in the services built
on it comes from the vendored specifications (apps/dha_interop/hie_spec/,
hie_spec/SOURCE.md), never from memory.

Authentication (hie_spec/openapi/auth.openapi.json, POST /tenants/token): a
form-encoded client_id + client_secret returns {access_token, expires_in,
token_type}; the token is sent as a Bearer token and cached until shortly
before it expires. A 401 refreshes it once.

Facility context (guides/authentication__process__facility-identification.md):
CITRAMAC holds one multitenant service account, so every facility-scoped call
carries X-Facility-Id = the branch's SHA FR code and X-Facility-Id-Type =
fr-code (the only supported type). A branch holding its own facility-scoped
credentials (Branch.sha_api_credentials_encrypted, JSON {client_id,
client_secret}) uses those instead and sends no headers — the documentation
discourages sending both.

Errors (every spec's ErrorResponse): {error, message} everywhere, plus
{code, details[], source} on the registries, e-claims, consent and terminology
services and {trace_id} on the Shared Health Record. The message, every
detail and the trace id reach whoever can act on them; a hint names who that
is for a 401, 403, 429 or 5xx.

Connectivity (guide.md §4 "Fail safely"):
- one pooled HTTPS session per process and thread (keep-alive), with a short
  connect timeout and a longer read timeout;
- not configured → HieNotConfigured, logged, never a silent success;
- every call is written to ShaTransactionLog with OTPs, secrets, biometric
  data and file contents redacted;
- a request is repeated only when a repeat cannot do anything twice: a read,
  a write the caller marks `retry_safe` (a stable business identifier makes a
  repeat harmless), or any request that provably never reached the HIE (the
  connection was never made). A write that may have reached the HIE is never
  repeated blind: HieError.sent says whether it may have;
- retries back off (or wait DHA's Retry-After, within a cap) and stop at a
  deadline, so a person is not kept waiting;
- after repeated failures to reach the HIE the circuit opens: calls are
  refused at once, logged as not sent, until a cooldown passes — explicit,
  logged degradation instead of every screen hanging on a dead connection;
- a 2xx that is not JSON (a wrong base URL answering with a web page) is an
  error, never a success.
"""

import hashlib
import json
import logging
import os
import random
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

import requests
from django.conf import settings
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ConnectTimeoutError

from apps.tenancy.crypto import decrypt_value

from .models import ShaTransactionLog

logger = logging.getLogger(__name__)

# bandit B105 false positive: URL path, not a credential.
TOKEN_PATH = "/tenants/token"  # nosec B105
# Refresh this long before the token's stated expiry.
TOKEN_EARLY_REFRESH_SECONDS = 60
# A token response without expires_in is cached this long; a 401 refreshes it
# sooner if the HIE disagrees.
TOKEN_DEFAULT_TTL_SECONDS = 300
# Fields never written to the transaction log, in a request or a response.
# Identifier numbers are logged by type only (guide.md 2026-11-06 item 7:
# "identifier type, never the number"); the callback base_url carries its
# secret path token; a consent token authorises a claim (review 2026-12-03).
REDACTED_FIELDS = frozenset(
    {
        "otp",
        "client_secret",
        "file_blob",
        "agent_id",
        "work_station_id",
        "match_id",
        "identification_number",
        "practitioner_identification_number",
        "base_url",
        "consent_token",
        "authorization_token",
    }
)
# Transactions whose bodies identify a client or carry their clinical record:
# the log keeps only a fingerprint (SHA-256, size and top-level keys), enough to
# match a support query with DHA without holding the content.
FINGERPRINT_ONLY = frozenset(
    {"SHR_BUNDLE", "CLIENT_LOOKUP", "MEMBER_VERIFICATION", "BENEFITS_LOOKUP"}
)
# Paths with the same rule whatever their transaction type (contact numbers).
FINGERPRINT_PATHS = frozenset({"/patients/contacts"})

READ_METHODS = ("GET",)
# Answers worth asking again for a read or a retry_safe write. 501 (Not
# Implemented, documented on POST /benefits/pmf-tariffs/resolve) is final.
RETRYABLE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
# Answers that say the HIE itself (or its gateway) is not answering. A 503 is
# left out: the biometrics routes use it for one workstation not being live
# (consent.openapi.json), which says nothing about the HIE as a whole.
UNREACHABLE_STATUSES = frozenset({502, 504})
# A repeat of a write is sent only with at least this long left to read its
# answer (after the connect timeout); with less, it fails as never sent rather
# than going out with a read timeout too short for the HIE to answer.
MIN_WRITE_READ_SECONDS = 5.0
# Backoff before the 2nd, 3rd, … attempt (seconds), plus up to 0.25 s jitter.
BACKOFF_SECONDS = (0.5, 1.5, 3.0)

STATUS_HINTS = {
    401: (
        "The HIE did not accept CITRAMAC's service account — a Super Admin checks the client ID "
        "and secret under DHA / SHA Integration."
    ),
    403: (
        "The HIE refused this request for the facility — check that the branch's SHA FR code is "
        "enabled for CITRAMAC's service account (DHA: 'tenant context required')."
    ),
    429: "The HIE is limiting how fast requests are sent — try again in a moment.",
    500: "The HIE failed while handling the request — try again; if it keeps failing, give DHA "
    "support the trace id.",
    502: "The HIE's gateway is not answering — try again shortly.",
    503: "The HIE service is unavailable — try again shortly.",
    504: "The HIE's gateway timed out — try again shortly.",
}


def fingerprinted(transaction_type, path):
    return transaction_type in FINGERPRINT_ONLY or path.split("?")[0] in FINGERPRINT_PATHS


class HieNotConfigured(Exception):
    """No base URL / credentials, or the branch lacks the facility identity a call needs."""


class HieError(Exception):
    """A refused or failed call. `message` is the middleware's own explanation.

    `sent` is False only when the request certainly never reached the HIE (the
    connection was never made, the sign-in failed first, or the circuit was
    open): repeating it cannot do anything twice. When True, a write may have
    been carried out even though no answer arrived."""

    def __init__(
        self,
        message,
        *,
        http_status=None,
        trace_id="",
        body=None,
        log=None,
        details=(),
        error="",
        hint="",
        sent=True,
    ):
        self.message = message
        self.http_status = http_status
        self.trace_id = trace_id
        self.body = body
        self.log = log
        self.details = list(details or ())
        self.error = error
        self.hint = hint
        self.sent = sent
        super().__init__(message)

    @property
    def transient(self):
        """Worth trying again later: no answer, or the HIE was briefly unable."""
        return self.http_status is None or self.http_status in RETRYABLE_STATUSES

    @property
    def outcome_unknown(self):
        """The request may have reached the HIE and no decision came back."""
        return self.sent and (self.http_status is None or self.http_status in (502, 504))

    @property
    def reference(self):
        """What to quote to DHA support (their trace id) or to a Super Admin (our log)."""
        if self.trace_id:
            return f"trace {self.trace_id}"
        if self.log is not None and getattr(self.log, "pk", None):
            return f"HIE log {str(self.log.pk)[:8]}"
        return ""

    def describe(self):
        text = self.message
        extra = [d for d in self.details if d and d not in text]
        if extra:
            text = f"{text}: {'; '.join(extra)}"
        if self.hint and self.hint not in text:
            text = f"{text}. {self.hint}" if not text.endswith(".") else f"{text} {self.hint}"
        if self.reference:
            text = f"{text} ({self.reference})"
        return text


class HieUnavailable(HieError):
    """Not sent: the circuit is open after repeated failures to reach the HIE."""


@dataclass(frozen=True)
class Credentials:
    base_url: str
    client_id: str
    client_secret: str
    facility_scoped: bool = False

    @property
    def cache_key(self):
        digest = hashlib.sha256(f"{self.base_url}|{self.client_id}".encode()).hexdigest()
        return f"hie-token:{digest}"


def platform_settings():
    from apps.tenancy.models import PlatformHieSettings

    return PlatformHieSettings.get_solo()


def platform_credentials():
    """Super Admin's saved service account, else the HIE_API_* environment values."""
    saved = platform_settings()
    base_url = (saved.base_url or getattr(settings, "HIE_API_BASE_URL", "") or "").rstrip("/")
    client_id = saved.client_id or getattr(settings, "HIE_API_CLIENT_ID", "")
    client_secret = decrypt_value(saved.client_secret_encrypted) or getattr(
        settings, "HIE_API_CLIENT_SECRET", ""
    )
    if not (base_url and client_id and client_secret):
        raise HieNotConfigured(
            "The DHA HIE connection is not configured — a Super Admin enters the base URL, "
            "client ID and client secret under DHA / SHA Integration."
        )
    return Credentials(base_url, client_id, client_secret)


def branch_credentials(branch):
    """(credentials, facility headers) for a call made on behalf of `branch`."""
    own = decrypt_value(branch.sha_api_credentials_encrypted) if branch else ""
    if own:
        try:
            data = json.loads(own)
        except ValueError:
            data = {}
        if data.get("client_id") and data.get("client_secret"):
            base = platform_credentials_base_url()
            return Credentials(base, data["client_id"], data["client_secret"], True), {}
    creds = platform_credentials()
    if branch is None:
        return creds, {}
    if not branch.sha_fr_code:
        raise HieNotConfigured(
            f"{branch.name} has no SHA FR code — an Org Admin adds it in Branch Settings before "
            "the HIE can be called for this facility."
        )
    return creds, {"X-Facility-Id": branch.sha_fr_code, "X-Facility-Id-Type": "fr-code"}


def platform_credentials_base_url():
    saved = platform_settings()
    base_url = (saved.base_url or getattr(settings, "HIE_API_BASE_URL", "") or "").rstrip("/")
    if not base_url:
        raise HieNotConfigured("The DHA HIE base URL is not configured.")
    return base_url


# ── HTTP session, timeouts, pauses ──

_local = threading.local()


def _session():
    """One pooled session per process and thread: connections are kept alive
    between calls. Re-made after a fork (Celery, gunicorn), so no two processes
    share a socket."""
    pid = os.getpid()
    session = getattr(_local, "session", None)
    if session is None or getattr(_local, "pid", None) != pid:
        session = requests.Session()
        # Retries are decided below, per call, never by urllib3 behind our back.
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=0)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _local.session, _local.pid = session, pid
    return session


def _timeout(remaining=None):
    """(connect, read) seconds. A repeat is held to what is left of the call's
    retry deadline, so retries can't outlast the web worker and the proxies in
    front of it (gunicorn.conf.py `timeout`, the ingress proxy timeouts)."""
    read = float(getattr(settings, "HIE_API_TIMEOUT_SECONDS", 30))
    connect = float(getattr(settings, "HIE_API_CONNECT_TIMEOUT_SECONDS", 10))
    if remaining is not None:
        read = max(min(read, remaining), 1.0)
    return (min(connect, read), read)


def _sleep(seconds):
    if seconds > 0:
        time.sleep(seconds)


def _never_sent(exc):
    """True when the request certainly did not reach the HIE: the TCP/TLS
    connection was never made (DNS failure, refused, connect timeout). A read
    timeout or a dropped connection may have been processed upstream."""
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError):
        return False
    if isinstance(exc, requests.exceptions.SSLError):
        return False
    seen, stack = set(), [exc]
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        # NewConnectionError and NameResolutionError are ConnectTimeoutErrors in urllib3 2.
        if isinstance(item, ConnectTimeoutError):
            return True
        stack.append(getattr(item, "reason", None))
        stack.append(getattr(item, "__cause__", None))
        stack.append(getattr(item, "__context__", None))
        stack.extend(a for a in getattr(item, "args", ()) if isinstance(a, BaseException))
    return False


def _retry_after(response):
    """Seconds DHA asked us to wait (Retry-After: seconds or an HTTP date), or None."""
    headers = getattr(response, "headers", None) or {}
    value = headers.get("Retry-After") if hasattr(headers, "get") else None
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        return None
    return max(when.timestamp() - time.time(), 0.0)


def _backoff(attempt):
    base = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
    return base + random.uniform(0, 0.25)  # nosec B311 — jitter, not security


# ── Circuit breaker (shared cache, so every worker sees the same state) ──


def _breaker_key(base_url):
    return f"hie-breaker:{hashlib.sha256(base_url.encode()).hexdigest()[:24]}"


def breaker_state(base_url):
    """{"failures", "open_until"} for this HIE (open_until 0 = closed)."""
    state = cache.get(_breaker_key(base_url)) or {}
    return {"failures": int(state.get("failures", 0)), "open_until": state.get("open_until", 0)}


def _breaker_open_for(base_url):
    """Seconds left before calls may be tried again, or 0."""
    remaining = breaker_state(base_url)["open_until"] - time.time()
    return int(remaining) + 1 if remaining > 0 else 0


def _breaker_failure(base_url):
    threshold = int(getattr(settings, "HIE_API_BREAKER_THRESHOLD", 5))
    cooldown = int(getattr(settings, "HIE_API_BREAKER_COOLDOWN_SECONDS", 60))
    state = breaker_state(base_url)
    state["failures"] += 1
    if threshold > 0 and state["failures"] >= threshold:
        if state["open_until"] <= time.time():
            logger.error(
                "DHA HIE unreachable: %s consecutive failures; calls paused for %ss",
                state["failures"],
                cooldown,
            )
        state["open_until"] = time.time() + cooldown
    cache.set(_breaker_key(base_url), state, timeout=max(cooldown * 10, 600))


def _breaker_success(base_url):
    if cache.get(_breaker_key(base_url)):
        cache.delete(_breaker_key(base_url))


def reset_breaker():
    """Close the circuit (a Super Admin's connection test does this)."""
    try:
        cache.delete(_breaker_key(platform_credentials_base_url()))
    except HieNotConfigured:
        pass


# ── Errors ──


def _error_from(response):
    """(body, message, trace_id, details, error) from an error response."""
    try:
        body = response.json()
    except ValueError:
        body = {"text": (response.text or "")[:2000]}
    message, trace_id, details, error = "", "", [], ""
    if isinstance(body, dict):
        message = str(body.get("message") or "")
        error = str(body.get("error") or "")
        trace_id = str(body.get("trace_id") or "")
        raw = body.get("details")
        if isinstance(raw, list):
            details = [str(d) for d in raw if d not in (None, "")]
        elif isinstance(raw, (str, int, float)) and str(raw):
            details = [str(raw)]
        if not message and error:
            message = error
    if not message:
        message = f"The HIE answered HTTP {response.status_code}"
    return body, message, trace_id[:64], details, error


def _hint(status, facility_scoped):
    if status == 403 and not facility_scoped:
        return (
            "The HIE refused this request for CITRAMAC's service account — DHA must enable it "
            "for this operation."
        )
    return STATUS_HINTS.get(status, "")


# ── Tokens ──


def get_token(creds, *, force=False, timeout=None):
    """The service account's bearer token, cached. `timeout` is the (connect,
    read) pair for the sign-in; a repeat inside call() passes what is left of
    its retry deadline."""
    if not force:
        token = cache.get(creds.cache_key)
        if token:
            return token
    try:
        # bandit B113 false positive: timeout below.
        response = _session().post(  # nosec B113
            f"{creds.base_url}{TOKEN_PATH}",
            data={"client_id": creds.client_id, "client_secret": creds.client_secret},
            headers={"Accept": "application/json"},
            timeout=timeout or _timeout(),
        )
    except requests.RequestException as exc:
        raise HieError(
            f"Could not reach the HIE to sign in: {exc}",
            sent=False,
            hint="Check the network and the HIE base URL.",
        ) from exc
    if not response.ok:
        body, message, trace_id, details, error = _error_from(response)
        status = response.status_code
        refused = status in (400, 401, 403)
        raise HieError(
            (
                f"The HIE refused the client credentials: {message}"
                if refused
                else f"The HIE sign-in failed: {message}"
            ),
            http_status=status,
            trace_id=trace_id,
            body=body,
            details=details,
            error=error,
            hint=STATUS_HINTS.get(401) if status in (400, 401) else STATUS_HINTS.get(status, ""),
            sent=False,
        )
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HieError(
            "The HIE sign-in answer was not JSON — check that the base URL is the HIE middleware "
            "API (it ends in /api/v1), not a web page.",
            http_status=response.status_code,
            sent=False,
        )
    token = body.get("access_token")
    if not token:
        raise HieError("The HIE token response carried no access_token.", body=body, sent=False)
    try:
        expires_in = int(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    ttl = (
        max(expires_in - TOKEN_EARLY_REFRESH_SECONDS, 1)
        if expires_in
        else TOKEN_DEFAULT_TTL_SECONDS
    )
    cache.set(creds.cache_key, token, ttl)
    return token


# ── Logging ──


def redact(value):
    if isinstance(value, dict):
        return {
            k: ("[redacted]" if k in REDACTED_FIELDS and v not in (None, "") else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def fingerprint(value):
    """A stand-in for a body the log must not hold."""
    raw = json.dumps(value, sort_keys=True, default=str).encode()
    keys = sorted(value)[:30] if isinstance(value, dict) else []
    return {
        "fingerprint_sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "keys": keys,
        "detail": "Body not logged (identifies a client or holds their record).",
    }


def _log_body(json_body, data, files, params, hide=False):
    if hide:
        return fingerprint(
            {"params": dict(params or {}), "json": json_body, "form": dict(data or {})}
        )
    logged = {}
    if params:
        logged["params"] = redact(dict(params))
    if json_body is not None:
        logged["json"] = redact(json_body)
    if data:
        logged["form"] = redact(dict(data))
    if files:
        logged["files"] = sorted(files)
    return logged


def _log_response(body, hide):
    if hide:
        return fingerprint(body)
    return redact(body)


def _new_log(**fields):
    """An unsaved PENDING log row naming who made the call and in which request
    (apps.sysadmin_audit.context: the signed-in user and the request's
    X-Request-ID); both are empty for scheduled work."""
    from apps.sysadmin_audit.context import get_audit_context

    context = get_audit_context()
    actor = context.get("actor_user_id")
    try:
        actor = uuid.UUID(str(actor)) if actor else None
    except ValueError:
        actor = None
    return ShaTransactionLog(
        status="PENDING",
        actor_user_id=actor,
        request_id=str(context.get("request_id") or "")[:64],
        **fields,
    )


def _fail(log, started, exc, *, http_status=None):
    log.status = "FAILED"
    log.http_status = http_status if http_status is not None else exc.http_status
    log.trace_id = exc.trace_id[:64]
    log.error_detail = exc.describe() if exc.details or exc.hint else exc.message
    if not exc.sent:
        log.error_detail = f"Not sent: {log.error_detail}"
    log.duration_ms = int((time.monotonic() - started) * 1000)
    log.save()
    exc.log = log
    return exc


# ── The call ──


def call(
    method,
    path,
    *,
    transaction_type,
    organization_id=None,
    branch=None,
    platform=False,
    params=None,
    json_body=None,
    data=None,
    files=None,
    headers=None,
    retry_safe=False,
    log_response=True,
):
    """
    One HIE request. `branch` scopes it to a facility; `platform=True` makes it
    as the service account with no facility context (registry searches and the
    connection test). Returns the decoded JSON body (or {} for an empty one).
    Raises HieNotConfigured or HieError — the transaction is logged either way.
    Do not call this inside a database transaction: a rollback would take the
    log of the call with it.
    """
    hide = fingerprinted(transaction_type, path)
    if organization_id is None and branch is not None:
        # A facility's call belongs to the facility's organisation.
        organization_id = getattr(branch, "organization_id", None)
    log = _new_log(
        organization_id=organization_id,
        branch_id=getattr(branch, "id", None),
        transaction_type=transaction_type,
        method=method,
        endpoint=path[:255],
        request_payload=_log_body(json_body, data, files, params, hide),
    )
    started = time.monotonic()
    try:
        if platform or branch is None:
            creds, facility_headers = platform_credentials(), {}
        else:
            creds, facility_headers = branch_credentials(branch)
    except HieNotConfigured as exc:
        log.status = "FAILED"
        log.error_detail = f"Not sent: {exc}"
        log.duration_ms = int((time.monotonic() - started) * 1000)
        log.save()
        raise
    # Written before anything is sent: a call whose process stops before the
    # HIE answers (a worker restart, a timeout upstream) stays in the log as
    # PENDING, and the log view reports it as interrupted, outcome unknown.
    log.save()

    paused = _breaker_open_for(creds.base_url)
    if paused:
        raise _fail(
            log,
            started,
            HieUnavailable(
                "The DHA HIE could not be reached several times in a row, so CITRAMAC has paused "
                f"calls to it for {paused} more seconds",
                sent=False,
                hint="Nothing was sent; try again after the pause. A Super Admin can test the "
                "connection under DHA / SHA Integration.",
            ),
        )

    idempotent = method in READ_METHODS or retry_safe
    max_attempts = max(int(getattr(settings, "HIE_API_MAX_ATTEMPTS", 3)), 1)
    deadline = float(getattr(settings, "HIE_API_RETRY_DEADLINE_SECONDS", 40))
    max_wait = float(getattr(settings, "HIE_API_MAX_RETRY_WAIT_SECONDS", 5))
    attempt = 0
    refreshed = False
    response = None

    connect_timeout = _timeout()[0]

    def may_retry(wait=0.0):
        # A repeat needs at least enough of the deadline left to connect.
        return (
            attempt < max_attempts
            and wait <= max_wait
            and (time.monotonic() - started) + wait + connect_timeout < deadline
        )

    def remaining():
        return deadline - (time.monotonic() - started)

    while True:
        attempt += 1
        try:
            token = get_token(
                creds, force=refreshed, timeout=None if attempt == 1 else _timeout(remaining())
            )
        except HieError as exc:
            status = exc.http_status
            # The sign-in's gateway not answering counts towards the guard as a
            # transport failure does; a 503 does not (see UNREACHABLE_STATUSES).
            if status is None or status in UNREACHABLE_STATUSES:
                _breaker_failure(creds.base_url)
            # Signing in sent nothing of the call itself: safe to try again.
            if (status is None or status in RETRYABLE_STATUSES) and may_retry():
                log.retry_count += 1
                _sleep(_backoff(attempt))
                continue
            _fail(log, started, exc)
            raise
        if (
            attempt > 1
            and not idempotent
            and remaining()
            < connect_timeout
            + float(getattr(settings, "HIE_API_MIN_WRITE_READ_SECONDS", MIN_WRITE_READ_SECONDS))
        ):
            # Too little of the deadline is left to hear the HIE's answer: a write
            # sent now would likely end "no answer, outcome unknown". Not sent.
            raise _fail(
                log,
                started,
                HieError(
                    "The HIE could not be reached in the time allowed for this request",
                    sent=False,
                    hint="Nothing was sent; try again shortly.",
                ),
            )
        request_headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        request_headers.update(facility_headers)
        request_headers.update(headers or {})
        try:
            response = _session().request(
                method,
                f"{creds.base_url}{path}",
                params=params,
                json=json_body,
                data=data,
                files=files,
                headers=request_headers,
                timeout=_timeout() if attempt == 1 else _timeout(remaining()),
            )
        except requests.RequestException as exc:
            never_sent = _never_sent(exc)
            _breaker_failure(creds.base_url)
            if (idempotent or never_sent) and may_retry():
                log.retry_count += 1
                _sleep(_backoff(attempt))
                continue
            if never_sent:
                detail = f"Could not connect to the HIE: {exc}"
                hint = "Nothing was sent; check the network and the HIE base URL."
            else:
                detail = f"No answer from the HIE: {exc}"
                hint = (
                    ""
                    if idempotent
                    else "The HIE may have carried this out — check its current state before "
                    "doing it again."
                )
            raise _fail(log, started, HieError(detail, hint=hint, sent=not never_sent)) from exc
        if response.status_code == 401 and not refreshed:
            refreshed = True
            cache.delete(creds.cache_key)
            attempt -= 1
            continue
        if response.status_code in UNREACHABLE_STATUSES:
            _breaker_failure(creds.base_url)
        if idempotent and response.status_code in RETRYABLE_STATUSES:
            wait = _retry_after(response)
            wait = _backoff(attempt) if wait is None else wait
            if may_retry(wait):
                log.retry_count += 1
                _sleep(wait)
                continue
        break

    log.http_status = response.status_code
    log.duration_ms = int((time.monotonic() - started) * 1000)
    if not response.ok:
        body, message, trace_id, details, error = _error_from(response)
        if response.status_code not in UNREACHABLE_STATUSES:
            # The HIE answered: it is reachable, whatever it thought of the request.
            _breaker_success(creds.base_url)
        log.response_payload = _log_response(
            body if isinstance(body, dict) else {"body": body}, hide
        )
        logger.warning(
            "HIE %s %s → %s %s (trace %s)", method, path, response.status_code, message, trace_id
        )
        raise _fail(
            log,
            started,
            HieError(
                message,
                http_status=response.status_code,
                trace_id=trace_id,
                body=body,
                details=details,
                error=error,
                hint=_hint(response.status_code, bool(facility_headers) or creds.facility_scoped),
            ),
        )
    _breaker_success(creds.base_url)
    if response.content:
        try:
            body = response.json()
        except ValueError:
            content_type = ""
            if hasattr(getattr(response, "headers", None), "get"):
                content_type = response.headers.get("Content-Type", "")
            log.response_payload = {"text": (response.text or "")[:500]}
            raise _fail(
                log,
                started,
                HieError(
                    f"The HIE answered HTTP {response.status_code} with something that is not "
                    f"JSON{f' ({content_type})' if content_type else ''}",
                    http_status=response.status_code,
                    hint="Check that the base URL is the HIE middleware API (it ends in /api/v1). "
                    "The request may have been carried out.",
                ),
                http_status=response.status_code,
            ) from None
    else:
        body = {}
    log.status = "SUCCESS"
    if isinstance(body, dict):
        log.trace_id = str(body.get("trace_id") or "")[:64]
    if log_response:
        log.response_payload = _log_response(
            body if isinstance(body, dict) else {"items": body}, hide
        )
    else:
        log.response_payload = {"detail": "Response not logged (contains clinical records)."}
    log.save()
    return body


# ── One send at a time ──


@contextmanager
def exclusive(key, refusal, seconds=600):
    """Hold a shared (cache) lock while talking to the HIE, instead of a
    database row lock: the HIE call stays outside any transaction, so its log
    survives a failure, and a double click or a second clerk is refused instead
    of sending the same thing twice. The lock lapses on its own if a worker dies."""
    import secrets

    token = secrets.token_hex(8)
    if not cache.add(key, token, timeout=seconds):
        raise refusal
    try:
        yield
    finally:
        # Only our own lock: one that lapsed may already be another sender's.
        # shortcut: get-then-delete is not atomic; a Redis compare-and-delete closes the gap.
        if cache.get(key) == token:
            cache.delete(key)


# ── Connection test ──


def test_connection():
    """Sign in with the service account. Returns {success, message, …}. A
    Super Admin's test also closes an open circuit: it is the deliberate retry."""
    try:
        creds = platform_credentials()
    except HieNotConfigured as exc:
        return {"success": False, "message": str(exc)}
    problems = []
    if not creds.base_url.startswith("https://"):
        problems.append("The base URL is not HTTPS — the HIE is only reached over TLS.")
    if not creds.base_url.endswith("/api/v1"):
        problems.append(
            "The base URL does not end in /api/v1, as every DHA HIE specification's server URL "
            "does."
        )
    log = _new_log(transaction_type="CONNECTION_TEST", method="POST", endpoint=TOKEN_PATH)
    # Saved before signing in, as call() does: a test whose process stops
    # before the HIE answers stays in the log as interrupted.
    log.save()
    started = time.monotonic()
    try:
        get_token(creds, force=True)
    except HieError as exc:
        log.status = "FAILED"
        log.http_status = exc.http_status
        log.trace_id = exc.trace_id
        log.error_detail = exc.describe()
        log.duration_ms = int((time.monotonic() - started) * 1000)
        log.save()
        return {
            "success": False,
            "message": exc.describe(),
            "warnings": problems,
            "duration_ms": log.duration_ms,
        }
    reset_breaker()
    log.status = "SUCCESS"
    log.duration_ms = int((time.monotonic() - started) * 1000)
    log.save()
    return {
        "success": True,
        "message": f"Signed in to {creds.base_url} in {log.duration_ms} ms.",
        "warnings": problems,
        "duration_ms": log.duration_ms,
    }
