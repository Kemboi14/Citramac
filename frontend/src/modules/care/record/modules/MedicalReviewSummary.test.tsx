import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MedicalReviewSummary as Summary } from "../../../../lib/carePathwayApi";
import { MedicalReviewSummary, MedicalReviewWarnings } from "./MedicalReviewSummary";

const NOW = new Date("2026-12-28T12:00:00Z").getTime();
const EMPTY: Summary = {
  can_sign: true,
  staff: [],
  diagnoses: [],
  vitals: null,
  allergies: [],
  medicines: [],
  labs: { results: [], pending: [] },
  reported_medicines: [],
  intake: { signed_at: null, history: [] },
};

const open = (name: RegExp) => fireEvent.click(screen.getByRole("button", { name }));

describe("MedicalReviewSummary", () => {
  it("shows no table until one is asked for, and names what is empty", () => {
    render(<MedicalReviewSummary data={EMPTY} />);
    expect(screen.queryByRole("table")).toBeNull();
    open(/Laboratory/);
    expect(screen.getByText("Nothing recorded under laboratory.")).toBeInTheDocument();
  });

  it("marks a held medicine, a critical result and a test still awaited", () => {
    const at = "2026-12-20T08:00:00Z";
    const data: Summary = {
      ...EMPTY,
      medicines: [
        {
          id: "m1",
          drug: "Testamine",
          dose: "5 mg",
          route: "",
          frequency: "",
          duration: "",
          status: "on-hold",
          prescribed_by: "Dr A",
          prescribed_at: at,
        },
      ],
      labs: {
        results: [
          {
            id: "r1",
            name: "Test analyte",
            value: "9",
            unit: "",
            reference_range: "1-5",
            abnormal: true,
            critical: true,
            recorded_at: at,
            needs_acknowledging: true,
            correction_pending: false,
          },
        ],
        pending: [{ id: "o1", name: "Second analyte", status: "Ordered", ordered_at: at }],
      },
    };
    render(<MedicalReviewSummary data={data} />);
    open(/Medicines/);
    expect(screen.getByText("On hold")).toBeInTheDocument();
    open(/Laboratory/);
    expect(screen.queryByText("On hold")).toBeNull();
    expect(screen.getByText("Critical")).toBeInTheDocument();
    expect(screen.getByText(/Not yet acknowledged/)).toBeInTheDocument();
    const row = screen.getByRole("cell", { name: "Second analyte" }).closest("tr");
    expect(row).toHaveTextContent("Awaiting result");
  });

  it("dates the vital signs and shows their score", () => {
    const vitals = {
      id: "v1",
      recorded_at: "2026-11-18T12:00:00Z",
      heart_rate: 130,
      ews: { label: "EWS 7", response: { tone: "bad", text: "review now" } },
    } as Summary["vitals"];
    render(<MedicalReviewSummary data={{ ...EMPTY, vitals }} />);
    open(/Vital signs/);
    expect(screen.getByRole("cell", { name: /^2026-11-18/ })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "130" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "EWS 7" })).toBeInTheDocument();
  });

  it("warns about a raised score only while the readings are recent", () => {
    const vitals = (recorded_at: string, tone: string) =>
      ({
        recorded_at,
        ews: { label: "EWS 7", response: { tone, text: "review now" } },
      }) as Summary["vitals"];
    const show = (v: Summary["vitals"]) => (
      <MedicalReviewWarnings data={{ ...EMPTY, vitals: v }} now={NOW} />
    );
    const { container, rerender } = render(show(null));
    expect(container).toBeEmptyDOMElement();
    rerender(show(vitals("2026-11-18T12:00:00Z", "bad")));
    expect(container).toBeEmptyDOMElement();
    rerender(show(vitals("2026-12-28T09:00:00Z", "bad")));
    expect(screen.getByText("EWS 7 — review now")).toBeInTheDocument();
    rerender(show(vitals("2026-12-28T09:00:00Z", "ok")));
    expect(container).toBeEmptyDOMElement();
  });

  it("lists each diagnosis with its date, type, name, certainty and status", () => {
    const diagnoses = [
      {
        id: "d1",
        noted_at: "2026-10-09T12:00:00Z",
        primary: true,
        certainty: "Confirmed",
        code: "T1",
        name: "Test condition",
        status: "Active",
      },
    ];
    render(<MedicalReviewSummary data={{ ...EMPTY, diagnoses }} />);
    open(/Diagnoses/);
    const cells = screen.getAllByRole("cell").map((cell) => cell.textContent);
    expect(cells).toEqual(["2026-10-09", "Primary", "T1 Test condition", "Confirmed", "Active"]);
  });
});
