from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .feedback import MyFeedbackView, PlatformFeedbackDetailView, PlatformFeedbackListView
from .views import (
    BranchFacilityRegistryView,
    BranchRegulatoryFilesView,
    BranchRegulatoryFileView,
    BranchRegulatoryRecordsView,
    BranchRegulatoryRecordView,
    BranchViewSet,
    DepartmentViewSet,
    MySubscriptionBillingView,
    MySubscriptionView,
    OrganizationDetailView,
    OrganizationEmailSettingsView,
    OrganizationListCreateView,
    OrganizationLogoUploadView,
    OrganizationSetupChecklistView,
    OrganizationSmsSettingsView,
    OrganizationSmsTestView,
    OrganizationStatusView,
    OrganizationSubscriptionBillingView,
    OrganizationThemeView,
    OrgDashboardStatsView,
    PlatformAiSettingsView,
    PlatformAiTestView,
    PlatformBrandingView,
    PlatformDashboardStatsView,
    PlatformEmailSettingsView,
    PlatformHealthView,
    PlatformHieCallbackRegistrationView,
    PlatformHieLogView,
    PlatformHieSettingsView,
    PlatformHieTestView,
    PlatformSmsSettingsView,
    PlatformSmsTestView,
    SubscriptionPlanViewSet,
    SubscriptionPolicyView,
    SubscriptionStatementPrintView,
    SubscriptionStatementSupersedeView,
    SubscriptionViewSet,
)

router = DefaultRouter()
router.register(r"branches", BranchViewSet, basename="branch")
router.register(r"departments", DepartmentViewSet, basename="department")
router.register(r"subscription-plans", SubscriptionPlanViewSet, basename="subscription-plan")
router.register(r"subscriptions", SubscriptionViewSet, basename="subscription")

urlpatterns = [
    path("feedback/", MyFeedbackView.as_view(), name="platform-feedback-mine"),
    path("feedback/all/", PlatformFeedbackListView.as_view(), name="platform-feedback-all"),
    path(
        "feedback/all/<uuid:pk>/",
        PlatformFeedbackDetailView.as_view(),
        name="platform-feedback-detail",
    ),
    path("organizations/", OrganizationListCreateView.as_view(), name="platform-organizations"),
    path(
        "organizations/<uuid:pk>/",
        OrganizationDetailView.as_view(),
        name="platform-organization-detail",
    ),
    path(
        "organizations/<uuid:pk>/status/",
        OrganizationStatusView.as_view(),
        name="platform-organization-status",
    ),
    path(
        "organizations/<uuid:pk>/logo/",
        OrganizationLogoUploadView.as_view(),
        name="platform-organization-logo",
    ),
    path(
        "organizations/<uuid:pk>/setup-checklist/",
        OrganizationSetupChecklistView.as_view(),
        name="platform-organization-setup-checklist",
    ),
    path(
        "organizations/<uuid:pk>/email-settings/",
        OrganizationEmailSettingsView.as_view(),
        name="platform-organization-email-settings",
    ),
    path(
        "organizations/<uuid:pk>/sms-settings/",
        OrganizationSmsSettingsView.as_view(),
        name="platform-organization-sms-settings",
    ),
    path(
        "organizations/<uuid:pk>/sms-settings/test/",
        OrganizationSmsTestView.as_view(),
        name="platform-organization-sms-settings-test",
    ),
    path(
        "organizations/<uuid:pk>/theme/",
        OrganizationThemeView.as_view(),
        name="platform-organization-theme",
    ),
    path("dashboard-stats/", PlatformDashboardStatsView.as_view(), name="platform-dashboard-stats"),
    path("branding/", PlatformBrandingView.as_view(), name="platform-branding"),
    path("email-settings/", PlatformEmailSettingsView.as_view(), name="platform-email-settings"),
    path("sms-settings/", PlatformSmsSettingsView.as_view(), name="platform-sms-settings"),
    path("sms-settings/test/", PlatformSmsTestView.as_view(), name="platform-sms-settings-test"),
    path("ai-settings/", PlatformAiSettingsView.as_view(), name="platform-ai-settings"),
    path("ai-settings/test/", PlatformAiTestView.as_view(), name="platform-ai-settings-test"),
    path("hie-settings/", PlatformHieSettingsView.as_view(), name="platform-hie-settings"),
    path("hie-settings/test/", PlatformHieTestView.as_view(), name="platform-hie-settings-test"),
    path(
        "hie-settings/register-callbacks/",
        PlatformHieCallbackRegistrationView.as_view(),
        name="platform-hie-register-callbacks",
    ),
    path("hie-settings/log/", PlatformHieLogView.as_view(), name="platform-hie-log"),
    path(
        "branches/<uuid:pk>/facility-registry/",
        BranchFacilityRegistryView.as_view(),
        name="branch-facility-registry",
    ),
    path(
        "branches/<uuid:pk>/regulatory-records/",
        BranchRegulatoryRecordsView.as_view(),
        name="branch-regulatory-records",
    ),
    path(
        "branches/<uuid:pk>/regulatory-records/<uuid:record_id>/",
        BranchRegulatoryRecordView.as_view(),
        name="branch-regulatory-record",
    ),
    path(
        "branches/<uuid:pk>/regulatory-records/<uuid:record_id>/files/",
        BranchRegulatoryFilesView.as_view(),
        name="branch-regulatory-files",
    ),
    path(
        "branches/<uuid:pk>/regulatory-records/<uuid:record_id>/files/<uuid:file_id>/",
        BranchRegulatoryFileView.as_view(),
        name="branch-regulatory-file",
    ),
    path("health/", PlatformHealthView.as_view(), name="platform-health"),
    path("subscription-policy/", SubscriptionPolicyView.as_view(), name="subscription-policy"),
    path("my-subscription/", MySubscriptionView.as_view(), name="my-subscription"),
    path(
        "my-subscription/billing/",
        MySubscriptionBillingView.as_view(),
        name="my-subscription-billing",
    ),
    path(
        "organizations/<uuid:pk>/subscription-billing/",
        OrganizationSubscriptionBillingView.as_view(),
        name="platform-organization-subscription-billing",
    ),
    path(
        "subscription-statements/<uuid:pk>/supersede/",
        SubscriptionStatementSupersedeView.as_view(),
        name="subscription-statement-supersede",
    ),
    path(
        "subscription-statements/<uuid:pk>/print/",
        SubscriptionStatementPrintView.as_view(),
        name="subscription-statement-print",
    ),
    path("org-dashboard-stats/", OrgDashboardStatsView.as_view(), name="org-dashboard-stats"),
    path("", include(router.urls)),
]
