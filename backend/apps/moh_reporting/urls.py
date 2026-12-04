from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("moh/summaries", views.SummaryViewSet, basename="moh-summary")

urlpatterns = [
    path("moh/settings/", views.SettingsView.as_view(), name="moh-settings"),
    path("moh/attendance/", views.AttendanceView.as_view(), name="moh-attendance"),
    path("moh/registers/204/", views.RegisterView.as_view(form="204"), name="moh-register-204"),
    path(
        "moh/registers/204/print/",
        views.RegisterPrintView.as_view(form="204"),
        name="moh-register-204-print",
    ),
    path("moh/registers/240/", views.RegisterView.as_view(form="240"), name="moh-register-240"),
    path(
        "moh/registers/240/print/",
        views.RegisterPrintView.as_view(form="240"),
        name="moh-register-240-print",
    ),
] + router.urls
