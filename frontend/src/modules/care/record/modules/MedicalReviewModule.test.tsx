import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { InterventionModule } from "../../../../lib/carePathwayApi";
import { MedicalReviewModule } from "./MedicalReviewModule";

const state = vi.hoisted(() => ({ canSign: true, nurse: true, sign: vi.fn() }));
vi.mock("../../../../lib/limsApi", async (original) => ({
  ...(await original<object>()),
  searchLoinc: vi.fn().mockResolvedValue([
    { code: "2345-7", description: "Glucose [Mass/volume] in Serum or Plasma" },
    { code: "58410-2", description: "CBC panel" },
  ]),
}));
vi.mock("../../../../auth/useAuth", () => ({ useAuth: () => ({ accessToken: "t" }) }));
vi.mock("../../../../lib/carePathwayApi", async (original) => ({
  ...(await original<object>()),
  signMedicalReview: state.sign,
}));
vi.mock("../useRecordData", () => ({
  useRecordData: () => ({
    error: null,
    data: {
      can_sign: state.canSign,
      staff: [
        { id: "n1", name: "Nurse A", nurse: state.nurse },
        { id: "d1", name: "Doctor B", nurse: false },
      ],
      diagnoses: [],
      vitals: null,
      allergies: [],
      medicines: [],
      labs: { results: [], pending: [] },
      reported_medicines: [],
      intake: { signed_at: null, history: [] },
    },
  }),
}));
vi.mock("./PrescribingModule", () => ({ PrescribingModule: () => <p>Medication orders</p> }));
vi.mock("../../shared/useValueSets", () => ({
  useValueSets: () => ({
    ready: true,
    error: null,
    label: (_: string, code: string) => code,
    options: (id: string) =>
      new Map([
        ["medical-review-reason", [{ code: "INJURY", display: "Injury" }]],
        ["medical-review-physical-cause", [{ code: "LIKELY", display: "Likely" }]],
        [
          "medical-review-outcome",
          [
            { code: "FIT_FOR_CARE_HERE", display: "Fit for care here" },
            { code: "TREAT_AND_RE_REVIEW", display: "Treat and re-review" },
            { code: "TRANSFER", display: "Transfer" },
          ],
        ],
      ]).get(id) ?? [],
  }),
}));

const MODULE = { code: "medical_review", billable: false, rate: null } as InterventionModule;
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

const pick = (option: string) => fireEvent.click(screen.getByRole("radio", { name: option }));

const add = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const signButton = () => screen.getByRole("button", { name: "Sign medical review" });
function start(onRecorded = vi.fn()) {
  render(<MedicalReviewModule patientId="p1" module={MODULE} onRecorded={onRecorded} />);
  for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked();
  pick("Injury");
  type("Symptoms and examination", "Wrist swollen, tender");
  pick("Likely");
  return onRecorded;
}

