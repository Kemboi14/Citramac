import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { InterventionContext, InterventionModule } from "../../../../lib/carePathwayApi";
import { InterventionDrawer } from "./InterventionDrawer";

const api = vi.hoisted(() => ({
  getObservationConfig: vi.fn(),
  getObservation: vi.fn(),
  setObservationLevel: vi.fn(),
  addObservationEntry: vi.fn(),
  listRestrictive: vi.fn(),
  recordRestrictive: vi.fn(),
  getPrescribing: vi.fn(),
  checkPrescribing: vi.fn(),
}));
const searchDrugIndex = vi.hoisted(() => vi.fn());
vi.mock("../../../../auth/useAuth", () => ({ useAuth: () => ({ accessToken: "t" }) }));
vi.mock("../../../../lib/carePathwayApi", async (original) => ({
  ...(await original<object>()),
  ...api,
}));
vi.mock("../../../../lib/pharmacyApi", async (original) => ({
  ...(await original<object>()),
  searchDrugIndex,
}));
vi.mock("../modules/SafetyPlanModule", () => ({ SafetyPlanModule: () => <p>Plan</p> }));
vi.mock("../../shared/useValueSets", () => ({
  useValueSets: () => ({
    error: null,
    label: (_: string, code: string) => code,
    options: (id: string) =>
      new Map([
        ["medication-route", [{ code: "PO", display: "Oral" }]],
        ["medication-order-type", [{ code: "PRESCRIPTION", display: "Prescription" }]],
      ]).get(id) ?? [],
  }),
}));

const context: InterventionContext = {
  client: "",
  diagnoses: ["Depression"],
  allergies: "Penicillin",
  risk: "",
  risk_change_72h: "",
  alerts: [],
  medicines: [],
  goals: [],
} as InterventionContext;

const open = (code: string, name: string, changes: Partial<InterventionModule> = {}) =>
  render(
    <MemoryRouter>
      <InterventionDrawer
        patientId="p1"
        clientName="A"
        module={
          {
            code,
            name,
            recommended: true,
            delivered: 1,
            unit: "review",
            rate: null,
            billing_service: "",
            preauth: true,
            note: "",
            options: [],
            linked_actions: [],
            history_modules: [],
            ...changes,
          } as unknown as InterventionModule
        }
        actions={[]}
        context={context}
        records={[]}
        onClose={vi.fn()}
        onRecorded={vi.fn()}
        onCorrected={vi.fn()}
      />
    </MemoryRouter>,
  );
const pick = (group: string, option: string) =>
  fireEvent.click(
    within(screen.getByRole("group", { name: group })).getByRole("radio", { name: option }),
  );

describe("InterventionDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    const level = { code: "GENERAL_HOURLY", display: "General (hourly)", interval_minutes: 60 };
    api.getObservationConfig.mockResolvedValue({
      approval: "approved",
      levels: [level],
      locations: ["Quiet room"],
      engagement: ["Withdrawn"],
      max_continuous_minutes: 120,
    });
    const state = { level, entries: [], latest_vitals: null, observer: null };
    api.getObservation.mockResolvedValue(state);
    api.setObservationLevel.mockResolvedValue(state);
    api.addObservationEntry.mockResolvedValue(state);
  });

  it("heads a module with plain text, and keeps the pre-auth warning", async () => {
    open("observation_safety", "Observation & Safety");
    expect(await screen.findByText(/Recommended · 1 review delivered/)).toBeInTheDocument();
    expect(screen.getByText("Pre-auth required")).toBeInTheDocument();
    // The record's context is one line until it is opened.
    expect(screen.getByText("Clinical context").closest("details")).not.toHaveAttribute("open");
  });

  it("records an observation entry from one-tap choices", async () => {
    open("observation_safety", "Observation & Safety");
    await screen.findByRole("group", { name: "Location" });
    const sign = screen.getByRole("button", { name: "Sign observation entry" });
    pick("Location", "Quiet room");
    pick("Engagement", "Withdrawn");
    expect(sign).toBeDisabled();
    fireEvent.change(screen.getByLabelText("What you observed"), { target: { value: "Calm" } });
    fireEvent.click(sign);
    await waitFor(() =>
      expect(api.addObservationEntry).toHaveBeenCalledWith("t", "p1", {
        location: "Quiet room",
        engagement: "Withdrawn",
        note: "Calm",
      }),
    );
  });

  it("records a restrictive episode with nothing chosen beforehand", async () => {
    api.listRestrictive.mockResolvedValue({
      results: [],
      de_escalation_options: ["Verbal"],
      authorisers: [{ id: "u1", name: "Dr B", senior: true }],
    });
    api.recordRestrictive.mockResolvedValue({
      id: "r1",
      kind_display: "Seclusion",
      de_escalation: [],
      checks: [],
      start_at: "2026-12-28T08:00:00Z",
    });
    open("restrictive_practice", "Restrictive Practice");
    fireEvent.click(await screen.findByRole("checkbox", { name: "Verbal" }));
    fireEvent.change(screen.getByLabelText("Authorised by"), { target: { value: "u1" } });
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "2026-12-28T08:00" } });
    const record = screen.getByRole("button", { name: "Record episode" });
    pick("Intervention", "Seclusion");
    expect(record).toBeDisabled();
    pick("Injury check (client and staff)", "No injury");
    fireEvent.click(record);
    await waitFor(() => expect(api.recordRestrictive).toHaveBeenCalled());
    expect(api.recordRestrictive.mock.calls[0][2]).toMatchObject({
      kind: "SECLUSION",
      injury_check: "NONE",
      client_debrief: "PENDING",
      authorised_by: "u1",
    });
  });

  it("checks an order built from choices and the list of medicines found", async () => {
    api.getPrescribing.mockResolvedValue({
      allergy_status: "NONE",
      allergy_text: "No known allergies",
      locked: false,
      is_senior: true,
      frequencies: ["Once daily"],
      interval_frequencies: [],
      controlled_drugs: [],
      max_course_days: 365,
      dose_units: [{ code: "mg", display: "mg" }],
      prescribers: [],
      orders: [],
    });
    api.checkPrescribing.mockResolvedValue({ blocking: [], warnings: [], not_checked: [] });
    searchDrugIndex.mockResolvedValue([
      { code: "D1", label: "Sertraline 50 mg", generic_name: "Sertraline", kind: "PRODUCT" },
    ]);
    open("psychiatry", "Psychiatry");
    fireEvent.change(await screen.findByLabelText("Search medicine"), {
      target: { value: "sert" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(await screen.findByRole("button", { name: /Sertraline 50 mg/ }));
    fireEvent.change(screen.getByLabelText("Dose amount"), { target: { value: "50" } });
    pick("Route", "Oral");
    const check = screen.getByRole("button", { name: "Check order" });
    expect(check).toBeDisabled();
    pick("Frequency", "Once daily");
    fireEvent.click(check);
    await waitFor(() =>
      expect(api.checkPrescribing).toHaveBeenCalledWith("t", "p1", "Sertraline 50 mg", "D1"),
    );
    expect(await screen.findByRole("button", { name: "Place order" })).toBeEnabled();
  });
});
