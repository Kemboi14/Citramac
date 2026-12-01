import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { MyWorkCharts } from "./MyWorkCharts";

vi.mock("../../auth/useAuth", () => ({ useAuth: () => ({ accessToken: "t" }) }));
vi.mock("../../lib/carePathwayApi", () => ({
  getMyTasks: vi.fn(() =>
    Promise.resolve({
      results: [
        {
          key: "a",
          category: "Care plan",
          text: "A",
          overdue: true,
          due_at: null,
          patient_id: "p1",
          patient: "Ann",
        },
        {
          key: "b",
          category: "Care plan",
          text: "B",
          overdue: false,
          due_at: null,
          patient_id: "p1",
          patient: "Ann",
        },
        {
          key: "c",
          category: "Medicines",
          text: "C",
          overdue: false,
          due_at: null,
          patient_id: "p2",
          patient: "Ben",
        },
      ],
    }),
  ),
}));
vi.mock("../../lib/caseloadApi", () => ({
  getCaseload: vi.fn(() =>
    Promise.resolve({
      results: [
        {
          id: "p1",
          name: "Ann Doe",
          citramac_number: "C-1",
          uhid_number: "",
          care_setting: "INPATIENT",
          ward: "Ward A",
          bed: "3",
          status: "",
          diagnosis: null,
          next_appointment: null,
          priority: "RED",
        },
        {
          id: "p2",
          name: "Ben Doe",
          citramac_number: "C-2",
          uhid_number: "",
          care_setting: "OUTPATIENT",
          ward: null,
          bed: null,
          status: "",
          diagnosis: null,
          next_appointment: null,
          priority: "",
        },
      ],
    }),
  ),
}));

describe("MyWorkCharts", () => {
  it("charts my own tasks and clients and lists my clients", async () => {
    render(
      <MemoryRouter>
        <MyWorkCharts interventions={{ assigned: 1, in_progress: 2, completed: 3 }} />
      </MemoryRouter>,
    );
    expect(await screen.findByText("(1 overdue)")).toBeInTheDocument();
    expect(screen.getByText("Medicines")).toBeInTheDocument();
    expect(screen.getByText("Inpatient · Ward A · 3")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the record of Ben Doe" })).toHaveAttribute(
      "href",
      "/clinical/clients/p2/snapshot",
    );
  });
});