describe("MedicalReviewModule", () => {
  beforeEach(() => {
    state.canSign = true;
    state.nurse = true;
    state.sign.mockReset().mockResolvedValue({});
  });

  it("shows the record but no form to someone who cannot sign", () => {
    state.canSign = false;
    render(<MedicalReviewModule patientId="p1" module={MODULE} onRecorded={vi.fn()} />);
    expect(screen.getByText(/Only a prescriber can sign/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign medical review" })).toBeNull();
  });

  it("signs a fit-for-care review with no further action", async () => {
    const onRecorded = start();
    pick("Fit for care here");
    fireEvent.click(signButton());
    await waitFor(() => expect(onRecorded).toHaveBeenCalled());
    expect(state.sign.mock.calls[0][2]).toMatchObject({
      outcome: "FIT_FOR_CARE_HERE",
      re_review_at: null,
      plan: { actions: [], note: "", transfer: null },
    });
  });

  it("asks when to re-review and what is done meanwhile", () => {
    start();
    pick("Treat and re-review");
    type("Re-review due", "2027-01-02T10:00");
    expect(signButton()).toBeDisabled();
    type("Note (optional)", "Splint and elevate");
    expect(signButton()).toBeEnabled();
  });

  it("gives nursing work to a nurse, and a written action to anyone", async () => {
    start();
    pick("Fit for care here");
    add("Nursing instruction");
    expect(signButton()).toBeDisabled();
    expect(screen.queryByRole("option", { name: "Doctor B" })).toBeNull();
    type("What is to be done", "Encourage fluids");
    type("Nurse", "n1");
    type("When", "2027-01-02T10:00");
    // Not part of the plan until it is saved, so signing waits.
    expect(signButton()).toBeDisabled();
    add("Save to plan");
    expect(screen.getByRole("list", { name: "Plan" })).toHaveTextContent(
      /Nursing instruction.*Encourage fluids · Nurse A · by/,
    );
    expect(signButton()).toBeEnabled();
    add("Remove Nursing instruction");
    add("Write your own");
    type("What is to be done", "Call the family");
    type("Who does it", "d1");
    type("When", "2027-01-02T12:00");
    add("Save to plan");
    fireEvent.click(signButton());
    await waitFor(() => expect(state.sign).toHaveBeenCalled());
    expect(state.sign.mock.calls[0][2].plan.actions).toEqual([
      { kind: "OTHER", text: "Call the family", assignee: "d1", due_at: "2027-01-02T12:00" },
    ]);
  });

  it("opens one action at a time, and lists it in one line once saved", async () => {
    start();
    pick("Fit for care here");
    add("Order lab tests");
    fireEvent.click(await screen.findByRole("button", { name: "Glucose in Serum or Plasma" }));
    // Moving on saves a complete action; an empty one is simply replaced.
    add("Write your own");
    expect(screen.queryByRole("group", { name: "Tests" })).toBeNull();
    expect(screen.getByRole("list", { name: "Plan" })).toHaveTextContent("Glucose");
    // A half-written one is not lost to a stray tap.
    type("What is to be done", "Call the family");
    expect(screen.getByRole("button", { name: "Request psychiatric review" })).toBeDisabled();
    add("Close Write your own");
    expect(screen.queryByRole("button", { name: "Order lab tests" })).toBeNull();

    // Closing a change leaves the saved action as it was.
    add("Change Order lab tests");
    fireEvent.click(await screen.findByRole("button", { name: "CBC panel" }));
    add("Close Order lab tests");
    fireEvent.click(signButton());
    await waitFor(() => expect(state.sign).toHaveBeenCalled());
    expect(state.sign.mock.calls[0][2].plan.actions).toEqual([
      { kind: "LAB_TESTS", codes: ["2345-7"], priority: "routine" },
    ]);
  });

  it("does not offer nursing tasks where there is no nurse", () => {
    state.nurse = false;
    start();
    expect(screen.queryByRole("button", { name: "Repeat vital signs" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Nursing instruction" })).toBeNull();
    expect(screen.getByRole("button", { name: "Write your own" })).toBeInTheDocument();
  });

  it("asks where, why and how urgently for a transfer", () => {
    start();
    pick("Transfer");
    type("Where to", "Referral hospital");
    type("Why", "Needs surgery");
    expect(signButton()).toBeDisabled();
    pick("Urgent");
    expect(signButton()).toBeEnabled();
  });

  it("opens the medication orders in place, and Enter never signs", () => {
    start();
    pick("Fit for care here");
    add("Prescribe or change a medicine");
    expect(screen.getByText("Medication orders")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByLabelText("Impression (optional)"), { key: "Enter" });
    expect(state.sign).not.toHaveBeenCalled();
    expect(document.querySelector("form")).toBeNull();
  });

  it("keeps what was written when signing fails", async () => {
    state.sign.mockRejectedValue(new Error("offline"));
    start();
    pick("Fit for care here");
    type("Note (optional)", "Splint and elevate");
    fireEvent.click(signButton());
    expect(await screen.findByText("Couldn't sign this medical review.")).toBeInTheDocument();
    expect(screen.getByLabelText("Note (optional)")).toHaveValue("Splint and elevate");
  });
});
