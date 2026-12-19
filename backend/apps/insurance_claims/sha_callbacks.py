"""
HIE status callbacks (hie_spec/guides/claims__guides__status-callbacks.md and
consent__process__authorizationStatusCallbacks.md).

Receiving: the HIE POSTs {subject_guid, from_state, to_state, entity_type,
timestamp, facility_fr_code, …} to <public API>/integrations/dha/callbacks/
<token>/<entity>/. The view stores the event durably and acknowledges with a
2xx straight away; `apply_event` does the work afterwards. Rules from the guide:
- switch on entity_type before to_state (the three vocabularies collide);
- de-duplicate on subject_guid + to_state (unique constraint on the event);
- ordering is not guaranteed: when from_state does not match what we hold,
  re-read the entity from the HIE instead of applying the change blindly;
- every conditional field is optional.

Registering: one endpoint per entity type per facility, each with exactly one
`status_changed` operation; auth_type "none" behind an unguessable path
(no API route stores a credential).
"""

import hmac
import logging
import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.dha_interop import hie_api
from apps.dha_interop.models import ShaCallbackEvent
from apps.tenancy.context import platform_admin_context
from apps.tenancy.crypto import decrypt_value, encrypt_value

from .models import InsuranceClaim, PreAuthorization, ShaVisit
from .sha_eligibility import ShaError, raise_from

logger = logging.getLogger(__name__)

ENTITY_TYPES = ("claim", "preauth", "authorization")
# "A publisher that spells the type out as preauthorization is mapped to
# preauth … An empty entity type falls back to claim."
ENTITY_ALIASES = {"preauthorization": "preauth", "": "claim"}
CALLBACK_PATHS = {
    "claim": "/callbacks/claim-status/",
    "preauth": "/callbacks/preauth-status/",
    "authorization": "/callbacks/authorization-status/",
}


# ── The callback secret ──


def callback_token(create=False):
    saved = hie_api.platform_settings()
    token = decrypt_value(saved.callback_token_encrypted)
    if not token and create:
        token = secrets.token_urlsafe(32)
        saved.callback_token_encrypted = encrypt_value(token)
        saved.save(update_fields=["callback_token_encrypted", "updated_at"])
    return token


def token_matches(candidate):
    expected = callback_token()
    return bool(expected) and hmac.compare_digest(str(candidate), expected)


def callback_base_url():
    saved = hie_api.platform_settings()
    base = (saved.public_api_base_url or "").rstrip("/")
    if not base:
        raise ShaError(
            "Enter this deployment's public API address (e.g. https://demo.citramac.com/api/v1) "
            "in DHA / SHA Integration first — the HIE needs somewhere to post callbacks.",
            field="public_api_base_url",
        )
    return f"{base}/integrations/dha/{callback_token(create=True)}"


# ── Receiving ──


def normalise_entity(value):
    value = str(value or "").strip().lower()
    return ENTITY_ALIASES.get(value, value)


def record_event(payload, path_entity):
    """Durably store one delivery. Returns (event, created). A redelivery of the
    same transition returns the stored event."""
    if not isinstance(payload, dict):
        raise ValueError("Callback body is not a JSON object")
    entity = normalise_entity(payload.get("entity_type") or path_entity)
    subject = str(payload.get("subject_guid") or "").strip()
    to_state = str(payload.get("to_state") or "").strip()
    if entity not in ENTITY_TYPES or not subject or not to_state:
        raise ValueError("Callback is missing entity_type, subject_guid or to_state")
    try:
        with transaction.atomic():
            event = ShaCallbackEvent.objects.create(
                entity_type=entity,
                subject_guid=subject[:64],
                from_state=str(payload.get("from_state") or "")[:64],
                to_state=to_state[:64],
                facility_fr_code=str(payload.get("facility_fr_code") or "")[:64],
                consent_token=str(payload.get("consent_token") or "")[:64],
                provider_claim_no=str(payload.get("provider_claim_no") or "")[:64],
                payload=payload,
                occurred_at=parse_datetime(str(payload.get("timestamp") or "")),
            )
        return event, True
    except IntegrityError:
        return (
            ShaCallbackEvent.objects.get(
                entity_type=entity, subject_guid=subject, to_state=to_state
            ),
            False,
        )


