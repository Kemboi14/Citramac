from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AccommodationTypeViewSet,
    AdmissionHandoversView,
    AdmissionShiftNurseView,
    AdmissionTodayView,
    AdmissionViewSet,
    AdmissionWardActivitiesView,
    BedViewSet,
    HandoverAcknowledgeView,
    MedicationAdministrationViewSet,
    NursingNoteViewSet,
    RoomViewSet,
    WardActivityStatusView,
    WardViewSet,
)

router = DefaultRouter()
router.register("ipd/wards", WardViewSet, basename="ipd-ward")
router.register("ipd/beds", BedViewSet, basename="ipd-bed")
router.register("ipd/rooms", RoomViewSet, basename="ipd-room")
router.register(
    "ipd/accommodation-types", AccommodationTypeViewSet, basename="ipd-accommodation-type"
)
router.register("ipd/admissions", AdmissionViewSet, basename="ipd-admission")
router.register("ipd/mar", MedicationAdministrationViewSet, basename="ipd-mar")
router.register("ipd/nursing-notes", NursingNoteViewSet, basename="ipd-nursing-note")

urlpatterns = [
    path(
        "ipd/admissions/<uuid:admission_id>/handovers/",
        AdmissionHandoversView.as_view(),
        name="ipd-admission-handovers",
    ),
    path(
        "ipd/admissions/<uuid:admission_id>/today/",
        AdmissionTodayView.as_view(),
        name="ipd-admission-today",
    ),
    path(
        "ipd/handovers/<uuid:pk>/acknowledge/",
        HandoverAcknowledgeView.as_view(),
        name="ipd-handover-acknowledge",
    ),
    path(
        "ipd/admissions/<uuid:admission_id>/shift-nurse/",
        AdmissionShiftNurseView.as_view(),
        name="ipd-admission-shift-nurse",
    ),
    path(
        "ipd/admissions/<uuid:admission_id>/activities/",
        AdmissionWardActivitiesView.as_view(),
        name="ipd-admission-activities",
    ),
    path(
        "ipd/activities/<uuid:pk>/status/",
        WardActivityStatusView.as_view(),
        name="ipd-activity-status",
    ),
    *router.urls,
]
