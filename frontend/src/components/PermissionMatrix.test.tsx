import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Permission } from "../lib/governanceApi";
import { PermissionChangeDialog, PermissionMatrix } from "./PermissionMatrix";

afterEach(cleanup);

describe("PermissionChangeDialog", () => {
  it("keeps the confirmation actions available when the permission list is long", () => {
    const permissions: Permission[] = Array.from({ length: 24 }, (_, index) => ({
      id: index + 1,
      codename: `permission_${index + 1}`,
      label: `Permission ${index + 1}`,
      description: `Description for permission ${index + 1}`,
      module: "test",
      module_label: "Test permissions",
      scope: "ORG",
    }));

    render(
      <PermissionChangeDialog
        open
        roleName="Clinical staff"
        userCount={0}
        permissions={permissions}
        before={new Set()}
        after={new Set(permissions.map((permission) => permission.id))}
        busy={false}
        error={null}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );

    const dialog = screen.getByRole("alertdialog");
    const scrollableContent = dialog.querySelector(".min-h-0.overflow-y-auto");

    expect(dialog).toHaveClass("max-h-[calc(100dvh_-_3rem)]");
    expect(scrollableContent).toHaveTextContent("Permission 24");
    expect(dialog.querySelector(".shrink-0.border-t")).toContainElement(
      screen.getByRole("button", { name: "Yes, save changes" }),
    );
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });
});

describe("PermissionMatrix", () => {
  it("lets users search permissions and reveal descriptions only when needed", () => {
    const permissions: Permission[] = [
      {
        id: 1,
        codename: "clinical.care.record",
        label: "Record clinical care",
        description: "Record and sign clinical notes.",
        module: "clinical",
        module_label: "Clinical care",
        scope: "ORG",
      },
      {
        id: 2,
        codename: "finance.manage",
        label: "Manage billing",
        description: "Manage invoices and payments.",
        module: "billing",
        module_label: "Billing",
        scope: "ORG",
      },
    ];

    render(
      <PermissionMatrix permissions={permissions} selected={new Set([1])} onToggle={vi.fn()} />,
    );

    expect(screen.getByText("Record clinical care")).toBeInTheDocument();
    expect(screen.queryByText("Record and sign clinical notes.")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(screen.getByText("Record and sign clinical notes.")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: "Search permissions" }), {
      target: { value: "finance.manage" },
    });
    expect(screen.getByText("1 of 2 permissions match")).toBeInTheDocument();
    expect(screen.getByText("Manage billing")).toBeInTheDocument();
    expect(screen.queryByText("Record clinical care")).not.toBeInTheDocument();
  });
});
