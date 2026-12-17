import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { DashboardPage } from "./DashboardPage";

vi.mock("../../auth/useAuth", () => ({
  useAuth: () => ({ accessToken: "t", claims: { first_name: "Ann" }, profile: null }),
}));
vi.mock("./MyWorkCharts", () => ({ MyWorkCharts: () => null }));
vi.mock("../../lib/carePathwayApi", () => ({
  getMyTasks: vi.fn(() => Promise.resolve({ results: [] })),
  getCareDashboard: vi.fn(() =>
    Promise.resolve({
      mine: {
        clients: 2,
        appointments_today: [],
        red_orange: [],
      },
      recent_activity: [],
      triage_arrivals: [],
      todays_appointments: [],
      generated_at: "2026-12-01T10:00:00Z",
    }),
  ),
}));

describe("DashboardPage", () => {
  it("shows each metric label before its figure", async () => {
    render(
      <MemoryRouter initialEntries={["/clinical"]}>
        <Routes>
          <Route path="/clinical" element={<DashboardPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const clientsCard = await screen.findByRole("link", { name: "My clients: open the list" });
    const cardText = clientsCard.textContent ?? "";
    expect(cardText.indexOf("My clients")).toBeLessThan(cardText.indexOf("2"));
  });

  it.each(["My tasks", "Decisions waiting on me"])(
    "the %s card opens the task page",
    async (label) => {
      render(
        <MemoryRouter initialEntries={["/clinical"]}>
          <Routes>
            <Route path="/clinical" element={<DashboardPage />} />
            <Route path="/clinical/tasks" element={<p>TASK PAGE</p>} />
          </Routes>
        </MemoryRouter>,
      );
      fireEvent.click(await screen.findByRole("link", { name: `${label}: open the list` }));
      expect(await screen.findByText("TASK PAGE")).toBeInTheDocument();
    },
  );
});
