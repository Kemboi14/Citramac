"""
URL configuration for the config project.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.db import connections
from django.db.utils import OperationalError
from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView


def healthz(request):
    """Liveness/readiness probe target for Docker/Kubernetes — checks DB connectivity."""
    checks = {}
    try:
        connections["default"].cursor()
        checks["database"] = "ok"
    except OperationalError:
        checks["database"] = "unavailable"

    try:
        from django.core.cache import cache

        cache.set("healthz:redis", "ok", timeout=5)
        checks["redis"] = "ok" if cache.get("healthz:redis") == "ok" else "unavailable"
    except Exception:
        checks["redis"] = "unavailable"

    status = 200 if all(value == "ok" for value in checks.values()) else 503
    return JsonResponse(
        {"status": "ok" if status == 200 else "degraded", "checks": checks}, status=status
    )


class SuperuserAdminAuthenticationForm(AdminAuthenticationForm):
    """The admin sign-in refuses anyone but a superuser (not just is_staff)."""

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser:
            raise ValidationError(
                self.error_messages["invalid_login"],
                code="invalid_login",
                params={"username": self.username_field.verbose_name},
            )


# Only superusers may use the admin: it reads and writes every organisation's
# records with none of the app's own role checks or sign-in OTP.
admin.site.login_form = SuperuserAdminAuthenticationForm
admin.site.has_permission = lambda request: bool(
    request.user.is_active and request.user.is_superuser
)

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    # Prometheus scrape target — docs/12-DEVOPS-DEPLOYMENT.md §12.5.
    path("", include("django_prometheus.urls")),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.accounts.governance_urls")),
    path("api/v1/platform/", include("apps.tenancy.urls")),
    path("api/v1/", include("apps.sysadmin_audit.urls")),
    path("api/v1/", include("apps.security.urls")),
    path("api/v1/", include("apps.client_registry.urls")),
    path("api/v1/", include("apps.care_pathway.urls")),
    path("api/v1/", include("apps.dha_interop.urls")),
    path("api/v1/", include("apps.clinical_encounter.urls")),
    path("api/v1/", include("apps.moh_reporting.urls")),
    path("api/v1/", include("apps.mhp_program.urls")),
    path("api/v1/", include("apps.billing.urls")),
    path("api/v1/", include("apps.insurance_claims.urls")),
    path("api/v1/", include("apps.lims.urls")),
    path("api/v1/", include("apps.pharmacy.urls")),
    path("api/v1/", include("apps.ipd_ward.urls")),
    path("api/v1/notifications/", include("apps.notifications.urls")),
    path("api/v1/retention/", include("apps.retention.urls")),
    path("api/v1/compliance/", include("apps.compliance.urls")),
    path("api/v1/documents/", include("apps.documents.urls")),
]

# Hidden path (DJANGO_ADMIN_URL), or no admin at all when it is empty.
if settings.ADMIN_URL:
    urlpatterns.insert(0, path(settings.ADMIN_URL, admin.site.urls))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
