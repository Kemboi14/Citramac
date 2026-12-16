import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { ResumeAfterSignInCleanup, RootRedirect } from "./ProtectedRoute";

const RESUME_KEY = "citramac.resume_after_sign_in";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe("RootRedirect", () => {
  it("restores the saved page after the same user signs in and clears it after arrival", async () => {
    sessionStorage.setItem(
      RESUME_KEY,
      JSON.stringify({
        userId: "user-1",
        path: "/super-admin/security-policies?tab=baseline",
      }),
    );
    const payload = btoa(
      JSON.stringify({
        user_id: "user-1",
        organization_id: null,
        branch_ids: [],
        role: "SUPER_ADMIN",
        roles: ["SUPER_ADMIN"],
        email: "admin@example.test",
        first_name: "Admin",
        last_name: "User",
        session_timeout_minutes: 1,
        exp: Math.floor(Date.now() / 1000) + 3600,
        iat: Math.floor(Date.now() / 1000),
      }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ access: `header.${payload}.signature` }),
      }),
    );

    render(
      <MemoryRouter initialEntries={["/"]}>
        <AuthProvider>
          <ResumeAfterSignInCleanup />
          <Routes>
            <Route path="/" element={<RootRedirect />} />
            <Route
              path="/super-admin/security-policies"
              element={<div>Restored security policies</div>}
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Restored security policies")).toBeInTheDocument();
    await waitFor(() => expect(sessionStorage.getItem(RESUME_KEY)).toBeNull());
  });

  it("does not restore another user's saved page", async () => {
    sessionStorage.setItem(
      RESUME_KEY,
      JSON.stringify({
        userId: "previous-user",
        path: "/super-admin/security-policies",
      }),
    );
    const payload = btoa(
      JSON.stringify({
        user_id: "new-user",
        organization_id: null,
        branch_ids: [],
        role: "SUPER_ADMIN",
        roles: ["SUPER_ADMIN"],
        email: "other-admin@example.test",
        first_name: "Other",
        last_name: "Admin",
        session_timeout_minutes: 1,
        exp: Math.floor(Date.now() / 1000) + 3600,
        iat: Math.floor(Date.now() / 1000),
      }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ access: `header.${payload}.signature` }),
      }),
    );

    render(
      <MemoryRouter initialEntries={["/"]}>
        <AuthProvider>
          <ResumeAfterSignInCleanup />
          <Routes>
            <Route path="/" element={<RootRedirect />} />
            <Route path="/super-admin" element={<div>New user dashboard</div>} />
            <Route
              path="/super-admin/security-policies"
              element={<div>Previous user page</div>}
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("New user dashboard")).toBeInTheDocument();
    expect(screen.queryByText("Previous user page")).not.toBeInTheDocument();
    await waitFor(() => expect(sessionStorage.getItem(RESUME_KEY)).toBeNull());
  });
});
