import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { isOrgAdminProfile } from "./profileAccess";
import { permissionsForClinicalRoute } from "./navConfig";

function AccessLoading() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-bg text-sm text-ink-500">
      Checking your access…
    </div>
  );
}

function AccessLoadError({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-surface-bg p-6 text-center">
      <p role="alert" className="text-sm text-ink-700">
        We couldn&apos;t verify your access. Please try again.
      </p>
      <button
        type="button"
        className="rounded-md bg-brand-green px-4 py-2 text-sm font-medium text-white"
        onClick={onRetry}
      >
        Retry
      </button>
    </div>
  );
}

export function ClinicalRouteGuard() {
  const { pathname } = useLocation();
  const { profile, profileLoading, profileLoadError, refreshProfile } = useAuth();
  const requiredPermissions = permissionsForClinicalRoute(pathname);

  if (requiredPermissions === undefined) return <Navigate to="/clinical" replace />;
  if (requiredPermissions === null) return <Outlet />;
  if (profileLoadError) return <AccessLoadError onRetry={() => void refreshProfile()} />;
  if (profileLoading || !profile) return <AccessLoading />;

  const allowed =
    isOrgAdminProfile(profile) ||
    requiredPermissions.some((permission) => profile.permissions.includes(permission));

  return allowed ? <Outlet /> : <Navigate to="/clinical" replace />;
}