# About two hours of 10-minute sweeps, then the notice is recorded as given up
# (staff can still press Refresh on the claim).
MAX_ATTEMPTS = 12


class _Retry(Exception):
    """The HIE re-read failed: leave the notice unprocessed for the next sweep."""


def _failed_attempt(event, outcome):
    event.attempts += 1
    event.save(update_fields=["attempts"])
    if event.attempts >= MAX_ATTEMPTS:
        return _finish(
            event, event.organization_id, f"{outcome} Gave up after {event.attempts} tries."
        )
    event.outcome = outcome[:2000]
    event.save(update_fields=["outcome"])
    return event


def _finish(event, organization_id, outcome):
    event.organization_id = organization_id
    event.processed_at = timezone.now()
    event.outcome = outcome[:2000]
    event.save(update_fields=["organization_id", "processed_at", "outcome"])
    return event


def apply_event(event):
    """Apply a stored event to the claim / preauth / visit it concerns."""
    from apps.tenancy.context import set_tenant_context

    if event.processed_at:
        return event
    with platform_admin_context():
        if event.entity_type == "claim":
            claim = (
                InsuranceClaim.objects.unscoped()
                .filter(claim_number=event.provider_claim_no)
                .exclude(claim_number="")
                .select_related("sha_visit")
                .first()
                if event.provider_claim_no
                else None
            )
            if claim is None and event.consent_token:
                claim = (
                    InsuranceClaim.objects.unscoped()
                    .filter(sha_visit__consent_token=event.consent_token)
                    .select_related("sha_visit")
                    .first()
                )
            if claim is None:
                return _finish(event, None, "No claim matches this callback.")
            org = claim.organization_id
        elif event.entity_type == "preauth":
            visit = (
                ShaVisit.objects.unscoped().filter(consent_token=event.consent_token).first()
                if event.consent_token
                else None
            )
            pre_auth = (
                PreAuthorization.objects.unscoped().filter(sha_guid=event.subject_guid).first()
            )
            if pre_auth is None and visit is not None:
                pre_auth = (
                    PreAuthorization.objects.unscoped()
                    .filter(claim_lines__claim__sha_visit=visit)
                    .exclude(intervention_code="")
                    .order_by("-created_at")
                    .first()
                )
            if pre_auth is None:
                return _finish(event, None, "No pre-authorisation matches this callback.")
            org = pre_auth.organization_id
        else:
            visit = (
                ShaVisit.objects.unscoped().filter(authorization_guid=event.subject_guid).first()
            )
            if visit is None and event.consent_token:
                visit = (
                    ShaVisit.objects.unscoped().filter(consent_token=event.consent_token).first()
                )
            if visit is None:
                return _finish(event, None, "No SHA visit matches this callback.")
            org = visit.organization_id

    set_tenant_context(organization_id=org)
    try:
        if event.entity_type == "claim":
            outcome = _apply_claim(event, claim)
        elif event.entity_type == "preauth":
            outcome = _apply_preauth(event, pre_auth, visit)
        else:
            outcome = _apply_authorization(event, visit)
    except _Retry as retry:
        event.organization_id = org
        return _failed_attempt(event, str(retry))
    finally:
        set_tenant_context(organization_id=None)
    return _finish(event, org, outcome)


def _facility_mismatch(event, visit):
    """A callback naming a facility other than the record's branch is not acted
    on: a callback is matched by claim number or consent token alone, and must
    not be able to touch another facility's records (review 2026-12-03)."""
    branch = getattr(visit, "branch", None) if visit is not None else None
    held = getattr(branch, "sha_fr_code", "") or ""
    if event.facility_fr_code and held and event.facility_fr_code != held:
        return (
            f"Facility {event.facility_fr_code} does not match this record's facility; not applied."
        )
    return ""


