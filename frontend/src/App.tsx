import { lazy, Suspense, type ComponentType } from "react";
import { Loader2 } from "lucide-react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { ActivationPage } from "./auth/ActivationPage";
import { ForgotPasswordPage } from "./auth/ForgotPasswordPage";
import { LoginPage } from "./auth/LoginPage";
import { CookieNotice } from "./legal/CookieNotice";
import { CookiesPage } from "./legal/CookiesPage";
import { ProtectedRoute, ResumeAfterSignInCleanup, RootRedirect } from "./auth/ProtectedRoute";

/** Remount a client page when only the client in the URL changes, so the
 * previous client's data is never shown under the new client's name. */
function ByClient({ page: Page }: { page: ComponentType }) {
  const { patientId } = useParams();
  return <Page key={patientId} />;
}

// Named-export equivalent of React.lazy (which only accepts a default
// export) - keeps every page/shell as its own chunk instead of one ~700KB
// bundle covering all three portals (Clinical/Org Admin/Super Admin), even
// though a given user only ever loads one of them.
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- same constraint as React.lazy<T>, which keeps each component's own props
function lazyNamed<T extends ComponentType<any>>(
  factory: () => Promise<Record<string, T>>,
  name: string,
) {
  return lazy(() => factory().then((module) => ({ default: module[name] })));
}

const ClinicalWorkspaceShell = lazyNamed(
  () => import("./shells/ClinicalWorkspaceShell"),
  "ClinicalWorkspaceShell",
);
const ClinicalRouteGuard = lazyNamed(
  () => import("./shells/ClinicalRouteGuard"),
  "ClinicalRouteGuard",
);
const OrgAdminShell = lazyNamed(() => import("./shells/OrgAdminShell"), "OrgAdminShell");
const SuperAdminShell = lazyNamed(() => import("./shells/SuperAdminShell"), "SuperAdminShell");

const MyProfilePage = lazyNamed(() => import("./modules/MyProfilePage"), "MyProfilePage");
const FeedbackPage = lazyNamed(() => import("./modules/FeedbackPage"), "FeedbackPage");
const UserManualPage = lazyNamed(() => import("./modules/UserManualPage"), "UserManualPage");
const PlatformFeedbackPage = lazyNamed(
  () => import("./modules/super-admin/PlatformFeedbackPage"),
  "PlatformFeedbackPage",
);
const PlatformFeedbackDetailPage = lazyNamed(
  () => import("./modules/super-admin/PlatformFeedbackDetailPage"),
  "PlatformFeedbackDetailPage",
);
const NotificationsPage = lazyNamed(
  () => import("./modules/NotificationsPage"),
  "NotificationsPage",
);

