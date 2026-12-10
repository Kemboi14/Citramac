import { describe, expect, it } from "vitest";
import { CLINICAL_NAV, firstAllowedPath, navForPermissions } from "./navConfig";

const labels = (held: string[] | undefined, orgAdmin = false) =>
  navForPermissions(CLINICAL_NAV, held, orgAdmin).flatMap((group) =>
    group.items.flatMap((item) => [item.label, ...(item.children ?? []).map((c) => c.label)]),
  );

describe("clinical nav by permission", () => {
  it("shows only Group Psychotherapy to clinicians without the deliver permission", () => {
    const psy = navForPermissions(CLINICAL_NAV, ["clinical.care.record"])
      .flatMap((group) => group.items)
      .find((item) => item.label === "Psychotherapy");
    expect(psy?.children?.map((child) => child.label)).toEqual(["Group Psychotherapy"]);
  });

  it("shows Psychotherapy and its three modules to clinicians who deliver it", () => {
    const nav = navForPermissions(CLINICAL_NAV, [
      "clinical.care.record",
      "clinical.psychotherapy.deliver",
    ]);
    const psy = nav.flatMap((group) => group.items).find((item) => item.label === "Psychotherapy");
    expect(psy?.children?.map((child) => child.label)).toEqual([
      "Individual Psychotherapy",
      "Family Psychotherapy",
      "Group Psychotherapy",
    ]);
  });

  it("shows a Pharmacist the pharmacy only, and lands them there", () => {
    const held = ["pharmacy.dispense"];
    expect(labels(held)).toEqual([
      "Pharmacy & medication",
      "Medication orders & review",
      "Ward stock requests",
      "Stock & receiving",
      "Controlled medicines",
      "Medicine ingredients",
    ]);
    expect(firstAllowedPath(navForPermissions(CLINICAL_NAV, held))).toBe("/clinical/pharmacy");
  });

  it("shows Front Desk the registry, and nothing clinical", () => {
    expect(labels(["records.registration", "documents.administrative"])).toEqual([
      "Client Registry",
      "Documents",
    ]);
  });

  it("shows a records officer the MOH reports beside the registry", () => {
    const held = ["records.registration", "documents.administrative", "reports.moh.compile"];
    expect(labels(held)).toEqual([
      "Client Registry",
      "Reports & analytics",
      "MOH reports",
      "Documents",
    ]);
    expect(labels(["clinical.care.record"])).not.toContain("MOH reports");
  });

  it("shows a supervision-only Supervisor the supervision queue, and lands them there", () => {
    const held = ["clinical.supervision.manage", "clinical.risk_alerts.receive"];
    expect(labels(held)).toEqual(["Supervision requests"]);
    expect(firstAllowedPath(navForPermissions(CLINICAL_NAV, held))).toBe(
      "/clinical/mhp/supervision",
    );
  });

  it("shows nothing to someone with no permission", () => {
    expect(labels([])).toEqual([]);
    expect(labels(undefined)).toEqual([]);
  });

  it("leaves Org Admin's menu as it was", () => {
    expect(labels([], true)).toContain("Psychiatry");
    expect(labels([], true)).toContain("Stock & receiving");
  });
});
