from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403

DEBUG = False

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# TLS terminates at the reverse proxy in front of this app, not here — without
# this, SECURE_SSL_REDIRECT can't tell a proxied HTTPS request from plain HTTP
# and redirect-loops.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# A committed development secret still in use is a CRITICAL platform security
# alert (apps.security.evaluate.default_secret_problems) and a startup error log.
ALERT_ON_DEFAULT_SECRETS = True

# The committed SECRET_KEY would let anyone mint a valid Super Admin token, so
# production refuses to start with it. (The field-encryption key only alerts:
# changing it would make stored secrets unreadable, while a new SECRET_KEY only
# signs everyone out.)
if SECRET_KEY == DEFAULT_SECRET_KEY:  # noqa: F405
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set in production.")

# No EMAIL_HOST env var means no SMTP server is configured for platform mail
# (organisations may still have their own). Nothing is sent, and only the fact
# that a message was withheld is logged: the console backend used here before
# printed sign-in codes and activation links into the container log.
# (base.py defaults EMAIL_HOST to "localhost", so check the raw env var here.)
if not env("EMAIL_HOST", default=""):  # noqa: F405
    EMAIL_BACKEND = "apps.notifications.backends.NoSmtpEmailBackend"

# No admin unless DJANGO_ADMIN_URL names its (unguessable) path; see base.py.
ADMIN_URL = env("DJANGO_ADMIN_URL", default="").strip("/")  # noqa: F405
ADMIN_URL = f"{ADMIN_URL}/" if ADMIN_URL else ""
if ADMIN_URL == "admin/":
    raise ImproperlyConfigured(
        "DJANGO_ADMIN_URL must not be the well-known admin/ in production; "
        "use api/<random string>/ or leave it unset to turn the admin off."
    )

# "__Host-" cookies are refused by browsers unless Secure, path=/ and
# host-only, so they cannot be set or overwritten by a sibling subdomain.
SESSION_COOKIE_NAME = "__Host-sessionid"
CSRF_COOKIE_NAME = "__Host-csrftoken"
REFRESH_COOKIE_NAME = "__Host-refresh_token"

# The API schema and Swagger UI describe every endpoint: staff (Django admin
# users) only in production.
SPECTACULAR_SETTINGS = {  # noqa: F405
    **SPECTACULAR_SETTINGS,  # noqa: F405
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
}

# Secrets (DB creds, SHA API keys, JWT signing keys, SMTP creds) are sourced from
# Kubernetes Secret objects backed by a managed secrets manager, never baked into
# images — per docs/09-SECURITY-COMPLIANCE.md §9.1.

JWT_ALGORITHM = env("JWT_ALGORITHM", default="ES256")  # noqa: F405
JWT_SIGNING_KEY = env("JWT_SIGNING_KEY", default="")  # noqa: F405
JWT_VERIFYING_KEY = env("JWT_VERIFYING_KEY", default="")  # noqa: F405
if JWT_ALGORITHM != "ES256":
    raise ImproperlyConfigured("JWT_ALGORITHM must be ES256 in production.")
if not JWT_SIGNING_KEY or not JWT_VERIFYING_KEY:
    raise ImproperlyConfigured("JWT_SIGNING_KEY and JWT_VERIFYING_KEY must be set in production.")
SIMPLE_JWT["ALGORITHM"] = JWT_ALGORITHM  # noqa: F405
SIMPLE_JWT["SIGNING_KEY"] = JWT_SIGNING_KEY  # noqa: F405
SIMPLE_JWT["VERIFYING_KEY"] = JWT_VERIFYING_KEY  # noqa: F405

ENVIRONMENT_NAME = "production"