# A callback is a notice that something changed, never the change itself: its
# to_state is not written. The entity is read back from the HIE, the source of
# truth, so a forged or replayed callback can at most cause a re-read
# (security review 2026-12-03; the guide's own rule for out-of-order events,
# applied to every event).


def _apply_claim(event, claim):
    from . import sha_claims

    mismatch = _facility_mismatch(event, claim.sha_visit)
    if mismatch:
        return mismatch
    try:
        sha_claims.refresh_payer_status(claim)
    except ShaError as exc:
        raise _Retry(f"Callback said {event.to_state}; re-read failed: {exc.message}") from exc
    claim.refresh_from_db()
    return f"Claim {claim.claim_number}: callback said {event.to_state}; HIE now {claim.status}."


def _apply_preauth(event, pre_auth, visit):
    from . import sha_claims

    if visit is None:
        line = (
            pre_auth.claim_lines.select_related("claim__sha_visit")
            .exclude(claim__sha_visit=None)
            .first()
        )
        visit = line.claim.sha_visit if line else None
    if visit is None:
        return "No SHA visit to re-read this pre-authorisation from; not applied."
    mismatch = _facility_mismatch(event, visit)
    if mismatch:
        return mismatch
    try:
        sha_claims.refresh_preauth(pre_auth, visit)
    except ShaError as exc:
        raise _Retry(f"Callback said {event.to_state}; re-read failed: {exc.message}") from exc
    pre_auth.refresh_from_db()
    return f"Pre-authorisation {pre_auth.id}: callback said {event.to_state}; HIE now {pre_auth.sha_state}."


def _apply_authorization(event, visit):
    from . import sha_claims

    mismatch = _facility_mismatch(event, visit)
    if mismatch:
        return mismatch
    if visit.status != ShaVisit.STATUS_AWAITING_CONSENT:
        return f"Authorisation {visit.authorization_guid}: callback said {event.to_state}; visit not awaiting consent."
    try:
        sha_claims.refresh_biometric_consent(visit, visit.opened_by)
    except ShaError as exc:
        raise _Retry(
            f"Authorisation {event.to_state}; re-reading it failed: {exc.message}"
        ) from exc
    return f"Authorisation {visit.authorization_guid}: callback said {event.to_state}; re-read."


def apply_pending(limit=200):
    applied = 0
    for event in ShaCallbackEvent.objects.filter(processed_at__isnull=True).order_by("received_at")[
        :limit
    ]:
        try:
            apply_event(event)
            applied += 1
        except Exception as exc:  # noqa: BLE001 — one bad event must not stop the sweep
            logger.exception("Applying SHA callback %s failed", event.id)
            # Counted, so a notice that always fails is set aside instead of
            # filling the sweep and starving newer ones.
            _failed_attempt(event, f"Could not be applied: {type(exc).__name__}.")
    return applied


# ── Registering ──
#
# claims__guides__status-callbacks.md and
# claims__process__callbacks__manageCallbackEndpoints.md: a facility holds at
# most one endpoint per entity type and each endpoint at most one operation per
# action, so a second POST for an entity type that already has an endpoint is
# not a fix. Registering again therefore repairs what is there: a paused record
# is resumed (PATCH is_active), a new address is a base_url PATCH ("Rotating a
# destination is a partial update"), a missing operation is added to the
# existing endpoint, and the endpoint_id / operation_id are kept, because the
# list route hides paused records and only those ids reach them.


def _url_digest(url):
    import hashlib

    return hashlib.sha256((url or "").encode()).hexdigest()


def _hie(method, path, branch, **kwargs):
    return hie_api.call(
        method,
        path,
        transaction_type="CALLBACK_REGISTRATION",
        organization_id=branch.organization_id,
        branch=branch,  # logged under the facility; sent as the service account
        platform=True,
        **kwargs,
    )


def _not_found(exc):
    return isinstance(exc, hie_api.HieError) and exc.http_status == 404


