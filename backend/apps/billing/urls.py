from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    CostCenterReportView,
    CostCenterViewSet,
    OrderAddToBillView,
    OrderEmergencyOverrideView,
    OrdersAwaitingPaymentView,
)

router = DefaultRouter()
# Invoices are issued and paid only through the client's billing workspace
# (insurance_claims.workspace): from documented charges, superseded never edited.
router.register("billing/cost-centers", CostCenterViewSet, basename="cost-center")

urlpatterns = [
    path("billing/cost-centers/report/", CostCenterReportView.as_view(), name="cost-center-report"),
    path(
        "billing/orders-awaiting-payment/",
        OrdersAwaitingPaymentView.as_view(),
        name="billing-orders-awaiting-payment",
    ),
    path(
        "billing/orders/<str:kind>/<uuid:pk>/add-to-bill/",
        OrderAddToBillView.as_view(),
        name="billing-order-add-to-bill",
    ),
    path(
        "billing/orders/<str:kind>/<uuid:pk>/emergency/",
        OrderEmergencyOverrideView.as_view(),
        name="billing-order-emergency",
    ),
] + router.urls
