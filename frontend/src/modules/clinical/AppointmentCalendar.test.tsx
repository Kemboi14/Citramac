import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppointmentCalendar, dayKey } from "./AppointmentCalendar";

const now = new Date();
const at10 = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 10, 0);
const appt = (id: string, status: string) => ({
  id,
  patient: "p1",
  patient_name: id === "a1" ? "Peter Doe" : "Cancelled Client",
  branch: null,
  provider: null,
  provider_name: "Dr Mwangi",
  scheduled_for: at10.toISOString(),
  duration_minutes: 30,
  location: "",
  mode: "IN_PERSON",
  appointment_type: "Psychiatry review",
  status,
  notes: "",
  reminder_sent_at: null,
  messages: [],
  link: "/clinical/clients/p1/interventions?module=psychiatry",
});
const list = vi.fn(() =>
  Promise.resolve({
    count: 2,
    next: null,
    previous: null,
    results: [appt("a1", "SCHEDULED"), appt("a2", "CANCELLED")],
  }),
);
vi.mock("../../lib/appointmentsApi", () => ({ listAppointments: () => list() }));

describe("AppointmentCalendar", () => {
  it("shows today's appointments, leaves out cancelled ones, and books on the chosen day", async () => {
    const onBook = vi.fn();
    render(
      <MemoryRouter>
        <AppointmentCalendar
          accessToken="t"
          version={0}
          onBook={onBook}
          statusLabel={() => "Confirmed"}
        />
      </MemoryRouter>,
    );
    expect(await screen.findByText("Peter Doe")).toBeInTheDocument();
    expect(screen.queryByText("Cancelled Client")).not.toBeInTheDocument();
    expect(screen.getByText("1 appointment")).toBeInTheDocument();
    // Opening it goes to where its work is done, not the client's snapshot.
    expect(
      screen.getByRole("link", { name: "Open Psychiatry review for Peter Doe" }),
    ).toHaveAttribute("href", "/clinical/clients/p1/interventions?module=psychiatry");
    expect(screen.getByRole("button", { name: /today: 1 appointment$/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Book on this day" }));
    expect(onBook).toHaveBeenCalledWith(dayKey(now));
  });
});