def _listed_endpoints(branch):
    """{entity_type: endpoint} of the facility's *active* endpoints. Listed by FR
    code, which this route resolves (a tenant_code here returns [] from a healthy
    configuration)."""
    try:
        existing = _hie("GET", f"/tenants/{branch.sha_fr_code}/endpoints", branch)
    except hie_api.HieError as exc:
        if not _not_found(exc):
            raise
        existing = []
    if isinstance(existing, dict):
        existing = existing.get("results") or existing.get("data") or []
    listed = {}
    for endpoint in existing or []:
        if isinstance(endpoint, dict) and endpoint.get("entity_type") in ENTITY_TYPES:
            listed.setdefault(endpoint["entity_type"], endpoint)
    return listed


def _status_operation(endpoint):
    for operation in (endpoint or {}).get("operations") or []:
        if isinstance(operation, dict) and operation.get("action") == "status_changed":
            return operation
    return None


def _read_operation(branch, operation_id):
    """One operation by id, paused or not; None when it no longer exists."""
    try:
        body = _hie("GET", f"/tenants/endpoints/operations/{operation_id}", branch)
    except hie_api.HieError as exc:
        if _not_found(exc):
            return None
        raise
    return body if isinstance(body, dict) and body else None


def _registration(branch, entity):
    from apps.dha_interop.models import ShaCallbackRegistration

    record, _ = ShaCallbackRegistration.objects.get_or_create(
        branch=branch,
        entity_type=entity,
        defaults={"organization_id": branch.organization_id},
    )
    return record


def _endpoint_body(entity, branch, base_url, saved):
    body = {
        "name": f"CITRAMAC {entity} status",
        "entity_type": entity,
        "base_url": base_url,
        "auth_type": "none",
        "environment": saved.environment,
        "facility_fr_code": branch.sha_fr_code,
    }
    if saved.tenant_code:
        body["tenant_code"] = saved.tenant_code
    return body


def _ensure_endpoint(entity, branch, base_url, saved, listed, record, actions):
    tenant = saved.tenant_id or saved.tenant_code
    endpoint = listed.get(entity)
    if endpoint is None and record.endpoint_id:
        # Not listed: paused, or deleted upstream. Resuming keeps its id.
        try:
            endpoint = _hie(
                "PATCH",
                f"/tenants/endpoints/{record.endpoint_id}",
                branch,
                json_body={"is_active": True},
            )
            actions.append("resumed the paused endpoint")
        except hie_api.HieError as exc:
            if not _not_found(exc):
                raise
            endpoint = None
            record.endpoint_id = record.operation_id = ""
    if endpoint is None:
        endpoint = _hie(
            "POST",
            f"/tenants/{tenant}/endpoints",
            branch,
            json_body=_endpoint_body(entity, branch, base_url, saved),
        )
        if not (endpoint or {}).get("endpoint_id"):
            raise ShaError("The HIE returned no endpoint_id for the callback endpoint.")
        actions.append("registered the endpoint")
        return endpoint
    changes = {}
    if endpoint.get("base_url") and endpoint.get("base_url") != base_url:
        changes["base_url"] = base_url
    if endpoint.get("facility_fr_code") != branch.sha_fr_code:
        # Includes "_" or another value written in by an operation registered
        # before the endpoint had a facility code — the broken fallback selector.
        changes["facility_fr_code"] = branch.sha_fr_code
    if endpoint.get("environment") and endpoint.get("environment") != saved.environment:
        changes["environment"] = saved.environment
    if endpoint.get("is_active") is False:
        changes["is_active"] = True
    if changes:
        endpoint_id = endpoint.get("endpoint_id") or record.endpoint_id
        patched = _hie("PATCH", f"/tenants/endpoints/{endpoint_id}", branch, json_body=changes)
        # The PATCH answers with the complete record; keep the listed operations
        # if it does not repeat them.
        if isinstance(patched, dict) and patched:
            patched.setdefault("operations", endpoint.get("operations") or [])
            endpoint = patched
        actions.append("updated " + ", ".join(sorted(k.replace("_", " ") for k in changes)))
    return endpoint


