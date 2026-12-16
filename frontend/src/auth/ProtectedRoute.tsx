import { useEffect } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { shellPathForRole } from "../lib/roleRouting";
import type { ResumeAfterSignIn } from "./authContextObject";
import { useAuth } from "./useAuth";

function FullPageSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-bg text-sm text-ink-500">
      Loading…
    </div>
  );
}

/**
 * Gate for authenticated routes. `allowedRoles`, when given, redirects a
 * mismatched role to the shell that actually matches theirs (so a Doctor
 * hitting /super-admin directly lands on /clinical, not a blank/broken
 * page) — real authorization is still enforced server-side per request
 * regardless (docs/09-SECURITY-COMPLIANCE.md §9.3); this is routing, not a
 * security boundary.
 */
export function ProtectedRoute({ allowedRoles }: { allowedRoles?: string[] }) {
  const { accessToken, claims, isLoading } = useAuth();

  if (isLoading) return <FullPageSpinner />;
  if (!accessToken || !claims) return <Navigate to="/login" replace />;
  const held = claims.roles?.length ? claims.roles : [claims.role];
  if (allowedRoles && !held.some((role) => allowedRoles.includes(role))) {
    return <Navigate to={shellPathForRole(claims.role)} replace />;
  }
  return <Outlet />;
}

export function RootRedirect() {
  const { accessToken, claims, isLoading, resumeAfterSignIn } = useAuth();
  const signedInUserId = accessToken ? claims?.user_id : undefined;
  let durableResume = resumeAfterSignIn;
  if (!durableResume && signedInUserId) {
    try {
      const stored = window.sessionStorage.getItem("citramac.resume_after_sign_in");
      if (stored) {
        const parsed = JSON.parse(stored) as ResumeAfterSignIn | null;
        if (
          parsed?.userId &&
          parsed.path?.startsWith("/") &&
          !parsed.path.startsWith("//")
        ) {
          durableResume = parsed;
        }
      }
    } catch {
      durableResume = null;
    }
  }

  if (isLoading) return <FullPageSpinner />;
  if (!accessToken || !claims) return <Navigate to="/login" replace />;
  const resumePath =
    durableResume && durableResume.userId === claims.user_id
      ? durableResume.path
      : null;
  return <Navigate to={resumePath ?? shellPathForRole(claims.role)} replace />;
}

export function ResumeAfterSignInCleanup() {
  const { accessToken, claims, clearResumeAfterSignIn } = useAuth();
  const location = useLocation();

  useEffect(() => {
    if (!accessToken || !claims) return;
    try {
      const stored = window.sessionStorage.getItem("citramac.resume_after_sign_in");
      if (!stored) return;
      const resume = JSON.parse(stored) as ResumeAfterSignIn | null;
      if (!resume?.userId || !resume.path) return;
      if (resume.userId !== claims.user_id) {
        clearResumeAfterSignIn();
        return;
      }
      const destination = new URL(resume.path, window.location.origin);
      if (destination.origin !== window.location.origin) {
        clearResumeAfterSignIn();
        return;
      }
      const currentPath = `${location.pathname}${location.search}${location.hash}`;
      const resumePath = `${destination.pathname}${destination.search}${destination.hash}`;
      if (currentPath === resumePath) clearResumeAfterSignIn();
    } catch {
      clearResumeAfterSignIn();
    }
  }, [accessToken, claims, location, clearResumeAfterSignIn]);

  return null;
}
