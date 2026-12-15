import { useAuth } from "../auth/useAuth";
import { AppShell } from "./AppShell";
import { CLINICAL_NAV, holdsAny, navForPermissions } from "./navConfig";
import { isOrgAdminProfile } from "./profileAccess";
import { GlobalClientSearch } from "./GlobalClientSearch";
import { OrgBranchPill } from "./OrgBranchPill";
import { TopbarActions } from "./TopbarActions";
import { initialsAndLabel } from "./userDisplay";

// Topbar titles where the mockup's title differs from the nav label
// (docs/15-CLINICAL-WORKSPACE-V3.md §1.1).
const FOCUS_ROUTES = ["/clinical/psychotherapy/individual/session"];

const PAGE_TITLES: Record<string, string> = {
  "/clinical/registration": "Client registry",
  "/clinical/triage": "Triage & Queue",
  "/clinical/triage/*": "Triage encounter",
  "/clinical/psychiatry": "Psychiatry",
  "/clinical/psychiatry/queue": "Psychiatry queue",
  "/clinical/psychiatry/assessments/*": "Psychiatric assessment",
  "/clinical/clients/*": "Client Record",
  "/clinical/inpatient": "Inpatient Admissions",
  "/clinical/inpatient/ward": "Ward Board",
  "/clinical/psychotherapy/group": "Group Psychotherapy",
  "/clinical/psychotherapy/individual": "Individual Psychotherapy",
  "/clinical/psychotherapy/individual/session/*": "Psychotherapy session",
  "/clinical/documents": "Clinical Documents",
  "/clinical/documents/*": "Signed Triage Assessment",
  // More specific than documents/* (longest prefix wins), so a new or
  // generated document isn't titled as a signed triage.
  "/clinical/documents/new/*": "New Document",
  "/clinical/documents/generated/*": "Clinical Document",
  "/clinical/reports": "Reports & Analytics",
  "/clinical/reports/moh": "MOH Reports",
  "/clinical/profile": "My Profile",
  "/clinical/feedback": "Give feedback",
  "/clinical/manual": "User manual",
  "/clinical/notifications": "Notifications",
  "/clinical/registry": "Client Registry",
  "/clinical/patient": "Client Workspace",
  "/clinical/attachments": "Attachments",
  "/clinical/caseload": "My Caseload",
  "/clinical/discharge": "Discharge Planning",
  "/clinical/follow-up": "Follow-up",
  "/clinical/referrals": "Referrals",
  "/clinical/referrals/worklist": "Referral Worklist",
  "/clinical/referrals/documents": "Referral Documents",
  "/clinical/pharmacy": "Medication Orders & Review",
  "/clinical/ipd/nursing": "Medication Administration",
  "/clinical/lims": "Laboratory Records",
  "/clinical/mhp/supervision": "Supervision Requests",
  "/clinical/mhp/nacada": "NACADA Report",
};

/** docs/15-CLINICAL-WORKSPACE-V3.md §1.1 — mockups/citramac_clinical_workspace.html. */
export function ClinicalWorkspaceShell() {
  const { claims, profile } = useAuth();
  const { initials, name } = initialsAndLabel(claims);
  const brandSub = `${profile?.organization_name ?? "Organization"} Clinical Workspace`;

  return (
    <AppShell
      brandName="CITRAMAC"
      brandSub={brandSub}
      navGroups={navForPermissions(CLINICAL_NAV, profile?.permissions, isOrgAdminProfile(profile))}
      userInitials={initials}
      userName={name}
      userRole={
        // In the clinical shell, name the clinical role of someone who is also Org Admin.
        (
          claims?.roles?.find((role) => role !== "Org Admin" && role !== "Auditor") ?? claims?.role
        )?.replace(/_/g, " ") || "Clinician"
      }
      searchPlaceholder="Search clients..."
      // The header search opens the client record: only for those who may read it.
      searchSlot={
        holdsAny("clinical.care.record", profile?.permissions, isOrgAdminProfile(profile)) ? (
          <GlobalClientSearch />
        ) : (
          // An empty slot, not the shell's placeholder search box.
          <></>
        )
      }
      profilePath="/clinical/profile"
      feedbackPath="/clinical/feedback"
      manualPath="/clinical/manual"
      variant="brand"
      pageTitles={PAGE_TITLES}
      workspaceTitle="Clinical Workspace"
      focusRoutes={FOCUS_ROUTES}
      topbarRight={
        <TopbarActions pill={<OrgBranchPill />} notificationsPath="/clinical/notifications" />
      }
    />
  );
}
