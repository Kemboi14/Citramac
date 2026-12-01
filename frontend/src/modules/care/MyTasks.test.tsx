import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { MyTasks } from "./MyTasks";

vi.mock("../../auth/useAuth", () => ({
  useAuth: () => ({ accessToken: "test-token" }),
}));

const TASKS = Array.from({ length: 23 }, (_, i) => ({
  key: `task-${i}`,
  category: "Care plan",
  text: `Task number ${i + 1}`,
  overdue: i < 3,
  due_at: null,
  patient_id: `patient-${i}`,
  patient: `Client ${i + 1}`,
}));

vi.mock("../../lib/carePathwayApi", () => ({
  getMyTasks: vi.fn(() => Promise.resolve({ results: TASKS })),
}));

function renderTasks() {
  return render(
    <MemoryRouter>
      <MyTasks />
    </MemoryRouter>,
  );
}

describe("MyTasks", () => {
  it("shows the tasks straight away, with the count", async () => {
    renderTasks();
    expect(await screen.findByText("Task number 1")).toBeInTheDocument();
    expect(screen.getByText("3 overdue")).toBeInTheDocument();
  });

  it("filters by tab and opens the task's own screen", async () => {
    renderTasks();
    await screen.findByText("Task number 1");
    expect(screen.getByRole("link", { name: "Open: Task number 1 for Client 1" })).toHaveAttribute(
      "href",
      "/clinical/clients/patient-0/snapshot",
    );
    fireEvent.click(screen.getByRole("tab", { name: /Overdue/ }));
    expect(screen.getByText("Task number 3")).toBeInTheDocument();
    expect(screen.queryByText("Task number 4")).not.toBeInTheDocument();
  });

  it("shows ten tasks a page with previous and next", async () => {
    renderTasks();
    await screen.findByText("Task number 1");

    expect(screen.getByText("1–10 / 23")).toBeInTheDocument();
    expect(screen.getByText("Task number 10")).toBeInTheDocument();
    expect(screen.queryByText("Task number 11")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("11–20 / 23")).toBeInTheDocument();
    expect(screen.getByText("Task number 11")).toBeInTheDocument();
    expect(screen.queryByText("Task number 1")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("21–23 / 23")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });
});