// docs/15-CLINICAL-WORKSPACE-V3.md — the approved 2026-10-07 clinical workspace.
const ClinicalHome = lazyNamed(() => import("./shells/ClinicalHome"), "ClinicalHome");
const RegistrationPage = lazyNamed(
  () => import("./modules/care/RegistrationPage"),
  "RegistrationPage",
);
const TriageWorklistPage = lazyNamed(
  () => import("./modules/care/TriageWorklistPage"),
  "TriageWorklistPage",
);
const TriageEncounterPage = lazyNamed(
  () => import("./modules/care/TriageEncounterPage"),
  "TriageEncounterPage",
);
const PsychiatryAssessmentsPage = lazyNamed(
  () => import("./modules/care/PsychiatryAssessmentsPage"),
  "PsychiatryAssessmentsPage",
);
const AllergiesPage = lazyNamed(() => import("./modules/care/AllergiesPage"), "AllergiesPage");
const WithdrawalPage = lazyNamed(() => import("./modules/care/WithdrawalPage"), "WithdrawalPage");
const InterventionPage = lazyNamed(
  () => import("./modules/care/InterventionPage"),
  "InterventionPage",
);
const PsychiatryAssessmentPage = lazyNamed(
  () => import("./modules/care/PsychiatryAssessmentPage"),
  "PsychiatryAssessmentPage",
);
const PsychiatryQueuePage = lazyNamed(
  () => import("./modules/care/PsychiatryQueuePage"),
  "PsychiatryQueuePage",
);
const ReferralsPage = lazyNamed(() => import("./modules/care/ReferralsPage"), "ReferralsPage");
const ClientRecordPage = lazyNamed(
  () => import("./modules/care/ClientRecordPage"),
  "ClientRecordPage",
);
const InpatientAdmissionsPage = lazyNamed(
  () => import("./modules/care/InpatientAdmissionsPage"),
  "InpatientAdmissionsPage",
);
const WardBoardPage = lazyNamed(() => import("./modules/care/WardBoardPage"), "WardBoardPage");
const PsychotherapyClientsPage = lazyNamed(
  () => import("./modules/care/PsychotherapyClientsPage"),
  "PsychotherapyClientsPage",
);
const PsychotherapySessionPage = lazyNamed(
  () => import("./modules/care/PsychotherapySessionPage"),
  "PsychotherapySessionPage",
);
const DocumentsPage = lazyNamed(() => import("./modules/care/DocumentsPage"), "DocumentsPage");
const DischargePlanningPage = lazyNamed(
  () => import("./modules/care/DischargePlanningPage"),
  "DischargePlanningPage",
);
const FollowUpPage = lazyNamed(() => import("./modules/care/FollowUpPage"), "FollowUpPage");
const NewDocumentPage = lazyNamed(
  () => import("./modules/care/documents/NewDocumentPage"),
  "NewDocumentPage",
);
const GeneratedDocumentPage = lazyNamed(
  () => import("./modules/care/documents/GeneratedDocumentPage"),
  "GeneratedDocumentPage",
);
const SignedTriageDocumentPage = lazyNamed(
  () => import("./modules/care/SignedTriageDocumentPage"),
  "SignedTriageDocumentPage",
);
const BillingPage = lazyNamed(() => import("./modules/care/BillingPage"), "BillingPage");
const ReportsPage = lazyNamed(() => import("./modules/care/ReportsPage"), "ReportsPage");
const ClinicalReportPage = lazyNamed(
  () => import("./modules/care/ClinicalReportPage"),
  "ClinicalReportPage",
);
// docs/16-DATA-PROTECTION-COMPLIANCE.md — legal opinion of 2 October 2026.
const BreachIncidentsPage = lazyNamed(
  () => import("./modules/org-admin/BreachIncidentsPage"),
  "BreachIncidentsPage",
);
const SupportAccessPage = lazyNamed(
  () => import("./modules/org-admin/SupportAccessPage"),
  "SupportAccessPage",
);
const DataProtectionPage = lazyNamed(
  () => import("./modules/org-admin/DataProtectionPage"),
  "DataProtectionPage",
);
const PlatformBreachIncidentsPage = lazyNamed(
  () => import("./modules/super-admin/BreachIncidentsPage"),
  "PlatformBreachIncidentsPage",
);
const PlatformSupportAccessPage = lazyNamed(
  () => import("./modules/super-admin/SupportAccessPage"),
  "PlatformSupportAccessPage",
);
const TenantCompliancePage = lazyNamed(
  () => import("./modules/super-admin/TenantCompliancePage"),
  "TenantCompliancePage",
);
const PlatformCompliancePage = lazyNamed(
  () => import("./modules/super-admin/PlatformCompliancePage"),
  "PlatformCompliancePage",
);
const DownloadRequestsPage = lazyNamed(
  () => import("./modules/org-admin/DownloadRequestsPage"),
  "DownloadRequestsPage",
);
const OrgAuditLogPage = lazyNamed(
  () => import("./modules/org-admin/AuditLogPage"),
  "OrgAuditLogPage",
);
const ClinicalAssessmentsPage = lazyNamed(
  () => import("./modules/org-admin/ClinicalAssessmentsPage"),
  "ClinicalAssessmentsPage",
);
const ConsentWordingPage = lazyNamed(
  () => import("./modules/org-admin/ConsentWordingPage"),
  "ConsentWordingPage",
);
const ServiceTariffPage = lazyNamed(
  () => import("./modules/org-admin/ServiceTariffPage"),
  "ServiceTariffPage",
);
const MyTasksPage = lazyNamed(() => import("./modules/care/MyTasks"), "MyTasksPage");
const CaseloadPage = lazyNamed(() => import("./modules/clinical/CaseloadPage"), "CaseloadPage");
const RegistrationDetailsPage = lazyNamed(
  () => import("./modules/clinical/RegistrationDetailsPage"),
  "RegistrationDetailsPage",
);
const ClientReportPage = lazyNamed(
  () => import("./modules/care/ClientReportPage"),
  "ClientReportPage",
);
const ClientRegistryPage = lazyNamed(
  () => import("./modules/clinical/ClientRegistryPage"),
  "ClientRegistryPage",
);
const AppointmentsPage = lazyNamed(
  () => import("./modules/clinical/AppointmentsPage"),
  "AppointmentsPage",
);
const AttachmentsPage = lazyNamed(
  () => import("./modules/clinical/AttachmentsPage"),
  "AttachmentsPage",
);
const NursingCarePage = lazyNamed(
  () => import("./modules/clinical/NursingCarePage"),
  "NursingCarePage",
);
const GroupProgrammePage = lazyNamed(
  () => import("./modules/care/groupProgramme/GroupProgrammePage"),
  "GroupProgrammePage",
);
const LimsPage = lazyNamed(() => import("./modules/clinical/LimsPage"), "LimsPage");
const PharmacyPage = lazyNamed(() => import("./modules/clinical/PharmacyPage"), "PharmacyPage");
const DepotsDuePage = lazyNamed(() => import("./modules/clinical/DepotsDuePage"), "DepotsDuePage");
const PharmacyRequestsPage = lazyNamed(
  () => import("./modules/clinical/PharmacyRequestsPage"),
  "PharmacyRequestsPage",
);
const MedicineIngredientsPage = lazyNamed(
  () => import("./modules/clinical/MedicineIngredientsPage"),
  "MedicineIngredientsPage",
);
const PharmacyControlledPage = lazyNamed(
  () => import("./modules/clinical/PharmacyControlledPage"),
  "PharmacyControlledPage",
);
const PharmacyStockPage = lazyNamed(
  () => import("./modules/clinical/PharmacyStockPage"),
  "PharmacyStockPage",
);
const ClinicalReviewPage = lazyNamed(
  () => import("./modules/clinical/ClinicalReviewPage"),
  "ClinicalReviewPage",
);
const SupervisionRequestsPage = lazyNamed(
  () => import("./modules/clinical/SupervisionRequestsPage"),
  "SupervisionRequestsPage",
);
const SupervisionRequestDetailPage = lazyNamed(
  () => import("./modules/clinical/SupervisionRequestDetailPage"),
  "SupervisionRequestDetailPage",
);
const MohReportsPage = lazyNamed(
  () => import("./modules/clinical/MohReportsPage"),
  "MohReportsPage",
);
const NacadaReportPage = lazyNamed(
  () => import("./modules/clinical/NacadaReportPage"),
  "NacadaReportPage",
);

