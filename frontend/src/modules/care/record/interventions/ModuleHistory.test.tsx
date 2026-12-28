import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { InterventionModule, InterventionRecord } from "../../../../lib/carePathwayApi";
import { ModuleHistory } from "./ModuleHistory";

const api = vi.hoisted(() => ({
  correct: vi.fn(),
  complete: vi.fn(),
  plan: { actions: [] as object[], note: "" },
}));
vi.mock("../../../../auth/useAuth", () => ({ useAuth: () => ({ accessToken: "t" }) }));
vi.mock("../../../../lib/carePathwayApi", async (original) => ({
  ...(await original<object>()),
  voidIntervention: api.correct,
  completeCareTask: api.complete,
}));
vi.mock("../useRecordData", () => ({
  useRecordData: () => ({ error: null, data: api.plan }),
}));
vi.mock("../../shared/useValueSets", () => ({
  useValueSets: () => ({ label: (_: string, code: string) => `label:${code}` }),
}));

const RECORD = {
  id: "r1",
  module: "medical_review",
  activity_title: "Medical review",
  performed_at: "2026-12-28T10:00:00Z",
  provider_name: "Dr A",
  intervention: "Medical review — Admission",
  note: "Chest clear",
  response: "",
  outcome: "Fit for care here. Physical cause: unlikely",
  next_action: "Routine observations",
  quantity: 1,
  voided_at: null,
  medical_review: {
    reason: "ADMISSION",
    physical_cause: "UNLIKELY",
    impression: "Well",
    outcome: "FIT",
    re_review_at: null,
  },
} as InterventionRecord;
const REVIEW = { code: "medical_review", name: "Medical Review" } as InterventionModule;
const OTHER = { code: "nutrition_fitness", name: "Nutrition & Fitness" } as InterventionModule;
const headings = () => screen.getAllByRole("columnheader").map((h) => h.textContent);

describe("ModuleHistory", () => {
  it("lists only what identifies a review, and opens the rest", () => {
    render(
      <ModuleHistory patientId="p1" module={REVIEW} records={[RECORD]} onCorrected={vi.fn()} />,
    );
    expect(headings()).toEqual(["Date", "Time", "Clinician", "Reason", "Outcome", "Open"]);
    expect(screen.getByRole("cell", { name: "Dr A" })).toBeInTheDocument();
    expect(screen.queryByText("Chest clear")).toBeNull();
    expect(screen.queryByText("Recorded in error?")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Open the record/ }));
    expect(screen.queryByRole("table")).toBeNull();
    for (const text of ["Chest clear", "Well", "Routine observations", "label:FIT"])
      expect(screen.getByText(text)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "All records" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("opens the record a link asked for", () => {
    render(
      <ModuleHistory
        patientId="p1"
        module={REVIEW}
        records={[RECORD]}
        focusRecordId="r1"
        onCorrected={vi.fn()}
      />,
    );
    expect(screen.getByText("Chest clear")).toBeInTheDocument();
  });

  it("shows another module's quantity, linked action and notes in the opened record", () => {
    const record = {
      ...RECORD,
      module: "nutrition_fitness",
      intervention: "Fitness programme",
      activity_title: "Weight plan",
      quantity: 3,
      medical_review: null,
    };
    render(
      <ModuleHistory patientId="p1" module={OTHER} records={[record]} onCorrected={vi.fn()} />,
    );
    expect(headings()).toEqual(["Date", "Time", "Clinician", "Intervention", "Open"]);
    fireEvent.click(screen.getByText("Fitness programme"));
    for (const text of ["3", "Weight plan", "Chest clear", "Routine observations"])
      expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("corrects a record from inside it, with a reason", async () => {
    api.correct.mockResolvedValue({});
    const onCorrected = vi.fn();
    render(
      <ModuleHistory
        patientId="p1"
        module={REVIEW}
        records={[RECORD]}
        focusRecordId="r1"
        onCorrected={onCorrected}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Recorded in error?" }));
    fireEvent.change(screen.getByLabelText("Reason for correction"), {
      target: { value: "Wrong client" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Mark as recorded in error" }));
    await waitFor(() => expect(onCorrected).toHaveBeenCalled());
    expect(api.correct).toHaveBeenCalledWith("t", "r1", "Wrong client");
  });

  it("offers no correction on a group session or a corrected record", () => {
    for (const change of [
      { module: "group_psychotherapy" },
      { voided_at: "2026-12-28T11:00:00Z" },
    ]) {
      const { unmount } = render(
        <ModuleHistory
          patientId="p1"
          module={REVIEW}
          records={[{ ...RECORD, ...change }]}
          focusRecordId="r1"
          onCorrected={vi.fn()}
        />,
      );
      expect(screen.queryByText("Recorded in error?")).toBeNull();
      unmount();
    }
  });

  it("shows how each planned action stands and marks a task done", async () => {
    api.complete.mockResolvedValue({});
    const row = { due_at: null, done: false, task: null };
    api.plan = {
      note: "Family informed",
      actions: [
        { ...row, id: "l1", text: "Test analyte", status: "Ordered" },
        { ...row, id: "t1", text: "Encourage fluids", status: "To do", task: "t1" },
      ],
    };
    render(
      <ModuleHistory
        patientId="p1"
        module={REVIEW}
        records={[RECORD]}
        focusRecordId="r1"
        onCorrected={vi.fn()}
      />,
    );
    expect(screen.getByText("Ordered")).toBeInTheDocument();
    expect(screen.getByText("Family informed")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button", { name: /^Mark done/ });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);
    await waitFor(() => expect(api.complete).toHaveBeenCalledWith("t", "t1"));
  });
});
