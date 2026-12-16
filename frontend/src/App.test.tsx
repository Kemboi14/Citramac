import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import App from "./App";
import { AuthProvider } from "./auth/AuthContext";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("App routing", () => {
  beforeEach(() => {
    // AuthProvider always tries a silent refresh on mount — no cookie in
    // tests, so it always fails, which is exactly the "logged out" case.
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        text: async () => JSON.stringify({ error: { code: "MISSING_REFRESH_TOKEN", message: "" } }),
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("redirects an unauthenticated visitor at / to the login page", async () => {
    renderAt("/");
    await waitFor(() => expect(screen.getByText("Welcome to CITRAMAC")).toBeInTheDocument());
  });

  it("redirects an unauthenticated visitor hitting a protected shell to login", async () => {
    renderAt("/super-admin/organizations");
    await waitFor(() => expect(screen.getByText("Welcome to CITRAMAC")).toBeInTheDocument());
  });

  it("does not log out when a page-load refresh has a temporary network failure", async () => {
    const payload = btoa(
      JSON.stringify({
        user_id: "user-1",
        organization_id: "org-1",
        branch_ids: [],
        role: "Clinical",
        roles: ["Clinical"],
        email: "doctor@example.test",
        first_name: "Doctor",
        last_name: "User",
        exp: Math.floor(Date.now() / 1000) + 3600,
        iat: Math.floor(Date.now() / 1000),
      }),
    );
    const access = `header.${payload}.signature`;
    let refreshCalls = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.toString().includes("/auth/refresh/")) {
          refreshCalls += 1;
          if (refreshCalls === 1) return Promise.reject(new TypeError("Failed to fetch"));
          return Promise.resolve({
            ok: true,
            status: 200,
            text: async () => JSON.stringify({ access }),
          });
        }
        return Promise.resolve({
          ok: false,
          status: 404,
          text: async () => JSON.stringify({ error: { code: "NOT_FOUND", message: "" } }),
        });
      }),
    );

    renderAt("/");
    await waitFor(() => expect(refreshCalls).toBe(2), { timeout: 2500 });
    expect(screen.queryByText("Welcome to CITRAMAC")).not.toBeInTheDocument();
  });

  it("renders the activation flow's first step given an activation token", async () => {
    renderAt("/activate?token=abc123");
    await waitFor(() => expect(screen.getByText("Welcome to CITRAMAC")).toBeInTheDocument());
  });

  it("routes a platform-staff email straight to sign-in from the normal /login flow", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.toString().includes("/auth/tenant-discovery/")) {
          return Promise.resolve({
            ok: true,
            status: 200,
            text: async () => JSON.stringify({ tenant: null }),
          });
        }
        return Promise.resolve({
          ok: false,
          status: 401,
          text: async () =>
            JSON.stringify({ error: { code: "MISSING_REFRESH_TOKEN", message: "" } }),
        });
      }),
    );

    renderAt("/login");
    await waitFor(() => expect(screen.getByText("Welcome to CITRAMAC")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("Email Address"), {
      target: { value: "root@platform.test" },
    });
    fireEvent.click(screen.getByText("Continue"));

    await waitFor(() => expect(screen.getByText("Sign in to CITRAMAC")).toBeInTheDocument());
    expect(screen.queryByText("Welcome to CITRAMAC")).not.toBeInTheDocument();
  });
});
