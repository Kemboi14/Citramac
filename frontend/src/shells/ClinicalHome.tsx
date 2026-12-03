import { Navigate } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { DashboardPage } from "../modules/care/DashboardPage";
import { Callout } from "../modules/care/shared/ui";
import { CLINICAL_NAV, firstAllowedPath, holdsAny, navForPermissions } from "./navConfig";
import { isOrgAdminProfile } from "./profileAccess";

/**
 * The clinical workspace's landing page. The Dashboard is clinical staff's;
 * anyone else lands on the first module their permissions open (a Pharmacist on
 * the pharmacy, Front Desk on the registry) — owner's decision of 2026-12-03.
 */
export function ClinicalHome() {
  const { profile } = useAuth();
  if (!profile) return null;
  const orgAdmin = isOrgAdminProfile(profile);
  if (holdsAny("clinical.care.record", profile.permissions, orgAdmin)) return <DashboardPage />;
  const target = firstAllowedPath(navForPermissions(CLINICAL_NAV, profile.permissions, orgAdmin));
  if (target && target !== "/clinical") return <Navigate to={target} replace />;
  return (
    <div className="p-6">
      <Callout>
        Your role doesn&apos;t open any part of the clinical workspace yet. Ask your Org Admin to
        give it the permissions your work needs.
      </Callout>
    </div>
  );
}