def _ensure_operation(entity, branch, endpoint, record, actions):
    endpoint_id = endpoint.get("endpoint_id") or record.endpoint_id
    operation = _status_operation(endpoint)
    if operation is None and record.operation_id and record.endpoint_id == endpoint_id:
        # The list hides a paused operation; read it by id to tell paused from deleted.
        operation = _read_operation(branch, record.operation_id)
        if operation is not None and operation.get("is_active") is False:
            operation = _hie(
                "PATCH",
                f"/tenants/endpoints/operations/{record.operation_id}",
                branch,
                json_body={"is_active": True},
            ) or {**operation, "is_active": True}
            actions.append("resumed the paused operation")
    if operation is None:
        # First path segment is the facility FR code, never a placeholder.
        operation = _hie(
            "POST",
            f"/tenants/{branch.sha_fr_code}/endpoints/{endpoint_id}/operations",
            branch,
            json_body={
                "name": f"CITRAMAC {entity} status changed",
                "action": "status_changed",
                "method": "POST",
                "path": CALLBACK_PATHS[entity],
            },
        )
        actions.append("registered the status_changed operation")
        return operation or {}
    changes = {}
    if str(operation.get("method") or "POST").upper() != "POST":
        changes["method"] = "POST"
    if operation.get("path") and operation.get("path") != CALLBACK_PATHS[entity]:
        changes["path"] = CALLBACK_PATHS[entity]
    if changes:
        operation_id = operation.get("operation_id") or record.operation_id
        operation = (
            _hie(
                "PATCH",
                f"/tenants/endpoints/operations/{operation_id}",
                branch,
                json_body=changes,
            )
            or operation
        )
        actions.append("updated the operation's " + ", ".join(sorted(changes)))
    return operation


def register_callbacks(branch):
    """Register — or repair — the three status_changed callbacks for one facility.
    Idempotent: a healthy registration is left alone. Each entity type is done
    on its own, so one refusal does not stop the others; its error is reported."""
    saved = hie_api.platform_settings()
    if not (saved.tenant_id or saved.tenant_code):
        raise ShaError(
            "Enter the HIE tenant ID or tenant code issued by DHA under DHA / SHA Integration.",
            field="tenant_id",
        )
    if not branch.sha_fr_code:
        raise ShaError(f"{branch.name} has no SHA FR code.", field="sha_fr_code")
    base_url = callback_base_url()
    try:
        listed = _listed_endpoints(branch)
    except (hie_api.HieError, hie_api.HieNotConfigured) as exc:
        raise_from(exc)
    results = []
    for entity in ENTITY_TYPES:
        record = _registration(branch, entity)
        actions = []
        try:
            endpoint = _ensure_endpoint(entity, branch, base_url, saved, listed, record, actions)
            operation = _ensure_operation(entity, branch, endpoint, record, actions)
        except (hie_api.HieError, hie_api.HieNotConfigured) as exc:
            message = exc.describe() if isinstance(exc, hie_api.HieError) else str(exc)
            record.healthy = False
            record.problems = [message]
            record.checked_at = timezone.now()
            record.save(update_fields=["healthy", "problems", "checked_at"])
            results.append({"entity_type": entity, "status": "failed", "error": message})
            continue
        except ShaError as exc:
            results.append({"entity_type": entity, "status": "failed", "error": exc.message})
            continue
        record.endpoint_id = str(endpoint.get("endpoint_id") or record.endpoint_id)[:64]
        record.operation_id = str((operation or {}).get("operation_id") or record.operation_id)[:64]
        record.base_url_sha256 = _url_digest(base_url)
        record.environment = saved.environment
        record.healthy = True
        record.problems = []
        record.checked_at = timezone.now()
        if actions:
            record.registered_at = record.checked_at
        record.save()
        if not actions:
            status = "already registered"
        elif actions == ["registered the endpoint", "registered the status_changed operation"]:
            status = "registered"
        else:
            status = "repaired"
        results.append(
            {
                "entity_type": entity,
                "status": status,
                "actions": actions,
                "endpoint_id": record.endpoint_id,
                "operation_id": record.operation_id,
            }
        )
    return results


