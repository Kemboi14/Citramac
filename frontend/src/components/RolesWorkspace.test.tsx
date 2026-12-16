import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Permission, Role } from "../lib/governanceApi";
import { RolesWorkspace } from "./RolesWorkspace";

const mocks = vi.hoisted(() => ({
  listPermissions: vi.fn(),
  listRoleMembers: vi.fn(),
  listRoles: vi.fn(),
}));

vi.mock("../auth/useAuth", () => ({
  useAuth: () => ({ accessToken: "test-token" }),
}));

vi.mock("../lib/governanceApi", () => ({
  createRole: vi.fn(),
  listPermissions: mocks.listPermissions,
  listRoleMembers: mocks.listRoleMembers,
  listRoles: mocks.listRoles,
  reactivateRole: vi.fn(),
  retireRole: vi.fn(),
  updateRole: vi.fn(),
}));

afterEach(cleanup);

beforeEach(() => {
  vi.clearAllMocks();
  const role: Role = {
    id: 1,
    name: "Cashier/Billing Clerk",
    organization: "org-1",
    organization_name: "Test organisation",
    scope: "ORG_TEMPLATE",
    system_key: "cashier",
    kind: "standard",
    is_locked: false,
    is_active: true,
    description: "Manages billing work.",
    permissions: [1],
    user_count: 1,
  };
  const permission: Permission = {
    id: 1,
    codename: "finance.manage",
    label: "Manage billing",
    description: "Manage invoices and payments.",
    module: "billing",
    module_label: "Billing",
    scope: "ORG",
  };
  mocks.listRoles.mockResolvedValue([role]);
  mocks.listPermissions.mockResolvedValue([permission]);
  mocks.listRoleMembers.mockResolvedValue([]);
});

describe("RolesWorkspace", () => {
  it("waits for the user to select a role before showing its permissions", async () => {
    render(<RolesWorkspace mode="organisation" />);

    const roleButton = await screen.findByRole("button", { name: /Cashier\/Billing Clerk/ });

    expect(roleButton).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("heading", { name: "Select a role" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Choose a role from the list to see or assign its permissions and review who holds it.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Manage billing")).not.toBeInTheDocument();
    expect(mocks.listRoleMembers).not.toHaveBeenCalled();

    fireEvent.click(roleButton);

    expect(await screen.findByText("Manage billing")).toBeInTheDocument();
    expect(mocks.listRoleMembers).toHaveBeenCalledWith("test-token", 1);

    fireEvent.click(screen.getByRole("checkbox", { name: "Manage billing" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Discard" })).toBeInTheDocument();
  });
});
