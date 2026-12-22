import { AutoResizeTextarea } from "./shared/AutoResizeTextarea";
import { Search } from "lucide-react";
import {
  cloneElement,
  isValidElement,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type ReactNode,
} from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import {
  bringClientIntoBranch,
  checkRegistrationDuplicates,
  getClientBanner,
  getRegistration,
  listConsentTemplates,
  listInsurers,
  registerArrival,
  resolveIdentity,
  searchRegistrations,
  setPowerOfAttorneyVerified,
  startEpisodeFromRegistration,
  updateRegistration,
  type ClientBanner,
  type ConsentDecision,
  type ConsentTemplate,
  type DuplicateMatch,
  type IdentityDetails,
  type IdentityStatus,
  getAddressConfiguration,
  type AddressConfiguration,
  type PatientAddressRow,
  type RegisteredElsewhere,
  type RegistrationPayload,
  type RegistrationRow,
  type ValueSetConcept,
} from "../../lib/carePathwayApi";
import { formatDateTime, newRequestId } from "./shared/format";
import { clientRecordPath } from "./shared/recordRoutes";
import { BTN, BTN_GHOST, BTN_SM, INPUT } from "./shared/styles";
import {
  Callout,
  Card,
  ErrorNote,
  PageHeader,
  SelectChoices,
  Tag,
  Tip,
  TIP_CUE,
} from "./shared/ui";
import { useValueSets } from "./shared/useValueSets";
import { errorText } from "./triage/helpers";
import {
  AppointmentMessagesFields,
  appointmentMessagesPayload,
  EMPTY_APPOINTMENT_MESSAGES,
  type AppointmentMessagesForm,
} from "./registration/AppointmentMessagesFields";
import DateInput from "../../components/DateInput";
import PhoneInput, { phoneProblem } from "../../components/PhoneInput";
import { Tooltip } from "../../components/Tooltip";
import { capitalizeName } from "./shared/names";
import { todayIso } from "../../lib/dates";
import { KENYA_COUNTIES } from "../../data/geography";
import { uploadRegistrationAttachment } from "../../lib/attachmentsApi";
import {
  addressDraftFromRow,
  addressesForSubmit,
  emptyAddressDraft,
  type AddressDraft,
} from "./registrationAddress";

// docs/15-CLINICAL-WORKSPACE-V3.md §1.4 — mockup frontdesk(), filterClients,
// selectExistingClientForRegistration, updateIdentityFields, registerRoutineClient
// and beginIdentityResolution, with the client's v4 registration mockup (split
// name, social & personal details, emergency arrival). Every option list is a
// served value set; nothing is held in browser storage (guide.md §5).

// Each registration type has its own colour — the selected tab, focused fields
// and submit button — so the type in use is recognisable at a glance (QA
// 2026-10-30; client mockup citramac-registration).
const MODE_TONE: Record<IdentityStatus, { solid: string; dot: string; accent: string }> = {
  IDENTIFIED: {
    solid: "bg-brand-green text-on-primary",
    dot: "bg-brand-green",
    accent: "var(--green)",
  },
  UNIDENTIFIED: {
    solid: "bg-priority-orange-solid text-on-status",
    dot: "bg-priority-orange-solid",
    accent: "var(--pri-orange-solid)",
  },
  UNKNOWN: {
    solid: "bg-priority-red-solid text-on-status",
    dot: "bg-priority-red-solid",
    accent: "var(--pri-red-solid)",
  },
};

const MODES: { status: IdentityStatus; label: string; submit: string }[] = [
  {
    status: "IDENTIFIED",
    label: "Routine registration",
    submit: "Register client",
  },
  {
    status: "UNIDENTIFIED",
    label: "Unidentified person",
    submit: "Register unidentified person",
  },
  {
    status: "UNKNOWN",
    label: "Emergency — identity unknown",
    submit: "Create emergency record",
  },
];

const SELECTED_SUBMIT = "Register new visit";
const NAME_REQUIRED =
  "Enter the client’s first and last name, or change Identity status to Unidentified or Unknown to register without one.";
const MERGE_REASON_REQUIRED =
  "Say how you know this is the same person. The reason is kept with the merge.";
const DESCRIPTION_REQUIRED =
  "Add a brief description or reported temporary alias so this unidentified arrival can be distinguished safely.";
const OFFLINE =
  "Couldn't reach the server, so nothing was saved. Check your connection and submit again — a retry will not create a duplicate record.";

const CONSENT_FIELDS: {
  key: keyof ConsentForm;
  title: string;
  label: string;
  sensitive?: boolean;
}[] = [
  {
    key: "general",
    title: "General health",
    label: "Share my general health information on the national HIE",
  },
  {
    key: "mental_health",
    title: "Mental health",
    label: "Share my mental-health information on the HIE",
    sensitive: true,
  },
  {
    key: "substance_use",
    title: "Substance use",
    label: "Share my substance-use information on the HIE",
    sensitive: true,
  },
  {
    key: "family",
    title: "Family / next of kin",
    label: "Family / next of kin may be told about my care",
  },
];

/** What each recorded decision means, as the status pill and selected segment show it. */
const CONSENT_STATUS: Record<
  string,
  { label: string; family: string; tone: string; solid: string }
> = {
  NOT_ASKED: {
    label: "Not asked",
    family: "Not asked",
    tone: "bg-surface-bg text-ink-500",
    solid: "",
  },
  YES: {
    label: "Shared",
    family: "May be told",
    tone: "bg-brand-green-tint text-brand-green",
    solid: "bg-brand-green text-on-primary",
  },
  RESTRICTED: {
    label: "This facility only",
    family: "This facility only",
    tone: "bg-status-amber-tint text-status-amber",
    solid: "bg-status-amber text-on-status",
  },
  NO: {
    label: "Not shared",
    family: "Not to be told",
    tone: "bg-status-red-tint text-status-red",
    solid: "bg-status-red text-on-status",
  },
};

const DOCUMENT_NUMBER_LABELS: Record<string, string> = {
  NATIONAL_ID: "National ID number",
  PASSPORT: "Passport number",
  REFUGEE_ID: "Refugee ID number",
  ALIEN_ID: "Alien ID number",
  BIRTH_CERTIFICATE: "Birth certificate number",
};

interface ConsentForm {
  general: ConsentDecision;
  mental_health: ConsentDecision;
  substance_use: ConsentDecision;
  family: ConsentDecision;
}

const EMPTY_CONSENT: ConsentForm = {
  general: "NOT_ASKED",
  mental_health: "NOT_ASKED",
  substance_use: "NOT_ASKED",
  family: "NOT_ASKED",
};

interface RegForm {
  firstName: string;
  lastName: string;
  /** Kept from a loaded record so a returning client's middle names survive. */
  middleNames: string;
  description: string;
  preferredName: string;
  pronouns: string;
  dob: string;
  estimatedAge: string;
  sex: string;
  phone: string;
  nextOfKin: string;
  nokPhone: string;
  nokRelationship: string;
  nokGuardian: boolean;
  guardianStatus: string;
  nokMayInform: boolean;
  nokAttorney: boolean;
  nokRelationshipDetail: string;
  /** The address (2026-12-21, PatientAddress): PARTS = a residential address
   * and optionally a postal one; NONE = no fixed abode; "" = an older record's
   * one-line address kept as recorded. */
  addressMode: "PARTS" | "NONE" | "";
  address: string;
  residential: AddressDraft;
  postalEnabled: boolean;
  postal: AddressDraft;
  /** The current structured addresses as loaded, so an unchanged one is not resent. */
  savedAddresses?: PatientAddressRow[];
  /** An older record's flat parts as first shown: left untouched, they are not
   * converted (an unrelated edit never fails on an old address). */
  addressBaseline?: string;
  idType: string;
  documentNumber: string;
  unhcrNumber: string;
  shaMemberNumber: string;
  referral: string;
  disability: string;
  disabilityDetails: string;
  employment: string;
  occupation: string;
  marital: string;
  allergyStatus: string;
  allergyDetails: string;
  payer: string;
  insurer: string;
  // Emergency — identity unknown
  apparentSex: string;
  foundLocation: string;
  arrivalReferralInfo: string;
  identificationNotes: string;
  broughtByName: string;
  broughtByRelationship: string;
  broughtByPhone: string;
  broughtById: string;
  broughtByAddress: string;
}

const EMPTY_FORM: RegForm = {
  firstName: "",
  lastName: "",
  middleNames: "",
  description: "",
  preferredName: "",
  pronouns: "",
  dob: "",
  estimatedAge: "",
  sex: "",
  phone: "",
  nextOfKin: "",
  nokPhone: "",
  nokRelationship: "",
  nokGuardian: false,
  guardianStatus: "",
  nokMayInform: false,
  nokAttorney: false,
  nokRelationshipDetail: "",
  addressMode: "PARTS",
  address: "",
  residential: emptyAddressDraft(),
  postalEnabled: false,
  postal: emptyAddressDraft(),
  idType: "",
  documentNumber: "",
  unhcrNumber: "",
  shaMemberNumber: "",
  referral: "",
  disability: "",
  disabilityDetails: "",
  employment: "",
  occupation: "",
  marital: "",
  allergyStatus: "",
  allergyDetails: "",
  payer: "",
  insurer: "",
  apparentSex: "",
  foundLocation: "",
  arrivalReferralInfo: "",
  identificationNotes: "",
  broughtByName: "",
  broughtByRelationship: "",
  broughtByPhone: "",
  broughtById: "",
  broughtByAddress: "",
};

/** Payers that involve a private insurer (Patient.PAYERS_WITH_PRIVATE_INSURER). */
function hasPrivateInsurer(payer: string) {
  return payer === "PRIVATE" || payer === "SHA_PRIVATE";
}

/** Whole years from a yyyy-mm-dd date of birth, or "" if it isn't one. */
function ageFromDob(dob: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dob);
  if (!match) return "";
  const [, y, m, d] = match.map(Number);
  const now = new Date();
  let years = now.getFullYear() - y;
  if (now.getMonth() + 1 < m || (now.getMonth() + 1 === m && now.getDate() < d)) years -= 1;
  return years >= 0 ? String(years) : "";
}

const NO_FIXED_ABODE = "No fixed abode";

/** The address as sent: the structured `addresses` list (only when it
 * changed), an empty list for no fixed abode, or nothing for an older record's
 * one-line address kept as recorded. */
function addressPayload(form: RegForm): Partial<IdentityDetails> {
  if (form.addressMode === "NONE") return { addresses: [], address: NO_FIXED_ABODE };
  if (form.addressMode === "") return {};
  if (form.addressBaseline && form.addressBaseline === addressSnapshot(form)) return {};
  const addresses = addressesForSubmit(
    form.residential,
    form.postal,
    form.postalEnabled,
    form.savedAddresses,
    false,
  );
  // Nothing typed (an unidentified person, say) or nothing changed: not sent.
  if (!addresses || (!addresses.length && !form.savedAddresses?.length)) return {};
  return { addresses };
}

function addressSnapshot(form: Pick<RegForm, "residential" | "postal" | "postalEnabled">) {
  return JSON.stringify([form.residential, form.postalEnabled, form.postal]);
}

