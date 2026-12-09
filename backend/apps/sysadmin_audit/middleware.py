import hashlib
import uuid

from .context import clear_audit_context, set_audit_actor, set_audit_request_meta


class AuditMiddleware:
    """
    Stashes request-scoped metadata (source IP, a per-request correlation
    id, and — for session-authenticated requests like Django Admin — the
    actor) into thread-local context that the audit signal handlers
    (signals.py) read when writing AuditLogEntry rows. For JWT/API requests,
    the actor is set later by
    apps.accounts.authentication.TenantAwareJWTAuthentication, for the same
    reason TenantMiddleware can't see the JWT user itself (see its
    docstring) — but this middleware still owns clearing the context once
    the whole request, including the nested view call, has finished.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = str(uuid.uuid4())
        request.request_id = request_id

        from django.conf import settings

        raw_session = (
            request.COOKIES.get(getattr(settings, "SESSION_COOKIE_NAME", "sessionid"))
            or request.COOKIES.get(getattr(settings, "REFRESH_COOKIE_NAME", "refresh_token"))
            or request.COOKIES.get("refresh_token")
            or ""
        )
        session_id = (
            hashlib.sha256(raw_session.encode("utf-8")).hexdigest()[:32] if raw_session else ""
        )
        set_audit_request_meta(
            source_ip=get_client_ip(request),
            request_id=request_id,
            session_id=session_id,
            outcome="PENDING",
        )

        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            set_audit_actor(user)

        response = None
        try:
            response = self.get_response(request)
            log_client_record_read(request, response)
        finally:
            set_audit_request_meta(
                source_ip=get_client_ip(request),
                request_id=request_id,
                session_id=session_id,
                outcome=(
                    "SUCCESS"
                    if response is not None and 200 <= response.status_code < 400
                    else "FAILURE"
                ),
            )
            clear_audit_context()
        response["X-Request-ID"] = request_id
        return response


# Routes that name a client but return none of their record. The banner version
# is an opaque fingerprint an open page polls to learn that the banner changed;
# reading the banner itself (care-client-banner) is audited as usual. Logging
# each poll would add one entry a minute per open page and bury real reads.
NOT_RECORD_READS = frozenset({"care-client-banner-version"})


def log_client_record_read(request, response):
    """guide.md §4: an AuditEvent on every access to a psychiatric record. Every
    successful read of a URL that names a client (`<patient_id>` — the whole
    client record, care/clients/<id>/…) writes one VIEW entry on that client,
    naming the route. Runs while the request's tenant context is still bound
    (TenantMiddleware wraps this one), so the entry lands in the client's own
    organisation. Never the response content."""
    if request.method != "GET" or not 200 <= response.status_code < 300:
        return
    match = getattr(request, "resolver_match", None)
    patient_id = (match.kwargs or {}).get("patient_id") if match else None
    user = getattr(request, "user", None)
    if not patient_id or user is None or not user.is_authenticated:
        return
    if match.view_name in NOT_RECORD_READS:
        return
    from apps.tenancy.context import get_current_organization_id

    from .audit import write_event
    from .models import AuditLogEntry

    # The organisation the request is working in (a support session's client
    # organisation), not necessarily the user's own.
    organization_id = get_current_organization_id() or user.organization_id
    if not organization_id:
        return
    write_event(
        organization_id,
        AuditLogEntry.ACTION_VIEW,
        "client_registry.patient",
        patient_id,
        {"route": match.view_name or match.route},
    )


def get_client_ip(request):
    """
    The real client IP behind the k8s ingress/reverse proxy — plain
    `REMOTE_ADDR` is the ingress's own address for every request once
    deployed, which makes any per-IP rate limit keyed on it a single
    shared (and trivially exhausted) global budget instead of a per-client
    one. Used by this middleware's own audit `source_ip`, and imported
    directly by apps.accounts.auth_views/throttling for the same reason.

    Only the entries our own proxies appended are trusted. Each proxy appends
    the address it received the request from, so with TRUSTED_PROXY_COUNT
    proxies the client is the Nth entry from the right; anything to its left
    was sent by the client and can say anything. (The leftmost entry used to
    be taken, which let any client choose its own IP for rate limits,
    lockouts and the audit trail.)
    """
    from django.conf import settings

    forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded_for:
        entries = [e.strip() for e in forwarded_for.split(",") if e.strip()]
        count = max(int(getattr(settings, "TRUSTED_PROXY_COUNT", 1)), 1)
        if entries:
            # Fewer entries than proxies means every entry was appended by a
            # proxy, so the leftmost is the nearest thing to the client.
            return entries[-count] if len(entries) >= count else entries[0]
    return request.META.get("REMOTE_ADDR")