const ErasureRequestsPage = lazyNamed(
  () => import("./modules/org-admin/ErasureRequestsPage"),
  "ErasureRequestsPage",
);
const DataRetentionPage = lazyNamed(
  () => import("./modules/org-admin/DataRetentionPage"),
  "DataRetentionPage",
);
const SubscriptionPage = lazyNamed(
  () => import("./modules/org-admin/SubscriptionPage"),
  "SubscriptionPage",
);
const DataLifecyclePage = lazyNamed(
  () => import("./modules/super-admin/DataLifecyclePage"),
  "DataLifecyclePage",
);
const OrgDashboardPage = lazyNamed(
  () => import("./modules/org-admin/OrgDashboardPage"),
  "OrgDashboardPage",
);
const WardBedManagementPage = lazyNamed(
  () => import("./modules/org-admin/WardBedManagementPage"),
  "WardBedManagementPage",
);
const StaffTeamPage = lazyNamed(() => import("./modules/org-admin/StaffTeamPage"), "StaffTeamPage");
const OrgRolesPermissionsPage = lazyNamed(
  () => import("./modules/org-admin/OrgRolesPermissionsPage"),
  "OrgRolesPermissionsPage",
);
const BranchSettingsPage = lazyNamed(
  () => import("./modules/org-admin/BranchSettingsPage"),
  "BranchSettingsPage",
);
const BranchesAndDepartmentsPage = lazyNamed(
  () => import("./modules/org-admin/BranchesAndDepartmentsPage"),
  "BranchesAndDepartmentsPage",
);

