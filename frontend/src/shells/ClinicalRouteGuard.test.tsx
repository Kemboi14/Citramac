import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthContext, type AuthContextValue } from "../auth/authContextObject";
import { ClinicalRouteGuard } from "./ClinicalRouteGuard";
import { permissionsForClinicalRoute } from "./navConfig";

function authValue(
  permissions: string[],
  role_names: string[] = [],
  overrides: Partial<AuthContextValue> = {},
): AuthContextValue {
  return {
    accessToken: "token",
    claims: null,
    isLoading: false,
    login: async () => ({ requiresOtp: false }),
    loginVerifyOtp: async () => {},
    logout: () => {},
    avatarUrl: null,
    profile: {
      id: "staff-1",
      first_name: "Test",
      last_name: "Staff",
      email: "staff@example.test",
      phone: "",
      avatar: null,
      role_names,
      permissions,
      organization_id: "org-1",
      organization_name: "Test Facility",
      primary_branch: null,
      branches: [],
      all_branches: false,
      department_name: null,
      professional_profile: null,
    },
    profileLoading: false,
    profileLoadError: false,
    refreshProfile: async () => {},
    sessionEndedMessage: null,
    sessionEndedEmail: null,
    clearSessionEndedMessage: () => {},
    inactivityWarningSeconds: null,
    continueSession: () => {},
    resumeAfterSignIn: null,
    clearResumeAfterSignIn: () => {},
    ...overrides,
  };
}

function renderRoute(path: string, context: AuthContextValue) {
  return render(
    <AuthContext.Provider value={context}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route element={<ClinicalRouteGuard />}>
            <Route path="/clinical" element={<div>Clinical home</div>} />
            <Route path="/clinical/tasks" element={<div>My tasks</div>} />
            <Route path="/clinical/profile" element={<div>My profile</div>} />
            <Route path="/clinical/triage/:id" element={<div>Clinical feature</div>} />
            <Route
              path="/clinical/clients/:patientId/registration"
              element={<div>Registration details</div>}
            />
            <Route path="/clinical/pharmacy/stock" element={<div>Pharmacy stock</div>} />
            <Route path="/clinical/lims" element={<div>Laboratory</div>} />
          </Route>
          <Route path="*" element={<div>Not found</div>} />
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe("clinical route access", () => {
  it("uses the feature-specific permission for direct links", () => {
    expect(permissionsForClinicalRoute("/clinical/pharmacy/stock")).toEqual(["pharmacy.dispense"]);
    expect(permissionsForClinicalRoute("/clinical/reports/moh")).toEqual(["reports.moh.compile"]);
    expect(permissionsForClinicalRoute("/clinical/profile")).toBeNull();
    expect(permissionsForClinicalRoute("/clinical/unmapped-feature")).toBeUndefined();
  });

  it("does not render a clinical feature for a user without its permission", async () => {
    renderRoute("/clinical/triage/triage-1", authValue(["pharmacy.dispense"]));

    expect(await screen.findByText("Clinical home")).toBeInTheDocument();
    expect(screen.queryByText("Clinical feature")).not.toBeInTheDocument();
  });

  it("allows a pharmacist's direct link to pharmacy stock", () => {
    renderRoute("/clinical/pharmacy/stock", authValue(["pharmacy.dispense"]));

    expect(screen.getByText("Pharmacy stock")).toBeInTheDocument();
  });

  it("allows registry staff to open registration details without opening the clinical record", () => {
    renderRoute("/clinical/clients/client-1/registration", authValue(["records.registration"]));

    expect(screen.getByText("Registration details")).toBeInTheDocument();
  });

  it("allows a laboratory user through either laboratory permission", () => {
    renderRoute("/clinical/lims", authValue(["laboratory.results.validate"]));

    expect(screen.getByText("Laboratory")).toBeInTheDocument();
  });

  it("keeps explicitly shared pages available without a module permission", () => {
    renderRoute("/clinical/tasks", authValue([]));

    expect(screen.getByText("My tasks")).toBeInTheDocument();
  });

  it("does not render a protected page while the permission profile is loading", () => {
    renderRoute(
      "/clinical/pharmacy/stock",
      authValue([], [], { profile: null, profileLoading: true }),
    );

    expect(screen.getByText("Checking your access…")).toBeInTheDocument();
    expect(screen.queryByText("Pharmacy stock")).not.toBeInTheDocument();
  });

  it("fails closed while permissions cannot be verified and offers a retry", () => {
    const refreshProfile = vi.fn(async () => {});
    renderRoute(
      "/clinical/pharmacy/stock",
      authValue([], [], { profile: null, profileLoadError: true, refreshProfile }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refreshProfile).toHaveBeenCalledOnce();
    expect(screen.getByRole("alert")).toHaveTextContent("couldn't verify your access");
  });

  it("preserves the built-in Org Admin access override", () => {
    renderRoute("/clinical/triage/triage-1", authValue([], ["Org Admin"]));

    expect(screen.getByText("Clinical feature")).toBeInTheDocument();
  });
});