/** An older record's meeting-2026-12-18 parts as address drafts, so the
 * clerk can confirm them as structured addresses. */
function draftsFromLegacy(row: RegistrationRow): {
  residential: AddressDraft;
  postal: AddressDraft | null;
} {
  const residential = emptyAddressDraft();
  if (row.address_format === "INTERNATIONAL") {
    return {
      residential: {
        ...residential,
        format: "INTERNATIONAL",
        street_name: row.street || "",
        unit: row.unit || "",
        city: row.city || "",
        region: row.state_province || "",
        postal_code: row.postal_code || "",
        country_name: row.country || "",
      },
      postal: null,
    };
  }
  const local = { ...residential, city: row.town || "", county: row.county || "" };
  return {
    residential: local,
    postal: row.po_box
      ? { ...local, po_box_number: row.po_box, postal_code: row.postal_code || "" }
      : null,
  };
}

function addressFormFromRow(row: RegistrationRow) {
  const saved = row.addresses ?? [];
  const residential = saved.find((a) => a.purpose === "RESIDENTIAL");
  const postal = saved.find((a) => a.purpose === "POSTAL");
  if (saved.length) {
    return {
      addressMode: "PARTS" as const,
      address: row.address || "",
      residential: addressDraftFromRow(residential),
      postalEnabled: Boolean(postal),
      postal: postal ? addressDraftFromRow(postal) : { ...emptyAddressDraft() },
      savedAddresses: saved,
    };
  }
  if (row.address === NO_FIXED_ABODE) {
    return { addressMode: "NONE" as const, address: row.address, savedAddresses: [] };
  }
  if (row.address_format) {
    const legacy = draftsFromLegacy(row);
    const drafts = {
      residential: legacy.residential,
      postalEnabled: Boolean(legacy.postal),
      postal: legacy.postal ?? emptyAddressDraft(),
    };
    return {
      addressMode: "PARTS" as const,
      address: row.address || "",
      ...drafts,
      savedAddresses: [],
      addressBaseline: addressSnapshot(drafts),
    };
  }
  return {
    addressMode: row.address ? ("" as const) : ("PARTS" as const),
    address: row.address || "",
    savedAddresses: [],
  };
}

/** A stored display (contact relationships are kept as text) back to its code. */
function codeForDisplay(options: ValueSetConcept[], display: string) {
  return options.find((o) => o.display === display)?.code ?? "";
}

function formFromRow(row: RegistrationRow, nokRelationships: ValueSetConcept[]): RegForm {
  const identified = row.identity_status === "IDENTIFIED";
  return {
    ...EMPTY_FORM,
    firstName: identified ? row.first_name : "",
    lastName: identified ? row.last_name : "",
    middleNames: identified ? row.middle_other_names || "" : "",
    description: row.identity_description || "",
    preferredName: row.preferred_name || "",
    pronouns: row.pronouns || "",
    dob: row.date_of_birth || "",
    estimatedAge:
      row.age !== null
        ? String(row.age)
        : row.estimated_age !== null
          ? String(row.estimated_age)
          : "",
    sex: row.sex || "",
    phone: row.phone || "",
    nextOfKin: row.next_of_kin || "",
    nokPhone: row.next_of_kin_phone || "",
    nokRelationship: codeForDisplay(nokRelationships, row.next_of_kin_relationship || ""),
    nokRelationshipDetail: row.next_of_kin_relationship_detail || "",
    nokGuardian: Boolean(row.next_of_kin_is_guardian),
    guardianStatus: row.guardian_legal_status || "",
    nokMayInform: Boolean(row.next_of_kin_may_be_informed),
    nokAttorney: Boolean(row.next_of_kin_is_power_of_attorney),
    ...addressFormFromRow(row),
    idType: row.id_document_type || "",
    documentNumber: row.id_document_number || "",
    unhcrNumber: row.identifiers?.find((i) => i.kind === "UNHCR" && !i.superseded)?.value || "",
    shaMemberNumber:
      row.identifiers?.find((i) => i.kind === "SHA_MEMBER" && !i.superseded)?.value || "",
    referral: row.referral_source || "",
    disability: row.living_with_disability || "",
    disabilityDetails: row.disability_details || "",
    employment: row.employment_status || "",
    occupation: row.occupation || "",
    marital: row.marital_status || "",
    allergyStatus: row.allergy_status || "",
    allergyDetails: row.allergy_status === "ACTIVE_ALLERGIES" ? row.allergy_details || "" : "",
    payer: row.payer || "",
    insurer: row.insurer || "",
  };
}

/** `.registration-stage .field` — label + control. `tip` explains the field
 * on hovering its label (the shared tooltip). */
/** Red asterisk after a required field's label; screen readers hear "required". */
function RequiredMark() {
  return (
    <>
      <span aria-hidden="true" className="ml-0.5 text-priority-red">
        *
      </span>
      <span className="sr-only"> (required)</span>
    </>
  );
}

function RegField({
  id,
  label,
  tip,
  className = "",
  children,
  error,
}: {
  id: string;
  label: ReactNode;
  tip?: string;
  className?: string;
  children: ReactNode;
  error?: string | null;
}) {
  const control =
    tip && isValidElement<{ "aria-describedby"?: string }>(children)
      ? cloneElement(children, { "aria-describedby": `${id}-tip` })
      : children;
  const labelEl = (
    <label
      htmlFor={id}
      className={`w-fit text-[13px] font-semibold text-ink-900 ${tip ? TIP_CUE : ""}`}
    >
      {label}
    </label>
  );
  return (
    <div className={`relative flex min-w-0 flex-col gap-1 ${className}`}>
      {tip ? <Tooltip label={tip}>{labelEl}</Tooltip> : labelEl}
      {/* The guidance stays with the field for screen readers. */}
      {tip && (
        <span id={`${id}-tip`} className="sr-only">
          {tip}
        </span>
      )}
      {control}
      {error && (
        <p role="alert" className="text-[11px] font-medium text-priority-red">
          {error}
        </p>
      )}
    </div>
  );
}

/** A titled group of fields on the registration grid. */
function RegSection({
  title,
  tip,
  optional,
  children,
}: {
  title: string;
  /** Guidance for the section, on hovering its title. */
  tip?: ReactNode;
  optional?: boolean;
  children: ReactNode;
}) {
  const heading = tip ? (
    <Tip tip={tip}>
      <span className={TIP_CUE}>{title}</span>
    </Tip>
  ) : (
    title
  );
  return (
    <section className="mt-6 border-t border-surface-border pt-6 first:mt-0 first:border-t-0 first:pt-0">
      <h3 className="mb-4 flex items-center gap-2 text-base font-semibold text-ink-900">
        {heading}
        {optional && (
          <span className="rounded-full border border-surface-border bg-surface-bg px-2 py-0.5 text-xs font-semibold text-ink-500">
            Optional
          </span>
        )}
      </h3>
      <div className="grid grid-cols-1 gap-x-[18px] gap-y-4 min-[561px]:grid-cols-2 min-[901px]:grid-cols-3">
        {children}
      </div>
    </section>
  );
}

// Focus follows the registration type's colour (--reg-accent on the card).
const REG_INPUT = `${INPUT} !h-[42px] !rounded-[10px] !bg-surface-card !px-3 !py-0 !text-[14px] focus:!border-[var(--reg-accent)] focus:shadow-[0_0_0_3px_color-mix(in_srgb,var(--reg-accent)_18%,transparent)]`;
const REG_SELECT = `${REG_INPUT} !pr-8`;
const FULL_ROW = "min-[561px]:col-span-2 min-[901px]:col-span-3";

