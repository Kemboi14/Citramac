import { describe, expect, it } from "vitest";
import type { PatientAddressRow } from "../../lib/carePathwayApi";
import {
  addressDraftFromRow,
  addressesForSubmit,
  emptyAddressDraft,
} from "./registrationAddress";

const residential: PatientAddressRow = {
  id: "residential-id",
  purpose: "RESIDENTIAL",
  format: "LOCAL",
  po_box_number: "",
  street_name: "Mombasa Road",
  street_number: "12",
  unit: "Unit 4",
  building_name: "Example Court",
  city: "Nairobi",
  county: "Nairobi",
  region: "",
  postal_code: "",
  country_code: "KE",
  country_name: "Kenya",
};

const postal: PatientAddressRow = {
  ...residential,
  id: "postal-id",
  purpose: "POSTAL",
  format: "LOCAL",
  street_name: "",
  street_number: "",
  unit: "",
  building_name: "",
  po_box_number: "P.O. Box 123",
  postal_code: "00100",
};

describe("registration address draft", () => {
  it("prepopulates existing residential and postal addresses without resubmitting unchanged values", () => {
    const residentialDraft = addressDraftFromRow(residential);
    const postalDraft = addressDraftFromRow(postal);

    expect(residentialDraft.street_name).toBe("Mombasa Road");
    expect(postalDraft.postal_code).toBe("00100");
    expect(
      addressesForSubmit(residentialDraft, postalDraft, true, [residential, postal], false),
    ).toBeUndefined();
  });

  it("does not turn a legacy-only address into a structured address on an unrelated edit", () => {
    expect(addressesForSubmit(emptyAddressDraft(), emptyAddressDraft(), false, [], false)).toBe(
      undefined,
    );
  });

  it("includes a new residential draft for standard registration and optional postal data", () => {
    const address = emptyAddressDraft();
    address.city = "Nairobi";
    address.county = "Nairobi";
    const result = addressesForSubmit(address, emptyAddressDraft(), false, undefined, true);

    expect(result).toHaveLength(1);
    expect(result?.[0]).toMatchObject({
      purpose: "RESIDENTIAL",
      city: "Nairobi",
      country_code: "",
    });
  });
});