def check_callbacks(branch):
    """Read-only health check of one facility's callbacks, following the
    guide's "nothing is arriving" list in order: is there an operation, are both
    records active, entity_type and action exact, the delivery selectors
    (tenant_code, facility_fr_code), the composed URL, and the environment.
    Records what it found on ShaCallbackRegistration and returns it."""
    saved = hie_api.platform_settings()
    try:
        expected_url = callback_base_url()
    except ShaError as exc:
        return [
            {"entity_type": e, "healthy": False, "problems": [exc.message]} for e in ENTITY_TYPES
        ]
    try:
        listed = _listed_endpoints(branch)
    except (hie_api.HieError, hie_api.HieNotConfigured) as exc:
        raise_from(exc)
    report = []
    for entity in ENTITY_TYPES:
        record = _registration(branch, entity)
        problems = []
        endpoint = listed.get(entity)
        if endpoint is None:
            if record.endpoint_id:
                problems.append(
                    "The endpoint is not listed: it is paused or was deleted at the HIE. "
                    "Register callbacks again to resume or replace it."
                )
            else:
                problems.append("No endpoint is registered for this entity type.")
        else:
            operation = _status_operation(endpoint)
            if operation is None:
                problems.append(
                    "The endpoint has no active status_changed operation (the most common "
                    "cause of missing callbacks) — register callbacks again to add it."
                )
            else:
                if operation.get("path_url_override"):
                    problems.append(
                        "The operation has a path_url_override, so the HIE posts somewhere other "
                        "than this deployment's callback address."
                    )
                elif operation.get("path") != CALLBACK_PATHS[entity]:
                    problems.append(
                        f"The operation posts to {operation.get('path')!r}, not "
                        f"{CALLBACK_PATHS[entity]!r}."
                    )
                if str(operation.get("method") or "POST").upper() != "POST":
                    problems.append("The operation's method is not POST.")
            base = str(endpoint.get("base_url") or "")
            if base != expected_url:
                problems.append(
                    "The endpoint posts to a different address than this deployment's current "
                    "callback URL (the public address or the secret path changed)."
                )
            if base.endswith("/"):
                problems.append("The endpoint's base_url ends in '/', so the URL has a '//'.")
            if endpoint.get("facility_fr_code") != branch.sha_fr_code:
                problems.append(
                    f"The endpoint's facility_fr_code is {endpoint.get('facility_fr_code')!r}, "
                    f"not {branch.sha_fr_code!r}: delivery's fallback selector is broken."
                )
            if saved.tenant_code and endpoint.get("tenant_code") not in (
                None,
                "",
                saved.tenant_code,
            ):
                problems.append(
                    "The endpoint's tenant_code differs from the one saved under DHA / SHA "
                    "Integration."
                )
            if endpoint.get("environment") and endpoint.get("environment") != saved.environment:
                problems.append(
                    f"The endpoint is registered for {endpoint.get('environment')}, but this "
                    f"deployment is set to {saved.environment}."
                )
            if endpoint.get("auth_type") not in (None, "", "none"):
                problems.append(
                    f"The endpoint expects auth_type {endpoint.get('auth_type')!r}; CITRAMAC "
                    "receives callbacks behind an unguessable path with auth_type none."
                )
            if endpoint.get("endpoint_id"):
                record.endpoint_id = str(endpoint["endpoint_id"])[:64]
            if operation is not None and operation.get("operation_id"):
                record.operation_id = str(operation["operation_id"])[:64]
        record.healthy = not problems
        record.problems = problems
        record.checked_at = timezone.now()
        record.save()
        report.append(
            {
                "entity_type": entity,
                "healthy": record.healthy,
                "problems": problems,
                "endpoint_id": record.endpoint_id,
                "operation_id": record.operation_id,
                "checked_at": record.checked_at.isoformat(),
            }
        )
    return report