const SecurityDashboardPage = lazyNamed(
  () => import("./modules/super-admin/SecurityDashboardPage"),
  "SecurityDashboardPage",
);
const SecurityPoliciesPage = lazyNamed(
  () => import("./modules/super-admin/SecurityPoliciesPage"),
  "SecurityPoliciesPage",
);
const TenantSecurityPage = lazyNamed(
  () => import("./modules/super-admin/TenantSecurityPage"),
  "TenantSecurityPage",
);
const SecurityAuditLogsPage = lazyNamed(
  () => import("./modules/super-admin/SecurityAuditLogsPage"),
  "SecurityAuditLogsPage",
);
const SecurityAlertsPage = lazyNamed(
  () => import("./modules/super-admin/SecurityAlertsPage"),
  "SecurityAlertsPage",
);
const PlatformDashboardPage = lazyNamed(
  () => import("./modules/super-admin/PlatformDashboardPage"),
  "PlatformDashboardPage",
);
const PlatformEmailSettingsPage = lazyNamed(
  () => import("./modules/super-admin/PlatformEmailSettingsPage"),
  "PlatformEmailSettingsPage",
);
const PlatformThemePage = lazyNamed(
  () => import("./modules/super-admin/PlatformThemePage"),
  "PlatformThemePage",
);
const PlatformAiSettingsPage = lazyNamed(
  () => import("./modules/super-admin/PlatformAiSettingsPage"),
  "PlatformAiSettingsPage",
);
const ServiceCataloguePage = lazyNamed(
  () => import("./modules/super-admin/ServiceCataloguePage"),
  "ServiceCataloguePage",
);
const PlatformHieSettingsPage = lazyNamed(
  () => import("./modules/super-admin/PlatformHieSettingsPage"),
  "PlatformHieSettingsPage",
);
const PlatformSmsSettingsPage = lazyNamed(
  () => import("./modules/super-admin/PlatformSmsSettingsPage"),
  "PlatformSmsSettingsPage",
);
const OrganizationsPage = lazyNamed(
  () => import("./modules/super-admin/OrganizationsPage"),
  "OrganizationsPage",
);
const BranchesPage = lazyNamed(() => import("./modules/super-admin/BranchesPage"), "BranchesPage");
const SubscriptionsPage = lazyNamed(
  () => import("./modules/super-admin/SubscriptionsPage"),
  "SubscriptionsPage",
);
const GlobalRolesPage = lazyNamed(
  () => import("./modules/super-admin/GlobalRolesPage"),
  "GlobalRolesPage",
);
const AuditLogPage = lazyNamed(() => import("./modules/super-admin/AuditLogPage"), "AuditLogPage");

function RouteLoadingFallback() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-bg">
      <Loader2 className="h-6 w-6 animate-spin text-ink-400" />
    </div>
  );
}

