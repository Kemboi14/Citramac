"""
Project-wide DRF EXCEPTION_HANDLER (config/settings/base.py REST_FRAMEWORK).

Without this, DRF's stock handler produces `{"detail": "..."}` for anything
raised (AuthenticationFailed, PermissionDenied, a bare
`serializer.is_valid(raise_exception=True)`, Http404, Throttled), a
different shape from the app's own `{"error": {code, message}}` convention
(apps.accounts.auth_views._error / config.errors.error_response). The
frontend's ApiError parser (frontend/src/lib/apiClient.ts) only recognizes
the latter — a `{"detail": ...}` response has its real message silently
discarded and replaced with a generic "Request failed".

This wraps DRF's own handler and reshapes whatever it produces into the one
shape, so every raised exception across every app gets a real, displayable
message — not just the views that happen to call `_error()`/`error_response()`
by hand. A `code` kwarg on the raised exception (e.g.
`AuthenticationFailed("...", code="organization_suspended")`) is honored and
upper-cased; otherwise a generic code is derived from the HTTP status.

Deliberately scoped to exceptions whose `.detail` contains a "detail" key
at all — either a plain string (AuthenticationFailed, PermissionDenied,
NotAuthenticated, Http404, Throttled, a bare `raise ValidationError("msg")`,
DRF wraps those as `{"detail": "..."}`), or `rest_framework_simplejwt`'s own
exceptions, which use their own `DetailDictMixin` producing
`{"detail": "...", "code": "...", ...}` — a *dict* even for a single error,
critically different from plain DRF (this bit us for real: an inactive
user's already-issued token hit this path and got simplejwt's un-reshaped
dict instead of the app's error shape, since the original version of this
handler only matched a dict whose *only* key was "detail"). Both shapes are
"this project never intended to ship" in the same way.

A `serializer.is_valid(raise_exception=True)` failure is untouched: DRF
represents that as a raw per-field `{"field": ["msg"]}` dict with no
"detail" key at all, which a substantial number of existing tests and, in
principle, frontend forms already assert on directly. Reshaping that too is
a legitimate follow-up but a separate, much larger-blast-radius change
(every `raise_exception=True` call site in every app) than what today's
login/deactivation error-handling work calls for.
"""

from django.db.models import ProtectedError, RestrictedError
from django.http import Http404
from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.views import exception_handler as drf_exception_handler

from config.errors import error_response

_STATUS_FALLBACK_CODES = {
    400: "BAD_REQUEST",
    401: "AUTHENTICATION_FAILED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    406: "NOT_ACCEPTABLE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    429: "RATE_LIMITED",
    500: "SERVER_ERROR",
}


SESSION_ENDED_MESSAGE = "Your session has ended. Please sign in again to carry on."

# Library default wording, replaced with something staff can act on. Only
# the *default* text is replaced: a view that raises e.g.
# PermissionDenied("Only this client's care team ...") keeps its own message.
_FRIENDLY_DEFAULTS = {
    drf_exceptions.NotAuthenticated: SESSION_ENDED_MESSAGE,
    drf_exceptions.AuthenticationFailed: SESSION_ENDED_MESSAGE,
    drf_exceptions.PermissionDenied: (
        "You don't have permission to do this. If you need it for your work, "
        "ask your organisation's administrator."
    ),
    drf_exceptions.NotFound: (
        "We couldn't find that record. It may have been removed, or you may not have access to it."
    ),
    drf_exceptions.MethodNotAllowed: "That action isn't available here.",
    drf_exceptions.UnsupportedMediaType: "That file or data format isn't supported here.",
}


def _friendly_message(exc, detail, code):
    """Plain-language replacement for a library's default message, else None."""
    # simplejwt: an expired/invalid access token ("Given token not valid for
    # any token type", "Token is invalid or expired", ...). Always a session
    # timeout from the user's point of view.
    if str(code).lower() in ("token_not_valid", "user_not_found", "user_inactive_token"):
        return SESSION_ENDED_MESSAGE
    if isinstance(exc, Http404):
        # get_object_or_404's "No Patient matches the given query." names
        # the model, not the thing the user was looking at.
        return _FRIENDLY_DEFAULTS[drf_exceptions.NotFound]
    if isinstance(exc, drf_exceptions.Throttled):
        wait = getattr(exc, "wait", None)
        if wait:
            seconds = max(1, int(round(wait)))
            unit = "second" if seconds == 1 else "seconds"
            return f"Too many requests in a short time. Please wait {seconds} {unit} and try again."
        return "Too many requests in a short time. Please wait a moment and try again."
    for exc_class, friendly in _FRIENDLY_DEFAULTS.items():
        if type(exc) is exc_class and str(detail) == str(exc_class.default_detail):
            return friendly
    if isinstance(exc, drf_exceptions.MethodNotAllowed):
        return _FRIENDLY_DEFAULTS[drf_exceptions.MethodNotAllowed]
    if isinstance(exc, drf_exceptions.UnsupportedMediaType):
        return _FRIENDLY_DEFAULTS[drf_exceptions.UnsupportedMediaType]
    return None


def custom_exception_handler(exc, context):
    if isinstance(exc, (ProtectedError, RestrictedError)):
        # Clinical/financial foreign keys are PROTECT (never cascade-delete
        # a chart), so deleting e.g. a ward that still has beds, or a stock
        # item that has movements, lands here rather than as a raw 500.
        return error_response(
            "IN_USE",
            "This can't be deleted because other records depend on it. Deactivate it instead.",
            status.HTTP_409_CONFLICT,
        )
    response = drf_exception_handler(exc, context)
    if response is None:
        # Not a DRF-recognized exception (e.g. an unhandled bug) — let
        # Django's own 500 handling deal with it, unchanged.
        return None

    data = response.data
    if not (isinstance(data, dict) and "detail" in data):
        # Either already app-shaped ({"error": ...}, not actually reachable
        # via the handler but defensive) or a per-field validation dict/list
        # — left alone, see module docstring.
        return response

    detail = data["detail"]
    # simplejwt's DetailDictMixin puts the real code at the top level
    # (alongside "detail", sometimes "messages" too) rather than on the
    # detail string itself — check there first.
    code = (
        data.get("code")
        or getattr(detail, "code", None)
        or _STATUS_FALLBACK_CODES.get(response.status_code, "ERROR")
    )
    message = _friendly_message(exc, detail, code) or str(detail)
    response.data = {"error": {"code": str(code).upper(), "message": message}}

    if response.status_code in (401, 403, 423, 429):
        try:
            from apps.sysadmin_audit.audit import write_event
            from apps.sysadmin_audit.models import AuditLogEntry

            request = context.get("request")
            user = getattr(request, "user", None)
            organization_id = getattr(user, "organization_id", None)
            if organization_id is None:
                from apps.tenancy.context import get_current_organization_id

                organization_id = get_current_organization_id()
            write_event(
                organization_id,
                AuditLogEntry.ACTION_ACCESS_DENIED,
                "api.request",
                getattr(request, "path", ""),
                {
                    "outcome": {"old": None, "new": str(response.status_code)},
                    "method": {"old": None, "new": getattr(request, "method", "")},
                    "code": {"old": None, "new": str(code).upper()},
                },
            )
        except Exception:
            # Audit failure must never change the security decision or expose data.
            pass  # nosec B110

    return response
