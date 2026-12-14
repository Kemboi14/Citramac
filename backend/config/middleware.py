"""
Security response headers not covered by Django's SecurityMiddleware
settings — docs/09-SECURITY-COMPLIANCE.md §9.7: "Content Security Policy
headers ... set on all HTTP responses." (X-Frame-Options comes from
Django's own XFrameOptionsMiddleware; HSTS/nosniff come from the SECURE_*
settings below/in config/settings/{staging,production}.py — this version of
Django has no native CSP middleware.)

Scripts run only from our own origin (DHA gap G20). Inline scripts are
allowed only on the Django Admin and drf-spectacular's Swagger UI, which
rely on them with no nonce support wired up. Inline styles stay allowed:
the HTML document previews carry their layout in a <style> block.
"""

import ipaddress

from django.conf import settings
from django.http import HttpResponseNotFound

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "object-src 'none'; "
    "base-uri 'self'"
)

# Admin and Swagger UI only.
INLINE_SCRIPT_CSP = CONTENT_SECURITY_POLICY.replace(
    "script-src 'self'; ", "script-src 'self' 'unsafe-inline'; "
)

# Browser features this app never uses are switched off for every page.
# (The SPA's own copy is in frontend/nginx.conf; keep the two in step.)
PERMISSIONS_POLICY = (
    "accelerometer=(), autoplay=(), camera=(), display-capture=(), "
    "geolocation=(), gyroscope=(), magnetometer=(), microphone=(), "
    "midi=(), payment=(), usb=(), interest-cohort=()"
)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        inline = _is_admin_path(request.path) or request.path.startswith("/api/v1/docs/")
        response.setdefault(
            "Content-Security-Policy", INLINE_SCRIPT_CSP if inline else CONTENT_SECURITY_POLICY
        )
        response.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        response.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.setdefault("Cross-Origin-Resource-Policy", "same-site")
        if request.path.startswith("/api/") or _is_admin_path(request.path):
            # API responses and admin pages carry personal data: never cache
            # them in a shared or browser cache unless a view says otherwise.
            response.setdefault("Cache-Control", "no-store")
        return response


def _is_admin_path(path):
    admin_url = getattr(settings, "ADMIN_URL", "")
    return bool(admin_url) and path.startswith(f"/{admin_url}")


def _admin_networks():
    networks = []
    for entry in getattr(settings, "ADMIN_ALLOWED_IPS", []):
        try:
            networks.append(ipaddress.ip_network(entry.strip(), strict=False))
        except ValueError:
            continue  # a typo must not open the admin to everyone; it matches nothing
    return networks


class AdminAccessMiddleware:
    """
    Answers 404 for the admin path to any client outside
    DJANGO_ADMIN_ALLOWED_IPS (when that is set), so the admin cannot be
    found, let alone guessed at, from elsewhere. The client IP is the one
    our own proxies recorded (TRUSTED_PROXY_COUNT), not a header the
    client chose.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if _is_admin_path(request.path) and getattr(settings, "ADMIN_ALLOWED_IPS", []):
            from apps.sysadmin_audit.middleware import get_client_ip

            try:
                client = ipaddress.ip_address(get_client_ip(request) or "")
            except ValueError:
                client = None
            if client is None or not any(client in net for net in _admin_networks()):
                return HttpResponseNotFound()
        return self.get_response(request)