function App() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <ResumeAfterSignInCleanup />
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/activate" element={<ActivationPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/cookies" element={<CookiesPage />} />

        <Route path="/" element={<RootRedirect />} />

        <Route element={<ProtectedRoute allowedRoles={["SUPER_ADMIN"]} />}>
          <Route path="/super-admin" element={<SuperAdminShell />}>
            <Route index element={<PlatformDashboardPage />} />
            <Route path="organizations" element={<OrganizationsPage />} />
            <Route path="branches" element={<BranchesPage />} />
            <Route path="subscriptions" element={<SubscriptionsPage />} />
            <Route path="data-lifecycle" element={<DataLifecyclePage />} />
            <Route path="email-settings" element={<PlatformEmailSettingsPage />} />
            <Route path="sms-settings" element={<PlatformSmsSettingsPage />} />
            <Route path="ai-settings" element={<PlatformAiSettingsPage />} />
            <Route path="hie-settings" element={<PlatformHieSettingsPage />} />
            <Route path="theme" element={<PlatformThemePage />} />
            <Route path="service-catalogue" element={<ServiceCataloguePage />} />
            <Route path="feedback" element={<PlatformFeedbackPage />} />
            <Route path="feedback/:id" element={<PlatformFeedbackDetailPage />} />
            <Route path="manual" element={<UserManualPage />} />
            <Route path="roles" element={<GlobalRolesPage />} />
            <Route path="audit-log" element={<AuditLogPage />} />
            <Route path="security-dashboard" element={<SecurityDashboardPage />} />
            <Route path="security-policies" element={<SecurityPoliciesPage />} />
            <Route path="tenant-security" element={<TenantSecurityPage />} />
            <Route path="security-audit-logs" element={<SecurityAuditLogsPage />} />
            <Route path="security-alerts" element={<SecurityAlertsPage />} />
            <Route path="breach-incidents" element={<PlatformBreachIncidentsPage />} />
            <Route path="support-access" element={<PlatformSupportAccessPage />} />
            <Route path="tenant-compliance" element={<TenantCompliancePage />} />
            <Route path="platform-compliance" element={<PlatformCompliancePage />} />
            <Route path="profile" element={<MyProfilePage />} />
            <Route path="notifications" element={<NotificationsPage />} />
          </Route>
        </Route>

        <Route element={<ProtectedRoute allowedRoles={["Org Admin", "Auditor"]} />}>
          <Route path="/org-admin" element={<OrgAdminShell />}>
            <Route path="audit-log" element={<OrgAuditLogPage />} />
            <Route path="feedback" element={<FeedbackPage />} />
            <Route path="manual" element={<UserManualPage />} />
            <Route path="notifications" element={<NotificationsPage />} />
            <Route element={<ProtectedRoute allowedRoles={["Org Admin"]} />}>
              <Route index element={<OrgDashboardPage />} />
              <Route path="download-requests" element={<DownloadRequestsPage />} />
              <Route path="wards" element={<WardBedManagementPage />} />
              <Route path="branches" element={<BranchesAndDepartmentsPage />} />
              <Route path="staff" element={<StaffTeamPage />} />
              <Route path="branch-settings" element={<BranchSettingsPage />} />
              <Route path="roles" element={<OrgRolesPermissionsPage />} />
              <Route path="profile" element={<MyProfilePage />} />
              <Route path="data-requests" element={<ErasureRequestsPage />} />
              <Route path="data-retention" element={<DataRetentionPage />} />
              <Route path="subscription" element={<SubscriptionPage />} />
              <Route path="service-tariff" element={<ServiceTariffPage />} />
              <Route path="consent-wording" element={<ConsentWordingPage />} />
              <Route path="clinical-assessments" element={<ClinicalAssessmentsPage />} />
              <Route path="pharmacy/stock" element={<PharmacyStockPage />} />
              <Route path="pharmacy/controlled" element={<PharmacyControlledPage />} />
              <Route path="pharmacy/ingredients" element={<MedicineIngredientsPage />} />
              <Route path="reports/moh" element={<MohReportsPage />} />
              <Route path="breach-incidents" element={<BreachIncidentsPage />} />
              <Route path="support-access" element={<SupportAccessPage />} />
              <Route path="data-protection" element={<DataProtectionPage />} />
            </Route>
          </Route>
        </Route>

        {/* Everyone else authenticated (Doctor, Nurse, Therapist, etc.) — the frontline Clinical Workspace. */}
        <Route element={<ProtectedRoute />}>
          <Route element={<ClinicalRouteGuard />}>
            <Route path="/clinical" element={<ClinicalWorkspaceShell />}>
              <Route index element={<ClinicalHome />} />
              <Route path="caseload" element={<CaseloadPage />} />
              <Route path="tasks" element={<MyTasksPage />} />
              <Route path="registration" element={<RegistrationPage />} />
              <Route path="triage" element={<TriageWorklistPage />} />
              <Route path="triage/:triageId" element={<TriageEncounterPage />} />
              <Route path="psychiatry" element={<PsychiatryAssessmentsPage />} />
              <Route path="psychiatry/queue" element={<PsychiatryQueuePage />} />
              <Route
                path="psychiatry/assessments/:patientId"
                element={<PsychiatryAssessmentPage />}
              />
              <Route path="withdrawal/:patientId" element={<WithdrawalPage />} />
              <Route path="clients/:patientId" element={<Navigate to="triage" replace />} />
              <Route
                path="clients/:patientId/actions/:actionKey"
                element={<ByClient page={InterventionPage} />}
              />
              <Route path="clients/:patientId/report" element={<ClientReportPage />} />
              <Route
                path="clients/:patientId/allergies"
                element={<ByClient page={AllergiesPage} />}
              />
              <Route path="clients/:patientId/registration" element={<RegistrationDetailsPage />} />
              <Route path="clients/:patientId/:view" element={<ClientRecordPage />} />
              <Route path="inpatient" element={<InpatientAdmissionsPage />} />
              <Route path="inpatient/ward" element={<WardBoardPage />} />
              <Route path="psychotherapy/individual" element={<PsychotherapyClientsPage />} />
              <Route
                path="psychotherapy/individual/session/:patientId"
                element={<PsychotherapySessionPage />}
              />
              <Route
                path="psychotherapy/individual/session/:patientId/:episodeId"
                element={<PsychotherapySessionPage />}
              />
              <Route
                path="psychotherapy/individual/session/:patientId/:episodeId/note/:noteId"
                element={<PsychotherapySessionPage />}
              />
              <Route
                path="psychotherapy/family"
                element={<PsychotherapyClientsPage kind="family" />}
              />
              <Route
                path="psychotherapy/family/session/:patientId"
                element={<PsychotherapySessionPage kind="family" />}
              />
              <Route
                path="psychotherapy/family/session/:patientId/:episodeId"
                element={<PsychotherapySessionPage kind="family" />}
              />
              <Route
                path="psychotherapy/family/session/:patientId/:episodeId/note/:noteId"
                element={<PsychotherapySessionPage kind="family" />}
              />
              <Route path="psychotherapy/group" element={<GroupProgrammePage />} />
              <Route path="documents" element={<DocumentsPage />} />
              <Route path="referrals" element={<ReferralsPage />} />
              <Route path="referrals/worklist" element={<PsychiatryQueuePage />} />
              <Route path="referrals/documents" element={<DocumentsPage />} />
              <Route path="discharge" element={<DischargePlanningPage />} />
              <Route path="follow-up" element={<FollowUpPage />} />
              <Route path="followup" element={<Navigate to="/clinical/follow-up" replace />} />
              <Route
                path="discharge/summary"
                element={<Navigate to="/clinical/discharge" replace />}
              />
              <Route path="documents/new/:templateId" element={<NewDocumentPage />} />
              <Route path="documents/generated/:id" element={<GeneratedDocumentPage />} />
              <Route path="documents/:assessmentId" element={<SignedTriageDocumentPage />} />
              <Route path="billing" element={<BillingPage />} />
              <Route path="reports" element={<ReportsPage />} />
              <Route path="reports/clinical" element={<ClinicalReportPage />} />
              <Route path="reports/moh" element={<MohReportsPage />} />
              <Route path="registry" element={<ClientRegistryPage />} />
              {/* The v3 client workspace and Client History were retired (2026-11-26):
                the client record and the v5 intake replace them. */}
              <Route path="patient" element={<Navigate to="/clinical/registry" replace />} />
              <Route path="attachments" element={<AttachmentsPage />} />
              <Route path="appointments" element={<AppointmentsPage />} />
              <Route path="client-history" element={<Navigate to="/clinical/registry" replace />} />
              <Route path="ipd/nursing" element={<NursingCarePage />} />
              {/* The v3 Triage & MSE and encounter (SOAP) screens were retired: triage is
                the v5 worklist, notes are progress notes on the client record. */}
              <Route path="triage-mse" element={<Navigate to="/clinical/triage" replace />} />
              <Route path="review" element={<ClinicalReviewPage />} />
              <Route path="encounter" element={<Navigate to="/clinical/registry" replace />} />
              <Route path="lims" element={<LimsPage />} />
              <Route path="pharmacy" element={<PharmacyPage />} />
              <Route path="pharmacy/depots" element={<DepotsDuePage />} />
              <Route path="pharmacy/requests" element={<PharmacyRequestsPage />} />
              <Route path="pharmacy/stock" element={<PharmacyStockPage />} />
              <Route path="pharmacy/controlled" element={<PharmacyControlledPage />} />
              <Route path="pharmacy/ingredients" element={<MedicineIngredientsPage />} />
              {/* One admission flow (legal status first): the old ADT screen redirects. */}
              <Route path="ipd" element={<Navigate to="/clinical/inpatient" replace />} />
              {/* The v3 session pages are retired: sessions are recorded in the
                psychotherapy module, which enforces the therapy contract. */}
              <Route
                path="mhp/individual"
                element={<Navigate to="/clinical/psychotherapy/individual" replace />}
              />
              <Route
                path="mhp/family"
                element={<Navigate to="/clinical/psychotherapy/family" replace />}
              />
              <Route
                path="mhp/group"
                element={<Navigate to="/clinical/psychotherapy/group" replace />}
              />
              <Route path="mhp/supervision" element={<SupervisionRequestsPage />} />
              <Route path="mhp/supervision/:id" element={<SupervisionRequestDetailPage />} />
              <Route path="mhp/nacada" element={<NacadaReportPage />} />
              <Route path="profile" element={<MyProfilePage />} />
              <Route path="feedback" element={<FeedbackPage />} />
              <Route path="manual" element={<UserManualPage />} />
              <Route path="notifications" element={<NotificationsPage showDecisionInbox />} />

              {/*
              Honest placeholders — nav leaves from the new mockup with no
              backing model/spec anywhere (docs/07-CLINICAL-MODULES-SPEC.md).
              See /home/nick/.claude/plans/drifting-baking-falcon.md.
            */}
            </Route>
          </Route>
        </Route>

        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <CookieNotice />
    </Suspense>
  );
}

export default App;
