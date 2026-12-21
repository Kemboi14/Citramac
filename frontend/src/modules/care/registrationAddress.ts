import type { PatientAddressInput, PatientAddressRow } from "../../lib/carePathwayApi";

export interface AddressDraft {
  format: "LOCAL" | "INTERNATIONAL";
  po_box_number: string;
  street_name: string;
  street_number: string;
  unit: string;
  building_name: string;
  city: string;
  county: string;
  region: string;
  postal_code: string;
  country_code: string;
  country_name: string;
}

export function emptyAddressDraft(): AddressDraft {
  return {
    format: "LOCAL",
    po_box_number: "",
    street_name: "",
    street_number: "",
    unit: "",
    building_name: "",
    city: "",
    county: "",
    region: "",
    postal_code: "",
    country_code: "",
    country_name: "",
  };
}

export function addressDraftFromRow(
  address: PatientAddressRow | undefined,
): AddressDraft {
  return address
    ? {
        format: address.format,
        po_box_number: address.po_box_number,
        street_name: address.street_name,
        street_number: address.street_number,
        unit: address.unit,
        building_name: address.building_name,
        city: address.city,
        county: address.county,
        region: address.region,
        postal_code: address.postal_code,
        country_code: address.country_code,
        country_name: address.country_name,
      }
    : emptyAddressDraft();
}

function hasContents(address: AddressDraft) {
  return Object.entries(address).some(
    ([key, value]) => key !== "format" && Boolean(value.trim()),
  );
}

function toInput(address: AddressDraft, purpose: PatientAddressInput["purpose"]): PatientAddressInput {
  return { ...address, purpose };
}

function comparable(address: PatientAddressInput) {
  const { purpose, ...fields } = address;
  return { purpose, ...fields };
}

export function addressesForSubmit(
  residential: AddressDraft,
  postal: AddressDraft,
  postalEnabled: boolean,
  existing: PatientAddressRow[] | undefined,
  forceResidential: boolean,
): PatientAddressInput[] | undefined {
  const desired: PatientAddressInput[] = [];
  if (forceResidential || hasContents(residential)) {
    desired.push(toInput(residential, "RESIDENTIAL"));
  }
  if (postalEnabled) {
    desired.push(toInput(postal, "POSTAL"));
  }
  if (!forceResidential) {
    const saved = (existing ?? [])
      .map((address) =>
        comparable({
          purpose: address.purpose,
          format: address.format,
          po_box_number: address.po_box_number,
          street_name: address.street_name,
          street_number: address.street_number,
          unit: address.unit,
          building_name: address.building_name,
          city: address.city,
          county: address.county,
          region: address.region,
          postal_code: address.postal_code,
          country_code: address.country_code,
          country_name: address.country_name,
        }),
      )
      .sort((a, b) => a.purpose.localeCompare(b.purpose));
    const next = desired
      .map(comparable)
      .sort((a, b) => a.purpose.localeCompare(b.purpose));
    if (JSON.stringify(saved) === JSON.stringify(next)) return undefined;
  }
  return desired;
}