export function RegistrationPage() {
  const { accessToken } = useAuth();
  const navigate = useNavigate();
  const vs = useValueSets();
  // The organisation's own insurers (Org Admin → Service Tariff → Insurers).
  const [insurers, setInsurers] = useState<ValueSetConcept[]>([]);
  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    listInsurers(accessToken, true)
      .then((rows) => {
        if (!cancelled) setInsurers(rows.map((i) => ({ code: i.id, display: i.name })));
      })
      .catch(() => {
        if (!cancelled) setInsurers([]);
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken]);
  const [searchParams] = useSearchParams();
  const resolveId = searchParams.get("resolve");
  // `?edit=<patient>` corrects a client's saved details without opening a
  // triage encounter (the Edit client details action on the record).
  const editId = resolveId ? null : searchParams.get("edit");

  const [mode, setMode] = useState<IdentityStatus>("IDENTIFIED");
  const [form, setForm] = useState<RegForm>(EMPTY_FORM);
  const [selected, setSelected] = useState<RegistrationRow | null>(null);
  // A client registered with an insurer since retired keeps it on the list,
  // so saving other details never drops it silently.
  const insurerOptions = useMemo(
    () =>
      selected?.insurer && !insurers.some((o) => o.code === selected.insurer)
        ? [...insurers, { code: selected.insurer, display: `${selected.insurer_name} (retired)` }]
        : insurers,
    [insurers, selected],
  );
  const [selectedLabel, setSelectedLabel] = useState(false);
  // One id per form instance: a retry after a network failure reuses it so the
  // server dedupes; a new one is issued after success, Clear or a new selection.
  const [requestId, setRequestId] = useState(() => newRequestId());
  const [startingEpisode, setStartingEpisode] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  // Counties, countries and per-country rules the server validates against.
  const [addressConfig, setAddressConfig] = useState<AddressConfiguration | null>(null);
  useEffect(() => {
    if (!accessToken) return;
    let live = true;
    getAddressConfiguration(accessToken)
      .then((config) => live && setAddressConfig(config))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [accessToken]);
  /** Country names in the browser's language, for the server's ISO codes. */
  const countryOptions = useMemo(() => {
    const names = new Intl.DisplayNames(["en"], { type: "region" });
    return (addressConfig?.countries ?? [])
      .filter((code) => code !== "KE")
      .map((code) => ({ code, display: names.of(code) ?? code }))
      .sort((a, b) => a.display.localeCompare(b.display));
  }, [addressConfig]);
  const [firstNameError, setFirstNameError] = useState<string | null>(null);
  const [lastNameError, setLastNameError] = useState<string | null>(null);
  const [descriptionError, setDescriptionError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  // Shown, not sent: the server stamps the arrival time when the record is saved.
  const [openedAt] = useState(() => new Date().toISOString());

  const [query, setQuery] = useState("");
  const [results, setResults] = useState<RegistrationRow[] | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const searchTimer = useRef<number | undefined>(undefined);
  const searchSeq = useRef(0);

  const [consent, setConsent] = useState<ConsentForm>(EMPTY_CONSENT);
  // The facility's own data-sharing wording (Org Admin → Consent wording). The
  // server records every decision against it; with none set, nothing is asked.
  const [hieWording, setHieWording] = useState<ConsentTemplate | null | undefined>(undefined);
  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    listConsentTemplates(accessToken)
      .then((r) => {
        if (cancelled) return;
        setHieWording(
          r.results.find((t) => t.consent_type === "DATA_SHARING_HIE" && t.active) ?? null,
        );
      })
      .catch(() => !cancelled && setHieWording(null));
    return () => {
      cancelled = true;
    };
  }, [accessToken]);
  const [appointmentMessages, setAppointmentMessages] = useState<AppointmentMessagesForm>(
    EMPTY_APPOINTMENT_MESSAGES,
  );
  // Duplicate handling: exact matches block; probable ones need an explicit
  // "different person" confirmation. `mergeTarget` is set when resolving an
  // identity onto an already-registered client.
  const [dupMatches, setDupMatches] = useState<DuplicateMatch[] | null>(null);
  // Exact identifier matches registered at a branch this user can't see: the
  // client is brought in with a reason, never registered a second time.
  const [elsewhere, setElsewhere] = useState<RegisteredElsewhere[]>([]);
  const [bringReason, setBringReason] = useState("");
  const [bringError, setBringError] = useState<string | null>(null);
  const [bringing, setBringing] = useState(false);
  const [confirmedNew, setConfirmedNew] = useState(false);
  const [mergeTarget, setMergeTarget] = useState<{ id: string; label: string } | null>(null);
  const [mergeReason, setMergeReason] = useState("");
  const [mergeReasonError, setMergeReasonError] = useState<string | null>(null);
  const mergeReasonRef = useRef<HTMLTextAreaElement>(null);

  const [resolveTarget, setResolveTarget] = useState<ClientBanner | null>(null);
  const [resolveRow, setResolveRow] = useState<RegistrationRow | null>(null);
  const [resolveError, setResolveError] = useState<string | null>(null);

  const firstNameRef = useRef<HTMLInputElement>(null);
  const lastNameRef = useRef<HTMLInputElement>(null);
  const descriptionRef = useRef<HTMLInputElement>(null);
  const formRef = useRef<HTMLFormElement>(null);

  const resolving = Boolean(resolveId);
  const editing = Boolean(editId);
  const modeInfo = MODES.find((m) => m.status === mode) ?? MODES[0];
  const tone = MODE_TONE[resolving ? "IDENTIFIED" : mode];
  const identified = mode === "IDENTIFIED";
  const emergency = mode === "UNKNOWN" && !resolving;
  /** An identified client needs sex, date of birth or age, a phone and a next
   * of kin with a phone (the server enforces the same rule). */
  const coreRequired = identified || resolving;
  // A returning client whose stored name is one word can still be registered.
  const lastNameOptional =
    !resolving && Boolean(selected?.first_name) && !selected?.last_name && identified;

  // Identity resolution (§1.4): reopen Registration on the temporary record in
  // Routine registration mode with the name empty and focused.
  useEffect(() => {
    if (!accessToken || !resolveId) return;
    let cancelled = false;
    getClientBanner(accessToken, resolveId)
      .then(async (banner) => {
        let row: RegistrationRow | undefined;
        if (banner.citramac_number) {
          const found = await searchRegistrations(accessToken, banner.citramac_number);
          row = found.results.find((r) => r.id === resolveId);
        }
        if (cancelled) return;
        setResolveError(null);
        setResolveTarget(banner);
        setResolveRow(row ?? null);
        setForm({
          ...(row ? formFromRow(row, vs.options("next-of-kin-relationship")) : EMPTY_FORM),
          firstName: "",
          lastName: "",
          middleNames: "",
          dob: row?.date_of_birth || banner.date_of_birth || "",
          sex: row?.sex || banner.sex || "",
          phone: row?.phone || banner.phone || "",
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setResolveError(errorText(err, "Couldn't load this temporary record."));
      });
    return () => {
      cancelled = true;
    };
    // The relationship list only maps a code here; reloading on it would wipe edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, resolveId]);

  useEffect(() => {
    if (resolveTarget) firstNameRef.current?.focus();
  }, [resolveTarget]);

  useEffect(() => {
    if (!accessToken || !editId) return;
    let cancelled = false;
    getRegistration(accessToken, editId)
      .then((row) => {
        if (cancelled) return;
        if (row.is_temporary) {
          setEditError(
            "This is a temporary record. Confirm the client’s identity first — then the details can be edited.",
          );
          return;
        }
        setEditError(null);
        setSelected(row);
        setMode(row.identity_status);
        setForm(formFromRow(row, vs.options("next-of-kin-relationship")));
        window.setTimeout(() => firstNameRef.current?.focus(), 0);
      })
      .catch((err) => {
        if (!cancelled) setEditError(errorText(err, "Couldn't load this client's details."));
      });
    return () => {
      cancelled = true;
    };
    // The relationship list only maps a code here; reloading on it would wipe edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, editId]);

  useEffect(() => () => window.clearTimeout(searchTimer.current), []);

  const set = (key: keyof RegForm) => (value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const firstCode = (id: string) => vs.options(id)[0]?.code ?? "";
  const allergyStatus = form.allergyStatus || firstCode("emergency-allergy-status");
  const showAllergyDetails = allergyStatus === "ACTIVE_ALLERGIES";
  const showDisabilityDetails = form.disability === "YES";
  const nokOther = form.nokRelationship === "OTHER";
  /** The words beside "Other"; cleared when another relationship is chosen. */
  const nokDetail = () => (nokOther ? form.nokRelationshipDetail.trim() : "");
  /** The number field is named after the document chosen; with "None / unknown"
   * there is no number to ask for. An older record with a number but no type
   * keeps the generic field so the number is not lost. */
  const documentNumberLabel: string | null =
    form.idType === "NONE"
      ? null
      : form.idType
        ? (DOCUMENT_NUMBER_LABELS[form.idType] ?? "Document number")
        : form.documentNumber.trim()
          ? "Document number"
          : null;
  const documentNumber = documentNumberLabel ? form.documentNumber.trim() : "";
  /** Occupation is asked only of someone in work. */
  const showOccupation = form.employment === "EMPLOYED" || form.employment === "SELF_EMPLOYED";
  const display = (valueSet: string, code: string) =>
    vs.options(valueSet).find((o) => o.code === code)?.display || undefined;

  // A returning client found by search: open a new episode and its triage at
  // once, without loading or editing their details (owner, 2026-12-03).
  async function startEpisode(row: RegistrationRow) {
    if (!accessToken) return;
    setStartingEpisode(row.id);
    setSearchError(null);
    try {
      const result = await startEpisodeFromRegistration(accessToken, row.id, requestId);
      setRequestId(newRequestId());
      navigate("/clinical/registry", {
        state: {
          registered: {
            id: result.patient_id,
            name: row.name,
            returning: true,
            queuedForTriage: result.open_triage,
          },
        },
      });
    } catch (err) {
      setSearchError(errorText(err, "Couldn't start an episode of care. Try again."));
    } finally {
      setStartingEpisode(null);
    }
  }

  function clearSelection() {
    setSelected(null);
    setSelectedLabel(false);
    setForm(EMPTY_FORM);
    setConsent(EMPTY_CONSENT);
    setAppointmentMessages(EMPTY_APPOINTMENT_MESSAGES);
    setDupMatches(null);
    setElsewhere([]);
    setBringReason("");
    setBringError(null);
    setConfirmedNew(false);
    setMode("IDENTIFIED");
    setFeedback(null);
    setRequestId(newRequestId());
  }

  function changeMode(next: IdentityStatus) {
    if (selected && selected.identity_status === "IDENTIFIED" && next !== "IDENTIFIED") {
      clearSelection();
    }
    setMode(next);
    setSelectedLabel(false);
    setFirstNameError(null);
    setLastNameError(null);
    setDescriptionError(null);
  }

  function onSearch(value: string) {
    setQuery(value);
    window.clearTimeout(searchTimer.current);
    const q = value.trim();
    const seq = ++searchSeq.current;
    if (!q) {
      setResults(null);
      setSearchError(null);
      return;
    }
    searchTimer.current = window.setTimeout(() => {
      if (!accessToken) return;
      searchRegistrations(accessToken, q)
        .then((data) => {
          if (seq !== searchSeq.current) return;
          setResults(data.results.slice(0, 6));
          setSearchError(null);
        })
        .catch((err) => {
          if (seq !== searchSeq.current) return;
          setResults(null);
          setSearchError(
            errorText(err, "Couldn't search the client registry. Check your connection."),
          );
        });
    }, 250);
  }

  function closeSearch() {
    searchSeq.current++;
    window.clearTimeout(searchTimer.current);
    setResults(null);
    setQuery("");
    setFeedback(null);
  }

  function selectClient(row: RegistrationRow) {
    closeSearch();
    setSelected(row);
    setMode(row.identity_status);
    setForm(formFromRow(row, vs.options("next-of-kin-relationship")));
    setSelectedLabel(true);
    setRequestId(newRequestId());
  }

  /** A temporary record found by search: confirm its identity in place. */
  function beginResolution(row: RegistrationRow) {
    closeSearch();
    clearSelection();
    setMergeTarget(null);
    setMergeReason("");
    setMergeReasonError(null);
    setResolveTarget(null);
    setResolveRow(null);
    navigate(`/clinical/registration?resolve=${encodeURIComponent(row.id)}`);
  }

  function onDobChange(value: string) {
    // The age follows the date of birth; with no date it is an editable estimate.
    setForm((prev) => ({ ...prev, dob: value, estimatedAge: value ? ageFromDob(value) : "" }));
  }

  function identityDetails(): IdentityDetails {
    return {
      first_name: form.firstName.trim() || undefined,
      last_name: form.lastName.trim() || undefined,
      preferred_name: form.preferredName.trim() || undefined,
      pronouns: form.pronouns || undefined,
      date_of_birth: form.dob || undefined,
      estimated_age: !form.dob && form.estimatedAge ? Number(form.estimatedAge) : null,
      sex: form.sex || undefined,
      phone: form.phone.trim() || undefined,
      ...addressPayload(form),
      id_document_type: form.idType || undefined,
      id_document_number: documentNumber || undefined,
      unhcr_number: form.unhcrNumber.trim() || undefined,
      sha_member_number: form.shaMemberNumber.trim() || undefined,
      living_with_disability: form.disability || undefined,
      disability_details: showDisabilityDetails
        ? form.disabilityDetails.trim() || undefined
        : undefined,
      employment_status: form.employment || undefined,
      occupation: showOccupation ? form.occupation.trim() || undefined : undefined,
      marital_status: form.marital || undefined,
    };
  }

  function validateNames() {
    const first = form.firstName.trim();
    const last = form.lastName.trim();
    const firstMissing = !first ? (last ? "Enter the client’s first name." : NAME_REQUIRED) : null;
    const lastMissing = !last && !lastNameOptional ? "Enter the client’s last name." : null;
    setFirstNameError(firstMissing);
    setLastNameError(lastMissing);
    if (firstMissing) firstNameRef.current?.focus();
    else if (lastMissing) lastNameRef.current?.focus();
    return !firstMissing && !lastMissing;
  }

  /** Every editable detail, blanks included: on an edit a blank clears the
   * field, so the saved record matches what the form shows. */
  function editPayload() {
    const decided = Object.entries(consent).some(([, value]) => value !== "NOT_ASKED");
    return {
      first_name: form.firstName.trim(),
      last_name: form.lastName.trim(),
      middle_other_names: form.middleNames.trim(),
      preferred_name: form.preferredName.trim(),
      pronouns: form.pronouns,
      date_of_birth: form.dob,
      estimated_age: !form.dob && form.estimatedAge ? Number(form.estimatedAge) : null,
      sex: form.sex,
      phone: form.phone.trim(),
      ...addressPayload(form),
      id_document_type: form.idType,
      id_document_number: documentNumber,
      unhcr_number: form.unhcrNumber.trim() || undefined,
      sha_member_number: form.shaMemberNumber.trim() || undefined,
      living_with_disability: form.disability,
      disability_details: showDisabilityDetails ? form.disabilityDetails.trim() : "",
      employment_status: form.employment,
      occupation: showOccupation ? form.occupation.trim() : "",
      marital_status: form.marital,
      next_of_kin_name: form.nextOfKin.trim() || undefined,
      next_of_kin_phone: form.nokPhone.trim() || undefined,
      next_of_kin_relationship: display("next-of-kin-relationship", form.nokRelationship),
      next_of_kin_is_guardian: form.nokGuardian || undefined,
      guardian_legal_status: form.nokGuardian ? form.guardianStatus.trim() || undefined : undefined,
      next_of_kin_may_be_informed: form.nokMayInform || undefined,
      next_of_kin_is_power_of_attorney: form.nokAttorney || undefined,
      next_of_kin_relationship_detail: nokDetail(),
      hie_consent: decided ? consent : undefined,
      appointment_messages: appointmentMessagesPayload(appointmentMessages),
      referral_source: form.referral.trim(),
      payer: form.payer,
      insurer: hasPrivateInsurer(form.payer) ? form.insurer : "",
    };
  }

  /** The details an identified client needs, checked before sending. */
  /** The parts an address of this format cannot be saved without (the
   * server's rules, client_registry/addressing.py). */
  function addressGaps(
    prefix: string,
    what: string,
    draft: AddressDraft,
    postal = false,
  ): [string, string, boolean][] {
    if (draft.format === "LOCAL") {
      return [
        ...(postal
          ? ([
              [`${prefix}-po-box`, `${what} P.O. Box`, !draft.po_box_number.trim()],
              [
                `${prefix}-postal-code`,
                `${what} postal code (five digits)`,
                !/^\d{5}$/.test(draft.postal_code.trim()),
              ],
            ] as [string, string, boolean][])
          : []),
        [`${prefix}-city`, `${what} town`, !draft.city.trim()],
        [`${prefix}-county`, `${what} county`, !draft.county],
      ];
    }
    const rules = addressConfig?.country_rules[draft.country_code];
    return [
      [`${prefix}-street`, `${what} street`, !draft.street_name.trim()],
      [`${prefix}-city`, `${what} city`, !draft.city.trim()],
      [`${prefix}-country`, `${what} country`, !draft.country_code],
      [
        `${prefix}-region`,
        `${what} state / province`,
        Boolean(rules?.region_required) && !draft.region.trim(),
      ],
      [
        `${prefix}-zip`,
        `${what} postal code`,
        Boolean(rules?.postal_code_required) && !draft.postal_code.trim(),
      ],
    ];
  }

  /** A postal address, when added, is complete (any registration type). */
  function validatePostal() {
    if (form.addressMode !== "PARTS" || !form.postalEnabled) return true;
    if (form.addressBaseline && form.addressBaseline === addressSnapshot(form)) return true;
    const gaps = addressGaps("reg-post", "postal", form.postal, true).filter(([, , e]) => e);
    if (!gaps.length) return true;
    setFeedback(`Fill in the required fields: ${gaps.map(([, label]) => label).join(", ")}.`);
    document.getElementById(gaps[0][0])?.focus();
    return false;
  }

  function validateCore() {
    if (!validatePostal()) return false;
    if (!coreRequired) return true;
    const missing: [string, string, boolean][] = [
      ["reg-dob", "date of birth or estimated age", !form.dob && !form.estimatedAge],
      ["reg-sex", "sex", !form.sex],
      ["reg-phone", "mobile phone", !form.phone.trim()],
      ["reg-nok", "next of kin name", !form.nextOfKin.trim()],
      ["reg-nok-phone", "next of kin phone", !form.nokPhone.trim()],
    ];
    if (nokOther) {
      missing.push(["reg-nok-relationship-detail", "next of kin relationship", !nokDetail()]);
    }
    const untouchedLegacy =
      Boolean(form.addressBaseline) && form.addressBaseline === addressSnapshot(form);
    if (form.addressMode === "PARTS" && !untouchedLegacy) {
      missing.push(...addressGaps("reg-res", "residential", form.residential));
    }
    const gaps = missing.filter(([, , empty]) => empty);
    if (!gaps.length) return true;
    setFeedback(`Fill in the required fields: ${gaps.map(([, label]) => label).join(", ")}.`);
    document.getElementById(gaps[0][0])?.focus();
    return false;
  }

  /** A phone number that is clearly incomplete is fixed before saving. */
  function validatePhones() {
    const fields: [string, string, string][] = [
      ["reg-phone", "Mobile phone", form.phone],
      ["reg-nok-phone", "Next of kin — phone", form.nokPhone],
      ["reg-brought-by-phone", "Contact phone", form.broughtByPhone],
    ];
    for (const [fieldId, label, value] of fields) {
      const problem = phoneProblem(value);
      if (problem && document.getElementById(fieldId)) {
        setFeedback(`${label}: ${problem}`);
        document.getElementById(fieldId)?.focus();
        return false;
      }
    }
    return true;
  }

  /** Save corrected details only — no triage encounter. */
  async function saveDetails() {
    if (!accessToken || submitting || !selected) return;
    if (!validateNames()) return;
    if (!validateCore()) return;
    if (!validatePhones()) return;
    if (!formRef.current?.reportValidity()) return;
    setFeedback(null);
    setSaved(null);
    setSubmitting(true);
    try {
      const row = await updateRegistration(accessToken, selected.id, editPayload());
      if (editing) {
        navigate(clientRecordPath(row.id, "snapshot"));
        return;
      }
      setSelected(row);
      setForm(formFromRow(row, vs.options("next-of-kin-relationship")));
      setConsent(EMPTY_CONSENT);
      setAppointmentMessages(EMPTY_APPOINTMENT_MESSAGES);
      setSaved(`Details saved for ${row.name}. No triage encounter was opened.`);
    } catch (err) {
      setFeedback(errorText(err, OFFLINE));
    } finally {
      setSubmitting(false);
    }
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (editing) {
      void saveDetails();
      return;
    }
    if (!accessToken || submitting) return;
    const description = form.description.trim();
    if ((identified || resolving) && !validateNames()) return;
    if (!resolving && mode === "UNIDENTIFIED" && !description) {
      setDescriptionError(DESCRIPTION_REQUIRED);
      descriptionRef.current?.focus();
      return;
    }
    if (!validateCore()) return;
    if (!validatePhones()) return;
    if (!formRef.current?.reportValidity()) return;
    setFeedback(null);
    setFirstNameError(null);
    setLastNameError(null);
    setDescriptionError(null);
    setSubmitting(true);
    try {
      if (resolving && resolveId) {
        // Spec 3.2: identifying a temporary record must not leave the person
        // with two records — a probable existing client is offered for merging.
        if (!mergeTarget && !confirmedNew) {
          const { matches } = await checkRegistrationDuplicates(accessToken, {
            first_name: form.firstName.trim(),
            last_name: form.lastName.trim(),
            date_of_birth: form.dob || undefined,
            sex: form.sex || undefined,
            phone: form.phone.trim() || undefined,
            exclude_patient_id: resolveId,
          });
          if (matches.length) {
            setElsewhere([]);
            setDupMatches(matches);
            setSubmitting(false);
            return;
          }
        }
        if (mergeTarget && !mergeReason.trim()) {
          setMergeReasonError(MERGE_REASON_REQUIRED);
          setSubmitting(false);
          mergeReasonRef.current?.focus();
          return;
        }
        await resolveIdentity(accessToken, resolveId, {
          ...identityDetails(),
          next_of_kin_name: form.nextOfKin.trim() || undefined,
          next_of_kin_phone: form.nokPhone.trim() || undefined,
          next_of_kin_relationship: display("next-of-kin-relationship", form.nokRelationship),
          next_of_kin_relationship_detail: nokDetail(),
          merge_into_patient_id: mergeTarget?.id,
          merge_reason: mergeTarget ? mergeReason.trim() : undefined,
        });
        navigate("/clinical/triage");
        return;
      }

      // Search-before-create is enforced, not just offered: an identifier that
      // already belongs to someone blocks registration, and a probable match
      // must be explicitly dismissed.
      if (!selected && identified && !confirmedNew) {
        const { matches, elsewhere: atOtherBranch } = await checkRegistrationDuplicates(
          accessToken,
          {
            first_name: form.firstName.trim(),
            last_name: form.lastName.trim(),
            date_of_birth: form.dob || undefined,
            sex: form.sex || undefined,
            phone: form.phone.trim() || undefined,
            id_document_type: form.idType || undefined,
            id_document_number: documentNumber || undefined,
            unhcr_number: form.unhcrNumber.trim() || undefined,
            sha_member_number: form.shaMemberNumber.trim() || undefined,
          },
        );
        if (matches.length || atOtherBranch?.length) {
          setElsewhere(atOtherBranch ?? []);
          setDupMatches(matches);
          setSubmitting(false);
          return;
        }
      }
      const decided = Object.entries(consent).some(([, value]) => value !== "NOT_ASKED");
      const common = {
        client_request_id: requestId,
        patient_id: selected?.id,
        identity_status: mode,
        // Allergies are asked at triage (meeting 2026-12-18); only an emergency
        // arrival records what the ambulance or police reported.
        ...(emergency
          ? {
              allergy_status: allergyStatus || undefined,
              allergy_details: showAllergyDetails
                ? form.allergyDetails.trim() || undefined
                : undefined,
            }
          : {}),
      };
      const payload: RegistrationPayload = emergency
        ? {
            ...common,
            description: description || undefined,
            estimated_age: form.estimatedAge ? Number(form.estimatedAge) : null,
            apparent_sex: form.apparentSex || undefined,
            found_location: form.foundLocation.trim() || undefined,
            arrival_referral_info: form.arrivalReferralInfo.trim() || undefined,
            identification_notes: form.identificationNotes.trim() || undefined,
            brought_by_name: form.broughtByName.trim() || undefined,
            brought_by_relationship: display("brought-by-relationship", form.broughtByRelationship),
            brought_by_phone: form.broughtByPhone.trim() || undefined,
            brought_by_id_number: form.broughtById.trim() || undefined,
            brought_by_address: form.broughtByAddress.trim() || undefined,
          }
        : {
            ...common,
            ...identityDetails(),
            first_name: identified ? form.firstName.trim() : undefined,
            last_name: identified ? form.lastName.trim() : undefined,
            middle_other_names: identified && selected ? form.middleNames : undefined,
            description: identified ? undefined : description || undefined,
            next_of_kin_name: form.nextOfKin.trim() || undefined,
            next_of_kin_phone: form.nokPhone.trim() || undefined,
            next_of_kin_relationship: display("next-of-kin-relationship", form.nokRelationship),
            next_of_kin_is_guardian: form.nokGuardian || undefined,
            guardian_legal_status: form.nokGuardian
              ? form.guardianStatus.trim() || undefined
              : undefined,
            next_of_kin_may_be_informed: form.nokMayInform || undefined,
            next_of_kin_is_power_of_attorney: form.nokAttorney || undefined,
            next_of_kin_relationship_detail: nokDetail(),
            hie_consent: decided ? consent : undefined,
            appointment_messages: appointmentMessagesPayload(appointmentMessages),
            confirm_new_record: confirmedNew || undefined,
            referral_source: form.referral.trim() || undefined,
            payer: form.payer || undefined,
            insurer: hasPrivateInsurer(form.payer) && form.insurer ? form.insurer : undefined,
          };
      const result = await registerArrival(accessToken, payload);
      const name = identified
        ? [form.firstName.trim(), form.lastName.trim()].filter(Boolean).join(" ")
        : emergency
          ? "Emergency record (identity unknown)"
          : "Unidentified person";
      clearSelection();
      // Registered: show the client in the registry, with confirmation.
      navigate("/clinical/registry", {
        state: {
          registered: {
            id: result.patient_id,
            name,
            returning: Boolean(selected),
            queuedForTriage: result.open_triage,
          },
        },
      });
      return;
    } catch (err) {
      const duplicateOf = (err as { fields?: Record<string, unknown> })?.fields?.duplicate_of;
      if (resolving && Array.isArray(duplicateOf) && duplicateOf[0]) {
        setMergeTarget({ id: String(duplicateOf[0]), label: errorText(err, "") });
        setFeedback(
          `${errorText(err, "")} Submit again to merge this temporary record into the existing client.`,
        );
      } else {
        setFeedback(errorText(err, OFFLINE));
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function bringIntoBranch(item: RegisteredElsewhere) {
    if (!accessToken) return;
    if (!bringReason.trim()) {
      setBringError("Say why this client is being seen at this branch.");
      return;
    }
    setBringing(true);
    setBringError(null);
    try {
      const row = await bringClientIntoBranch(accessToken, {
        kind: item.identifier_kind,
        value: item.identifier_value,
        reason: bringReason.trim(),
      });
      setDupMatches(null);
      setElsewhere([]);
      setBringReason("");
      selectClient(row);
      setFeedback(
        `${row.name} was registered at ${item.branch} and is now also seen here. Their record is shown below.`,
      );
    } catch (err) {
      setBringError(errorText(err, OFFLINE));
    } finally {
      setBringing(false);
    }
  }

  function chooseExistingClient(match: DuplicateMatch) {
    setDupMatches(null);
    setElsewhere([]);
    if (resolving) {
      // Merge the temporary record into this client on submit.
      const label = `${match.client.name} · ${match.client.citramac_number}`;
      setMergeTarget({ id: match.client.id, label });
      setFeedback(
        `Submit to merge this temporary record into ${label}. Its encounters and notes move to that client, and the emergency number stays linked to them.`,
      );
      return;
    }
    selectClient(match.client);
  }

  const submitText = editing
    ? "Save changes"
    : resolving
      ? mergeTarget
        ? "Merge into existing client"
        : "Confirm identity"
      : selected && selectedLabel
        ? SELECTED_SUBMIT
        : modeInfo.submit;
  const tempName =
    resolveTarget?.name.trim() || (resolveTarget ? "Temporary client (unnamed)" : "");
  const arrival = resolveRow?.emergency_arrival;
  const arrivalFacts = arrival
    ? [
        arrival.found_location && `Found / brought from: ${arrival.found_location}`,
        arrival.brought_by &&
          `Brought by: ${[
            arrival.brought_by.name,
            arrival.brought_by.relationship,
            arrival.brought_by.phone,
          ]
            .filter(Boolean)
            .join(" · ")}`,
        arrival.arrival_referral_info &&
          `Police / ambulance / referral: ${arrival.arrival_referral_info}`,
        arrival.identification_notes && `Identification notes: ${arrival.identification_notes}`,
      ].filter((fact): fact is string => Boolean(fact))
    : [];

  const textInput = (
    id: string,
    key: keyof RegForm,
    attrs: {
      type?: string;
      placeholder?: string;
      autoComplete?: string;
      name?: boolean;
      spell?: boolean;
    } = {},
  ) => (
    <input
      id={id}
      type={attrs.type ?? "text"}
      autoComplete={attrs.autoComplete}
      placeholder={attrs.placeholder}
      className={REG_INPUT}
      value={form[key] as string}
      autoCapitalize={attrs.name ? "words" : undefined}
      // Free text is spell-checked and autocorrected; names and numbers are not.
      spellCheck={attrs.spell ?? false}
      autoCorrect={attrs.spell ? "on" : "off"}
      onChange={(e) => set(key)(attrs.name ? capitalizeName(e.target.value) : e.target.value)}
    />
  );

  // POA verification (2026-12-21): the instrument is uploaded to the client's
  // record and a staff member confirms it. Local legal metadata, not
  // guardianship; nothing is sent to the HIE.
  const [poaBusy, setPoaBusy] = useState(false);
  const [poaError, setPoaError] = useState<string | null>(null);
  async function verifyPoa(file: File) {
    if (!accessToken || !selected) return;
    setPoaBusy(true);
    setPoaError(null);
    try {
      const attachment = await uploadRegistrationAttachment(accessToken, selected.id, file);
      setSelected(await setPowerOfAttorneyVerified(accessToken, selected.id, true, attachment.id));
    } catch (e) {
      setPoaError(errorText(e, "Couldn't verify the power of attorney."));
    } finally {
      setPoaBusy(false);
    }
  }
  async function withdrawPoa() {
    if (!accessToken || !selected) return;
    setPoaBusy(true);
    setPoaError(null);
    try {
      setSelected(await setPowerOfAttorneyVerified(accessToken, selected.id, false));
    } catch (e) {
      setPoaError(errorText(e, "Couldn't change the verification."));
    } finally {
      setPoaBusy(false);
    }
  }
  const poaPanel = () => {
    const saved = editing && selected?.next_of_kin_is_power_of_attorney;
    return (
      <div className={`${FULL_ROW} flex flex-col gap-2 text-[13px] text-ink-900`}>
        {!saved ? (
          <p className="text-ink-700">
            Save the next of kin as holding power of attorney, then upload the signed instrument
            here to verify it.
          </p>
        ) : selected?.next_of_kin_poa_verified ? (
          <p>
            Power of attorney verified
            {selected.next_of_kin_poa_verified_by && (
              <> by {selected.next_of_kin_poa_verified_by}</>
            )}
            {selected.next_of_kin_poa_verified_at && (
              <> on {formatDateTime(selected.next_of_kin_poa_verified_at)}</>
            )}
            {selected.next_of_kin_poa_attachment_name && (
              <> — document: {selected.next_of_kin_poa_attachment_name}</>
            )}
            .{" "}
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              disabled={poaBusy}
              onClick={() => void withdrawPoa()}
            >
              Remove verification
            </button>
          </p>
        ) : (
          <label className="flex flex-col gap-1">
            <span className="font-semibold">
              Upload the power of attorney instrument to verify it
            </span>
            <input
              type="file"
              accept="application/pdf,image/*"
              disabled={poaBusy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void verifyPoa(file);
                e.target.value = "";
              }}
            />
          </label>
        )}
        {poaError && <ErrorNote>{poaError}</ErrorNote>}
      </div>
    );
  };

  /** One structured address (PatientAddress): Kenya or international, its
   * required parts marked as the server checks them. */
  const addressFields = (
    prefix: string,
    title: string,
    key: "residential" | "postal",
    required: boolean,
  ) => {
    const draft = form[key];
    const postal = key === "postal";
    const setPart = (part: keyof AddressDraft) => (value: string) =>
      setForm((p) => ({ ...p, [key]: { ...p[key], [part]: value } }));
    const mark = required ? <RequiredMark /> : null;
    const rules = addressConfig?.country_rules[draft.country_code];
    const input = (id: string, part: keyof AddressDraft, placeholder?: string) => (
      <input
        id={id}
        type="text"
        className={REG_INPUT}
        placeholder={placeholder}
        value={draft[part]}
        spellCheck={false}
        autoCorrect="off"
        onChange={(e) => setPart(part)(e.target.value)}
      />
    );
    return (
      <>
        <fieldset className={FULL_ROW}>
          <legend className="mb-1 text-[13px] font-semibold text-ink-900">{title}</legend>
          <div className="flex flex-wrap gap-x-5 gap-y-2 text-[13px] text-ink-900">
            {(
              [
                ["LOCAL", postal ? "Kenya (P.O. Box)" : "Kenya"],
                ["INTERNATIONAL", "International"],
              ] as [AddressDraft["format"], string][]
            ).map(([value, text]) => (
              <label key={value} className="flex items-center gap-2">
                <input
                  type="radio"
                  name={`${prefix}-format`}
                  checked={draft.format === value}
                  onChange={() => setPart("format")(value)}
                />
                {text}
              </label>
            ))}
          </div>
        </fieldset>
        {draft.format === "LOCAL" ? (
          <>
            {postal ? (
              <>
                <RegField id={`${prefix}-po-box`} label={<>P.O. Box{mark}</>}>
                  {input(`${prefix}-po-box`, "po_box_number", "e.g. 12345")}
                </RegField>
                <RegField id={`${prefix}-postal-code`} label={<>Postal code{mark}</>}>
                  {input(`${prefix}-postal-code`, "postal_code", "e.g. 00100")}
                </RegField>
              </>
            ) : (
              <>
                <RegField id={`${prefix}-street`} label="Street / estate">
                  {input(`${prefix}-street`, "street_name")}
                </RegField>
                <RegField id={`${prefix}-building`} label="Building / house">
                  {input(`${prefix}-building`, "building_name")}
                </RegField>
              </>
            )}
            <RegField id={`${prefix}-city`} label={<>Town{mark}</>}>
              {input(`${prefix}-city`, "city")}
            </RegField>
            <RegField id={`${prefix}-county`} label={<>County{mark}</>}>
              <SelectChoices
                className={REG_SELECT}
                id={`${prefix}-county`}
                options={(addressConfig?.counties ?? KENYA_COUNTIES).map((c) => ({
                  code: c,
                  display: c,
                }))}
                placeholder="— select —"
                value={draft.county}
                onChange={setPart("county")}
              />
            </RegField>
          </>
        ) : (
          <>
            <RegField id={`${prefix}-street`} label={<>Street name{mark}</>}>
              {input(`${prefix}-street`, "street_name")}
            </RegField>
            <RegField id={`${prefix}-number`} label="Street number">
              {input(`${prefix}-number`, "street_number")}
            </RegField>
            <RegField id={`${prefix}-unit`} label="Unit / apartment">
              {input(`${prefix}-unit`, "unit")}
            </RegField>
            <RegField id={`${prefix}-city`} label={<>City{mark}</>}>
              {input(`${prefix}-city`, "city")}
            </RegField>
            <RegField
              id={`${prefix}-region`}
              label={<>State / province{rules?.region_required && mark}</>}
            >
              {input(`${prefix}-region`, "region")}
            </RegField>
            <RegField
              id={`${prefix}-zip`}
              label={<>ZIP / postal code{rules?.postal_code_required && mark}</>}
            >
              {input(`${prefix}-zip`, "postal_code")}
            </RegField>
            <RegField id={`${prefix}-country`} label={<>Country{mark}</>}>
              <SelectChoices
                className={REG_SELECT}
                id={`${prefix}-country`}
                options={countryOptions}
                placeholder={draft.country_name ? `${draft.country_name} — choose` : "— select —"}
                value={draft.country_code}
                onChange={(code) =>
                  setForm((p) => ({
                    ...p,
                    [key]: {
                      ...p[key],
                      country_code: code,
                      country_name: countryOptions.find((c) => c.code === code)?.display ?? "",
                    },
                  }))
                }
              />
            </RegField>
          </>
        )}
      </>
    );
  };

  // "Not applicable" only clears and locks the field on screen. Nothing is
  // stored for it: a saved "N/A" would become a false identifier on the record.
  const [unhcrNotApplicable, setUnhcrNotApplicable] = useState(false);
  const [shaNotApplicable, setShaNotApplicable] = useState(false);
  const optionalIdInput = (id: string, key: "unhcrNumber" | "shaMemberNumber") => {
    const value = key === "unhcrNumber" ? form.unhcrNumber : form.shaMemberNumber;
    const setNa = key === "unhcrNumber" ? setUnhcrNotApplicable : setShaNotApplicable;
    const na = (key === "unhcrNumber" ? unhcrNotApplicable : shaNotApplicable) && !value;
    return (
      <div className="flex flex-col gap-1.5">
        <input
          id={id}
          type="text"
          className={`${REG_INPUT} disabled:cursor-not-allowed disabled:opacity-60`}
          value={na ? "" : value}
          spellCheck={false}
          autoCorrect="off"
          placeholder={na ? "Not applicable" : undefined}
          disabled={na}
          onChange={(e) => set(key)(e.target.value)}
        />
        <label className="flex w-fit items-center gap-2 text-[13px] text-ink-700">
          <input
            type="checkbox"
            checked={na}
            onChange={(e) => {
              if (e.target.checked) set(key)("");
              setNa(e.target.checked);
            }}
          />
          Not applicable
        </label>
      </div>
    );
  };

  const phoneInput = (id: string, key: "phone" | "nokPhone" | "broughtByPhone") => (
    <PhoneInput
      id={id}
      className={REG_INPUT}
      autoComplete={key === "phone" ? "tel" : "off"}
      value={form[key]}
      onChange={set(key)}
    />
  );

  const ageField = (
    <RegField
      id="reg-age"
      label="Age (years)"
      tip="Calculated from date of birth, or enter an estimate."
    >
      <input
        id="reg-age"
        type="number"
        min={0}
        max={125}
        readOnly={Boolean(form.dob) && !emergency}
        className={`${REG_INPUT} read-only:!bg-surface-bg`}
        value={form.estimatedAge}
        onChange={(e) => set("estimatedAge")(e.target.value)}
      />
    </RegField>
  );

  return (
    <div
      className="mx-auto max-w-[1360px]"
      style={{ "--reg-accent": tone.accent } as CSSProperties}
    >
      <PageHeader
        eyebrow="Client registry"
        title={editing ? "Edit client details" : "New arrival"}
      />

      <Card className="!rounded-2xl" bodyClassName="p-5 min-[721px]:p-7">
        <div
          className="mb-6 inline-flex flex-wrap gap-1 rounded-xl border border-surface-border bg-surface-bg p-1"
          role="group"
          aria-label="Registration type"
        >
          {MODES.map((m) => {
            const pressed = (resolving ? "IDENTIFIED" : mode) === m.status;
            const locked = editing ? m.status !== mode : resolving && m.status !== "IDENTIFIED";
            return (
              <button
                key={m.status}
                type="button"
                aria-pressed={pressed}
                disabled={locked}
                onClick={() => changeMode(m.status)}
                className={`rounded-[9px] px-[18px] py-[9px] text-[14px] font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                  pressed
                    ? `${MODE_TONE[m.status].solid} shadow-[0_2px_6px_rgba(0,0,0,0.18)]`
                    : "text-ink-900 hover:bg-surface-card"
                }`}
              >
                {m.label}
              </button>
            );
          })}
        </div>
        {vs.error && <ErrorNote>{vs.error}</ErrorNote>}

        <form ref={formRef} noValidate onSubmit={onSubmit}>
          <p className="mb-3 text-[12px] text-ink-500">
            Fields marked <span className="font-semibold text-priority-red">*</span> are required.
          </p>
          {resolving ? (
            <div className="mb-3">
              {resolveError ? (
                <ErrorNote>{resolveError}</ErrorNote>
              ) : (
                <Callout role="status">
                  <strong>
                    Resolve identity
                    {resolveTarget ? ` — ${tempName} · ${resolveTarget.citramac_number}` : ""}
                  </strong>{" "}
                  This confirms the identity of an existing temporary record. It keeps the same
                  CITRAMAC ID and record, and does not open a new triage encounter.
                  {arrivalFacts.length > 0 && (
                    <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-ink-500">
                      {arrivalFacts.map((fact) => (
                        <li key={fact}>{fact}</li>
                      ))}
                    </ul>
                  )}
                </Callout>
              )}
            </div>
          ) : editing ? (
            <div className="mb-3">
              {editError ? (
                <ErrorNote>{editError}</ErrorNote>
              ) : selected ? (
                <Callout role="status">
                  <strong>
                    Editing {selected.name} · {selected.citramac_number}
                  </strong>{" "}
                  Saving updates this client’s registration details only. It does not open a triage
                  encounter, and earlier records keep the details they were made with.
                </Callout>
              ) : (
                <p className="text-[13px] text-ink-500">Loading the client’s details…</p>
              )}
            </div>
          ) : (
            <>
              {!emergency && (
                <div className="mb-6">
                  <h3 className="text-base font-semibold text-ink-900">
                    <Tip tip="Search first to avoid a duplicate record. Names in any order; phone in any format (07…, +254…), national ID or CITRAMAC ID. Front Desk sees registration details only, never clinical notes.">
                      <span className={TIP_CUE}>Find an existing client</span>
                    </Tip>
                  </h3>
                  <div className="relative mt-3 min-w-0">
                    <label htmlFor="client-search" className="sr-only">
                      Search client registry
                    </label>
                    <Search
                      aria-hidden
                      className="pointer-events-none absolute left-3.5 top-3 h-[18px] w-[18px] text-ink-500"
                    />
                    <input
                      id="client-search"
                      type="search"
                      autoComplete="off"
                      placeholder="Name, phone, national ID or CITRAMAC ID"
                      className={`${REG_INPUT} !h-[46px] !bg-surface-bg !pl-11`}
                      value={query}
                      onChange={(e) => onSearch(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") e.preventDefault();
                      }}
                    />
                  </div>
                  {searchError && (
                    <p role="alert" className="mt-1.5 text-xs text-priority-red">
                      {searchError}
                    </p>
                  )}
                  {results && (
                    <div
                      className="mt-1.5 overflow-hidden rounded-[7px] border border-surface-border bg-surface-card"
                      aria-live="polite"
                    >
                      {results.length ? (
                        results.map((row) => (
                          <div
                            key={row.id}
                            className="flex items-center gap-2 border-b border-surface-border last:border-b-0"
                          >
                            <button
                              type="button"
                              onClick={() =>
                                row.is_temporary ? beginResolution(row) : selectClient(row)
                              }
                              className="flex min-w-0 flex-1 items-center justify-between gap-2.5 bg-surface-card px-2.5 py-[9px] text-left text-ink-900 hover:bg-surface-bg"
                            >
                              <span className="min-w-0">
                                <strong className="block text-[13px]">{row.name}</strong>
                                <span className="mt-1 block break-words text-xs text-ink-500">
                                  {[
                                    row.citramac_number,
                                    row.phone || "Phone not recorded",
                                    row.date_of_birth || "DOB not recorded",
                                    row.identity_label,
                                  ]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </span>
                              </span>
                              <Tag>{row.is_temporary ? "Resolve identity" : "Load details"}</Tag>
                            </button>
                            {!row.is_temporary &&
                              (row.in_care ? (
                                <span className="shrink-0 px-2.5 text-xs text-ink-500">
                                  In care
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  className={`${BTN} ${BTN_SM} mr-2 shrink-0`}
                                  disabled={startingEpisode !== null}
                                  onClick={() => void startEpisode(row)}
                                >
                                  {startingEpisode === row.id
                                    ? "Starting…"
                                    : "Start episode of care"}
                                </button>
                              ))}
                          </div>
                        ))
                      ) : (
                        <p className="p-2.5 text-xs text-ink-500">
                          No matching client found. Check the details or continue with a new
                          registration.
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {selected && (
                <Callout role="status" className="mb-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong>
                        {selected.name} · {selected.citramac_number}
                      </strong>{" "}
                      <span>
                        Saved registration details loaded. Correct them and use “Save details only”,
                        or send to triage — that creates a new encounter; it does not reopen an
                        earlier one.
                      </span>
                    </div>
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={clearSelection}
                    >
                      Clear selection
                    </button>
                  </div>
                </Callout>
              )}
            </>
          )}

          {emergency ? (
            <RegSection
              title="Emergency — identity unknown"
              tip="Use when distress, altered consciousness, confusion, intoxication, psychosis, injury or another emergency prevents normal registration. Record what is available; never delay urgent care. A temporary client ID is assigned automatically; when identity becomes known, update this record so all encounters stay connected."
            >
              {ageField}
              <RegField id="reg-apparent-sex" label="Apparent sex">
                <SelectChoices
                  className={REG_SELECT}
                  id="reg-apparent-sex"
                  options={vs.options("apparent-sex")}
                  placeholder="— select —"
                  value={form.apparentSex}
                  onChange={set("apparentSex")}
                />
              </RegField>
              <RegField id="reg-arrival-at" label="Arrival / contact date & time">
                <input
                  id="reg-arrival-at"
                  type="text"
                  readOnly
                  className={`${REG_INPUT} !bg-surface-bg`}
                  value={formatDateTime(openedAt)}
                  aria-describedby="reg-arrival-at-note"
                />
                <span id="reg-arrival-at-note" className="text-[11px] text-ink-500">
                  Recorded automatically when the record is saved.
                </span>
              </RegField>
              <RegField
                id="reg-description"
                label="Physical description & clothing"
                className={FULL_ROW}
              >
                <AutoResizeTextarea
                  id="reg-description"
                  rows={2}
                  maxLength={255}
                  placeholder="Approximate build, hair, distinguishing marks, clothing"
                  value={form.description}
                  onChange={(e) => set("description")(e.target.value)}
                />
              </RegField>
              <RegField
                id="reg-found-location"
                label="Where the person was found or brought from"
                className="min-[901px]:col-span-2"
              >
                {textInput("reg-found-location", "foundLocation", { spell: true })}
              </RegField>
              <RegField id="reg-brought-by-name" label="Person who brought / referred them — name">
                {textInput("reg-brought-by-name", "broughtByName", { name: true })}
              </RegField>
              <RegField id="reg-brought-by-relationship" label="Relationship to client">
                <SelectChoices
                  className={REG_SELECT}
                  id="reg-brought-by-relationship"
                  options={vs.options("brought-by-relationship")}
                  placeholder="— select —"
                  value={form.broughtByRelationship}
                  onChange={set("broughtByRelationship")}
                />
              </RegField>
              <RegField id="reg-brought-by-phone" label="Contact phone">
                {phoneInput("reg-brought-by-phone", "broughtByPhone")}
              </RegField>
              <RegField id="reg-brought-by-id" label="Identifier / ID of that person">
                {textInput("reg-brought-by-id", "broughtById")}
              </RegField>
              <RegField
                id="reg-brought-by-address"
                label="Address of that person"
                className="min-[901px]:col-span-2"
              >
                {textInput("reg-brought-by-address", "broughtByAddress", { spell: true })}
              </RegField>
              <RegField
                id="reg-arrival-referral"
                label="Police / ambulance / referral information"
                className={FULL_ROW}
              >
                <AutoResizeTextarea
                  id="reg-arrival-referral"
                  rows={2}
                  placeholder="e.g. OB number, ambulance crew, referring facility"
                  value={form.arrivalReferralInfo}
                  onChange={(e) => set("arrivalReferralInfo")(e.target.value)}
                />
              </RegField>
              <RegField
                id="reg-identification-notes"
                label="How can this person currently be identified?"
                className={FULL_ROW}
              >
                <AutoResizeTextarea
                  id="reg-identification-notes"
                  rows={2}
                  placeholder="Names they respond to, belongings, documents found, who might know them"
                  value={form.identificationNotes}
                  onChange={(e) => set("identificationNotes")(e.target.value)}
                />
              </RegField>
              <RegField id="reg-allergy-status" label="Allergy status">
                <SelectChoices
                  className={REG_SELECT}
                  id="reg-allergy-status"
                  options={vs.options("emergency-allergy-status")}
                  value={allergyStatus}
                  onChange={set("allergyStatus")}
                />
              </RegField>
              {showAllergyDetails && (
                <RegField
                  id="reg-allergy-details"
                  label="Known allergy details / reaction"
                  className="min-[901px]:col-span-2"
                >
                  {textInput("reg-allergy-details", "allergyDetails", { spell: true })}
                </RegField>
              )}
            </RegSection>
          ) : (
            <>
              <RegSection title="Identity">
                {(identified || resolving) && (
                  <>
                    <RegField
                      id="reg-first-name"
                      error={firstNameError}
                      label={
                        <>
                          First name
                          <RequiredMark />
                        </>
                      }
                    >
                      <input
                        ref={firstNameRef}
                        id="reg-first-name"
                        type="text"
                        autoComplete="given-name"
                        autoCapitalize="words"
                        spellCheck={false}
                        autoCorrect="off"
                        required
                        className={REG_INPUT}
                        aria-invalid={firstNameError ? true : undefined}
                        value={form.firstName}
                        onChange={(e) => {
                          setFirstNameError(null);
                          set("firstName")(capitalizeName(e.target.value));
                        }}
                      />
                    </RegField>
                    <RegField
                      id="reg-last-name"
                      error={lastNameError}
                      label={
                        <>
                          Last name
                          {!lastNameOptional && <RequiredMark />}
                        </>
                      }
                    >
                      <input
                        ref={lastNameRef}
                        id="reg-last-name"
                        type="text"
                        autoComplete="family-name"
                        autoCapitalize="words"
                        spellCheck={false}
                        autoCorrect="off"
                        required={!lastNameOptional}
                        className={REG_INPUT}
                        aria-invalid={lastNameError ? true : undefined}
                        value={form.lastName}
                        onChange={(e) => {
                          setLastNameError(null);
                          set("lastName")(capitalizeName(e.target.value));
                        }}
                      />
                    </RegField>
                  </>
                )}
                {!identified && !resolving && (
                  <RegField
                    id="reg-description"
                    error={descriptionError}
                    label={
                      <>
                        Observed description / temporary alias
                        <RequiredMark />
                      </>
                    }
                  >
                    <input
                      ref={descriptionRef}
                      id="reg-description"
                      type="text"
                      required
                      maxLength={255}
                      placeholder="Brief description or reported temporary alias"
                      className={REG_INPUT}
                      aria-invalid={descriptionError ? true : undefined}
                      value={form.description}
                      onChange={(e) => {
                        setDescriptionError(null);
                        set("description")(e.target.value);
                      }}
                    />
                  </RegField>
                )}
                <RegField id="reg-preferred-name" label="Preferred name">
                  {textInput("reg-preferred-name", "preferredName", { name: true })}
                </RegField>
                <RegField id="reg-pronouns" label="Pronouns">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-pronouns"
                    options={vs.options("pronouns")}
                    placeholder="— select —"
                    value={form.pronouns}
                    onChange={set("pronouns")}
                  />
                </RegField>
                <RegField
                  id="reg-dob"
                  label={<>Date of birth{coreRequired && <RequiredMark />}</>}
                  tip="Not known? Leave it blank and enter an estimated age."
                >
                  <DateInput
                    id="reg-dob"
                    max={todayIso()}
                    className={REG_INPUT}
                    value={form.dob}
                    onChange={(e) => onDobChange(e.target.value)}
                  />
                </RegField>
                {ageField}
                <RegField id="reg-sex" label={<>Sex{coreRequired && <RequiredMark />}</>}>
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-sex"
                    options={vs.options("sex")}
                    placeholder="— select —"
                    value={form.sex}
                    onChange={set("sex")}
                  />
                </RegField>
                <RegField
                  id="reg-phone"
                  label={<>Mobile phone{coreRequired && <RequiredMark />}</>}
                >
                  {phoneInput("reg-phone", "phone")}
                </RegField>
                <RegField id="reg-id-type" label="ID / passport (where available)">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-id-type"
                    options={vs.options("id-document-type")}
                    placeholder="— select —"
                    value={form.idType}
                    onChange={set("idType")}
                  />
                </RegField>
                {documentNumberLabel && (
                  <RegField id="reg-document-number" label={documentNumberLabel}>
                    {textInput("reg-document-number", "documentNumber")}
                  </RegField>
                )}
                <RegField id="reg-unhcr" label="UNHCR number (refugees / asylum-seekers)">
                  {optionalIdInput("reg-unhcr", "unhcrNumber")}
                </RegField>
                <RegField id="reg-sha-member" label="SHA member number (if known)">
                  {optionalIdInput("reg-sha-member", "shaMemberNumber")}
                </RegField>
              </RegSection>

              <RegSection
                title="Address"
                tip="A Kenya address by PO Box, town and county, or an international street address. No fixed abode is a valid answer."
              >
                <fieldset className={FULL_ROW}>
                  <legend className="sr-only">Address</legend>
                  <div className="flex flex-wrap gap-x-5 gap-y-2 text-[13px] font-semibold text-ink-900">
                    {(
                      [
                        ["PARTS", "Address"],
                        ["NONE", NO_FIXED_ABODE],
                        ...(form.addressMode === "" ? [["", "As recorded"]] : []),
                      ] as [RegForm["addressMode"], string][]
                    ).map(([value, text]) => (
                      <label key={value || "recorded"} className="flex items-center gap-2">
                        <input
                          type="radio"
                          name="reg-address-mode"
                          checked={form.addressMode === value}
                          onChange={() => setForm((p) => ({ ...p, addressMode: value }))}
                        />
                        {text}
                      </label>
                    ))}
                  </div>
                </fieldset>
                {form.addressMode === "" && (
                  <p className={`${FULL_ROW} text-[13px] text-ink-700`}>
                    Recorded as: {form.address}. Choose “Address” to record it in parts.
                  </p>
                )}
                {form.addressMode === "PARTS" && (
                  <>
                    {addressFields("reg-res", "Residential address", "residential", coreRequired)}
                    <label
                      className={`${FULL_ROW} flex items-center gap-2 text-[13px] font-semibold text-ink-900`}
                    >
                      <input
                        type="checkbox"
                        checked={form.postalEnabled}
                        onChange={(e) =>
                          setForm((p) => ({
                            ...p,
                            postalEnabled: e.target.checked,
                            postal:
                              e.target.checked && !p.postalEnabled
                                ? {
                                    ...emptyAddressDraft(),
                                    city: p.residential.city,
                                    county: p.residential.county,
                                  }
                                : p.postal,
                          }))
                        }
                      />
                      Add a postal address (P.O. Box)
                    </label>
                    {form.postalEnabled &&
                      addressFields("reg-post", "Postal address", "postal", true)}
                  </>
                )}
              </RegSection>

              <RegSection title="Next of kin / emergency contact">
                <RegField
                  id="reg-nok"
                  label={
                    <>
                      Next of kin / emergency contact — name
                      {coreRequired && <RequiredMark />}
                    </>
                  }
                >
                  {textInput("reg-nok", "nextOfKin", { name: true })}
                </RegField>
                <RegField
                  id="reg-nok-phone"
                  label={<>Next of kin — phone{coreRequired && <RequiredMark />}</>}
                >
                  {phoneInput("reg-nok-phone", "nokPhone")}
                </RegField>
                <RegField id="reg-nok-relationship" label="Next of kin — relationship">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-nok-relationship"
                    options={vs.options("next-of-kin-relationship")}
                    placeholder="— select —"
                    value={form.nokRelationship}
                    onChange={set("nokRelationship")}
                  />
                </RegField>
                {nokOther && (
                  <RegField
                    id="reg-nok-relationship-detail"
                    label={
                      <>
                        Relationship — please specify
                        {coreRequired && <RequiredMark />}
                      </>
                    }
                  >
                    {textInput("reg-nok-relationship-detail", "nokRelationshipDetail", {
                      spell: true,
                      placeholder: "e.g. pastor, employer, colleague",
                    })}
                  </RegField>
                )}
                <div
                  className={`${FULL_ROW} flex min-w-0 flex-wrap gap-x-6 gap-y-2 text-[13px] text-ink-900`}
                >
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.nokGuardian}
                      onChange={(e) => setForm((p) => ({ ...p, nokGuardian: e.target.checked }))}
                    />
                    This person is the client’s legal guardian
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.nokMayInform}
                      onChange={(e) => setForm((p) => ({ ...p, nokMayInform: e.target.checked }))}
                    />
                    Client agrees this person may be told about their care
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.nokAttorney}
                      onChange={(e) => setForm((p) => ({ ...p, nokAttorney: e.target.checked }))}
                    />
                    This person holds the client’s power of attorney
                  </label>
                </div>
                {form.nokAttorney && poaPanel()}
                {form.nokGuardian && (
                  <RegField id="reg-guardian-status" label="Guardian legal status / authority">
                    {textInput("reg-guardian-status", "guardianStatus", { spell: true })}
                  </RegField>
                )}
              </RegSection>

              <RegSection
                title="Social & personal details"
                tip="Ask only what the client is comfortable sharing."
                optional
              >
                <RegField id="reg-disability" label="Living with a disability">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-disability"
                    options={vs.options("disability-status")}
                    placeholder="— select —"
                    value={form.disability}
                    onChange={set("disability")}
                  />
                </RegField>
                {showDisabilityDetails && (
                  <RegField
                    id="reg-disability-details"
                    label="Disability / support needs"
                    className="min-[901px]:col-span-2"
                  >
                    {textInput("reg-disability-details", "disabilityDetails", { spell: true })}
                  </RegField>
                )}
                <RegField id="reg-employment" label="Employment status">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-employment"
                    options={vs.options("employment-status")}
                    placeholder="— select —"
                    value={form.employment}
                    onChange={set("employment")}
                  />
                </RegField>
                {showOccupation && (
                  <RegField id="reg-occupation" label="Occupation">
                    {textInput("reg-occupation", "occupation", { spell: true })}
                  </RegField>
                )}
                <RegField id="reg-marital" label="Marital status">
                  <SelectChoices
                    className={REG_SELECT}
                    id="reg-marital"
                    options={vs.options("marital-status")}
                    placeholder="— select —"
                    value={form.marital}
                    onChange={set("marital")}
                  />
                </RegField>
              </RegSection>

              {!resolving && (
                <RegSection
                  title="Referral and payment"
                  tip="Allergies are asked by the nurse at triage, not at registration."
                >
                  <RegField id="reg-referral" label="Referral source">
                    {textInput("reg-referral", "referral", {
                      spell: true,
                      placeholder: "e.g. self, GP, family, police, court",
                    })}
                  </RegField>
                  <RegField
                    id="reg-payer"
                    label="Payer / insurance"
                    tip="Optional. Never blocks care."
                  >
                    <SelectChoices
                      className={REG_SELECT}
                      id="reg-payer"
                      options={vs.options("payer")}
                      placeholder="— select —"
                      value={form.payer}
                      onChange={set("payer")}
                    />
                  </RegField>
                  {hasPrivateInsurer(form.payer) && (
                    <RegField
                      id="reg-private-insurer"
                      label="Private insurer"
                      tip="Services are charged at this insurer's rate where the facility has set one."
                    >
                      <SelectChoices
                        className={REG_SELECT}
                        id="reg-private-insurer"
                        options={insurerOptions}
                        placeholder="— select —"
                        value={form.insurer}
                        onChange={set("insurer")}
                      />
                    </RegField>
                  )}
                  <fieldset className={`min-w-0 ${FULL_ROW}`}>
                    <legend className="text-base font-semibold text-ink-900">
                      Privacy &amp; sharing
                    </legend>
                    {hieWording === null && (
                      <Callout tone="warning" role="status" className="mt-3">
                        Your Org Admin hasn&rsquo;t set the facility&rsquo;s data-sharing wording
                        (Consent wording), so these questions can&rsquo;t be asked yet. Nothing is
                        shared with the HIE until a decision is recorded.
                      </Callout>
                    )}
                    {hieWording && (
                      <div className="mt-4 overflow-hidden rounded-[14px] border border-surface-border">
                        <blockquote className="whitespace-pre-wrap border-b border-surface-border bg-surface-bg px-[18px] py-3 text-[13px] leading-relaxed text-ink-900">
                          {hieWording.text}
                          <span className="mt-1 block text-[11px] text-ink-500">
                            Facility wording · version {hieWording.version}
                          </span>
                        </blockquote>
                        <div className="grid min-[701px]:grid-cols-2">
                          {CONSENT_FIELDS.map(({ key, title, label, sensitive }, index) => {
                            const value = consent[key];
                            const status = CONSENT_STATUS[value] ?? CONSENT_STATUS.NOT_ASKED;
                            const options = vs
                              .options("hie-consent-decision")
                              .filter(
                                (o) =>
                                  o.code !== "NOT_ASKED" &&
                                  !(key === "family" && o.code === "RESTRICTED"),
                              );
                            return (
                              <div
                                key={key}
                                role="radiogroup"
                                aria-labelledby={`reg-consent-${key}`}
                                className={`flex flex-col gap-3 border-surface-border px-[18px] py-4 ${
                                  index < CONSENT_FIELDS.length - 1 ? "border-b" : ""
                                } ${index % 2 === 0 ? "min-[701px]:border-r" : ""} ${
                                  index >= CONSENT_FIELDS.length - 2 ? "min-[701px]:border-b-0" : ""
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2.5">
                                  <div className="min-w-0">
                                    <h4
                                      id={`reg-consent-${key}`}
                                      className="text-[14px] font-semibold text-ink-900"
                                    >
                                      <Tip tip={label}>
                                        <span className={TIP_CUE}>{title}</span>
                                      </Tip>
                                      {sensitive && (
                                        <span className="ml-1.5 rounded-full bg-status-amber-tint px-[7px] py-px text-[11px] font-semibold text-status-amber">
                                          Sensitive
                                        </span>
                                      )}
                                    </h4>
                                  </div>
                                  <span
                                    className={`flex-none whitespace-nowrap rounded-full px-2.5 py-[3px] text-xs font-semibold ${status.tone}`}
                                  >
                                    {key === "family" ? status.family : status.label}
                                  </span>
                                </div>
                                <div className="flex overflow-hidden rounded-[10px] border border-surface-border">
                                  {options.map((o) => {
                                    const checked = value === o.code;
                                    return (
                                      <label
                                        key={o.code}
                                        className="relative flex-1 cursor-pointer border-r border-surface-border last:border-r-0"
                                      >
                                        <input
                                          type="radio"
                                          name={`reg-consent-${key}`}
                                          value={o.code}
                                          checked={checked}
                                          onChange={() =>
                                            setConsent((prev) => ({
                                              ...prev,
                                              [key]: o.code as ConsentDecision,
                                            }))
                                          }
                                          className="peer absolute inset-0 cursor-pointer opacity-0"
                                        />
                                        <span
                                          className={`block px-1.5 py-[9px] text-center text-[13px] font-medium peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:-outline-offset-2 peer-focus-visible:outline-brand-green ${
                                            checked
                                              ? CONSENT_STATUS[o.code].solid
                                              : "text-ink-500 hover:bg-surface-bg"
                                          }`}
                                        >
                                          {o.code === "RESTRICTED"
                                            ? "This facility only"
                                            : o.display}
                                        </span>
                                      </label>
                                    );
                                  })}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                        <p className="border-t border-surface-border bg-surface-bg px-[18px] py-3 text-[13px] text-ink-500">
                          Nothing is sent to the HIE until the client says Yes. Saying No never
                          affects their care.
                        </p>
                      </div>
                    )}
                  </fieldset>
                  <div className={`min-w-0 ${FULL_ROW}`}>
                    <AppointmentMessagesFields
                      value={appointmentMessages}
                      onChange={setAppointmentMessages}
                    />
                  </div>
                </RegSection>
              )}
            </>
          )}

          {dupMatches && (
            <div role="alert" className="mt-3">
              <Callout>
                <div className="w-full">
                  <strong>
                    {dupMatches.some((m) => m.match === "exact") || elsewhere.length
                      ? "This person is already registered."
                      : resolving
                        ? "This person may already be registered — merge rather than keep two records."
                        : "Possible existing client."}
                  </strong>
                  <ul className="mt-1.5 space-y-1">
                    {dupMatches.map((m) => (
                      <li key={m.client.id} className="flex flex-wrap items-center gap-2">
                        <span>
                          {m.client.name} · {m.client.citramac_number} — {m.reason}
                        </span>
                        <button
                          type="button"
                          className={BTN_SM}
                          onClick={() => chooseExistingClient(m)}
                        >
                          {resolving ? "Merge into this client" : "Use this record"}
                        </button>
                      </li>
                    ))}
                  </ul>
                  {elsewhere.map((item) => (
                    <div key={item.patient_id} className="mt-2">
                      <p>
                        {item.reason}: registered at <strong>{item.branch}</strong>. Bring them into
                        this branch to use their record — don&apos;t register them again.
                      </p>
                      <RegField
                        id={`reg-bring-reason-${item.patient_id}`}
                        label={
                          <>
                            Why is this client being seen at this branch?
                            <RequiredMark />
                          </>
                        }
                        error={bringError}
                        className="mt-2"
                      >
                        <AutoResizeTextarea
                          id={`reg-bring-reason-${item.patient_id}`}
                          rows={2}
                          placeholder="e.g. Transferred from the other branch for inpatient care"
                          value={bringReason}
                          onChange={(e) => {
                            setBringReason(e.target.value);
                            setBringError(null);
                          }}
                        />
                      </RegField>
                      <button
                        type="button"
                        className={`${BTN_SM} mt-2`}
                        disabled={bringing}
                        onClick={() => void bringIntoBranch(item)}
                      >
                        {bringing ? "Bringing in…" : "Bring into this branch"}
                      </button>
                    </div>
                  ))}
                  {!dupMatches.some((m) => m.match === "exact") && !elsewhere.length && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} mt-2`}
                      onClick={() => {
                        setConfirmedNew(true);
                        setDupMatches(null);
                      }}
                    >
                      This is a different person — continue
                    </button>
                  )}
                </div>
              </Callout>
            </div>
          )}
          <div role="alert" aria-live="polite" className={feedback ? "mt-3" : ""}>
            {feedback && <Callout>{feedback}</Callout>}
          </div>
          {resolving && mergeTarget && (
            <RegField
              id="reg-merge-reason"
              label={
                <>
                  How do you know this is the same person?
                  <RequiredMark />
                </>
              }
              error={mergeReasonError}
              className="mt-3"
            >
              <AutoResizeTextarea
                id="reg-merge-reason"
                ref={mergeReasonRef}
                rows={2}
                required
                placeholder="e.g. National ID card seen, matches the existing record; recognised by their sister"
                value={mergeReason}
                onChange={(e) => {
                  setMergeReason(e.target.value);
                  setMergeReasonError(null);
                }}
              />
            </RegField>
          )}
          <div role="status" aria-live="polite" className={saved ? "mt-3" : ""}>
            {saved && <Callout tone="success">{saved}</Callout>}
          </div>
          <div className="mt-7 flex flex-wrap items-center gap-3 border-t border-surface-border pt-6">
            <button
              type="button"
              className={`${BTN_GHOST} !rounded-full !px-6 !py-[11px] !text-[14px]`}
              onClick={() => {
                if (editing && editId) {
                  navigate(clientRecordPath(editId, "snapshot"));
                  return;
                }
                navigate("/clinical");
              }}
            >
              Cancel
            </button>
            {!editing && !resolving && selected && selected.identity_status === "IDENTIFIED" && (
              <button
                type="button"
                className={`${BTN_GHOST} !rounded-full !px-6 !py-[11px] !text-[14px]`}
                disabled={submitting}
                onClick={() => void saveDetails()}
              >
                Save details only
              </button>
            )}
            <button
              type="submit"
              className={`${BTN} !rounded-full !border-[var(--reg-accent)] !bg-[var(--reg-accent)] !px-6 !py-[11px] !text-[14px] hover:brightness-90 ${
                mode === "IDENTIFIED" || resolving ? "" : "!text-on-status"
              }`}
              disabled={submitting || (resolving && !resolveTarget) || (editing && !selected)}
            >
              {submitText}
            </button>
          </div>
        </form>
      </Card>
    </div>
  );
}
