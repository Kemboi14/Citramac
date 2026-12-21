import { useEffect, useState, type FormEvent } from "react";
import { useAuth } from "../../../../auth/useAuth";
import {
  addIntakeAllergy,
  getIntakeAllergy,
  updateAllergyRecord,
  updateIntakeAllergy,
  verifyAllergy,
  type AllergyType,
  type IntakeAllergy,
  type IntakeAllergyRecord,
} from "../../../../lib/carePathwayApi";
import { searchDrugIndex, type DrugIndexEntry } from "../../../../lib/pharmacyApi";
import { formatDateTime } from "../../shared/format";
import { BTN, BTN_GHOST, BTN_SM, INTAKE_LABEL, INPUT } from "../../shared/styles";
import { Callout, ErrorNote, SelectChoices, Tag } from "../../shared/ui";
import type { ValueSetsApi } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";
import { AllergyTable } from "./AllergyTable";
import { DialogFrame, SuspectedAllergyDialog } from "./SuspectedAllergyDialog";

const STATUSES: { code: IntakeAllergy["status"]; label: string }[] = [
  { code: "UNKNOWN", label: "Allergy status unknown" },
  { code: "NONE", label: "No known allergies" },
  { code: "SUSPECTED", label: "Suspected allergy" },
  { code: "ACTIVE_ALLERGIES", label: "Known allergy / reaction" },
];

/** Section 6 — the one allergy record (INT-06, DATA-04). Carried forward from
 * Registration and confirmed or updated here, never re-asked. Removing a reaction
 * resolves or refutes it; nothing is deleted. */
export function AllergySection({
  patientId,
  vs,
  onChanged,
  thirdParty = false,
}: {
  patientId: string;
  vs: ValueSetsApi;
  onChanged: () => void;
  /** At triage, someone other than the client is giving the information: what is
   * added is kept unconfirmed for the clinician at intake (meeting 2026-12-18). */
  thirdParty?: boolean;
}) {
  const { accessToken } = useAuth();
  const [data, setData] = useState<IntakeAllergy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [suspecting, setSuspecting] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getIntakeAllergy(accessToken, patientId)
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load allergies.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, patientId]);

  async function run(action: (token: string) => Promise<IntakeAllergy>) {
    if (!accessToken || busy) return;
    setBusy(true);
    setError(null);
    try {
      setData(await action(accessToken));
      onChanged();
    } catch (e) {
      setError(errorText(e, "Couldn't save the allergy change."));
    } finally {
      setBusy(false);
    }
  }

  if (!data)
    return error ? (
      <ErrorNote>{error}</ErrorNote>
    ) : (
      <p className="text-[13px] text-ink-500">Loading…</p>
    );

  const edit = (record: IntakeAllergyRecord, body: Parameters<typeof updateAllergyRecord>[2]) =>
    void run((token) => updateAllergyRecord(token, record.id, body));
  const live = data.records.some(
    (r) => r.clinical_status === "ACTIVE" && r.verification_status !== "REFUTED",
  );
  const showTable = data.status === "ACTIVE_ALLERGIES" || data.records.length > 0;
  const saved = (next: IntakeAllergy) => {
    setData(next);
    onChanged();
  };

  return (
    <div className="flex flex-col gap-4">
      <ErrorNote>{error}</ErrorNote>

      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Allergy status</span>
          <div
            id="intake-allergy-status"
            tabIndex={-1}
            role="group"
            aria-label="Allergy status"
            className="inline-flex flex-wrap overflow-hidden rounded-lg border border-surface-border"
          >
            {STATUSES.map((s, i) => (
              <button
                key={s.code}
                type="button"
                aria-pressed={data.status === s.code}
                className={`px-3.5 py-2 text-[13px] font-semibold ${
                  i > 0 ? "border-l border-surface-border" : ""
                } ${
                  data.status === s.code
                    ? "bg-brand-green-tint text-brand-green-dark"
                    : "bg-surface-card text-ink-700 hover:bg-surface-bg"
                }`}
                onClick={() => {
                  if (s.code === "SUSPECTED") return setSuspecting(true);
                  if (s.code === "ACTIVE_ALLERGIES" && !live) return setAdding(true);
                  if (data.status !== s.code)
                    void run((t) => updateIntakeAllergy(t, patientId, { status: s.code }));
                }}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>
        <label className="flex w-full max-w-[260px] flex-col gap-1">
          <span className={INTAKE_LABEL}>Source of information</span>
          <SelectChoices
            options={vs.options("allergy-info-source")}
            placeholder="Select"
            value={data.info_source}
            onChange={(code) =>
              void run((t) => updateIntakeAllergy(t, patientId, { info_source: code }))
            }
          />
        </label>
      </div>

      {!thirdParty &&
        data.info_source === "THIRD_PARTY_REPORT" &&
        !data.confirmed_at &&
        data.status !== "UNKNOWN" && (
          <Callout tone="warning">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                This allergy information was given by someone other than the client. Confirm it with
                the client.
              </span>
              <button
                type="button"
                className={`${BTN} ${BTN_SM}`}
                disabled={busy}
                onClick={() =>
                  void run((t) =>
                    updateIntakeAllergy(t, patientId, {
                      confirm: true,
                      info_source: "CLIENT_REPORT",
                    }),
                  )
                }
              >
                Confirmed with the client
              </button>
            </div>
          </Callout>
        )}
      {data.status === "UNKNOWN" && (
        <Callout tone="warning">
          Allergy status unknown — prescribing stays locked until it is recorded.
        </Callout>
      )}
      {data.records.some((r) => r.verification_status === "UNCONFIRMED" && !r.suspected) && (
        <Callout tone="warning">
          A client-reported allergy is not yet confirmed. Confirm it before prescribing.
        </Callout>
      )}

      {showTable && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-[13px] font-bold text-ink-900">Recorded allergies</h3>
            <div className="flex flex-wrap items-center gap-2">
              {data.confirmed_at && (
                <span className="text-[12px] text-ink-500">
                  Confirmed {formatDateTime(data.confirmed_at)}
                  {data.confirmed_by ? ` · ${data.confirmed_by}` : ""}
                </span>
              )}
              {data.status === "ACTIVE_ALLERGIES" && (
                <button
                  type="button"
                  className={`${BTN_GHOST} ${BTN_SM}`}
                  onClick={() =>
                    void run((t) => updateIntakeAllergy(t, patientId, { confirm: true }))
                  }
                >
                  Confirm unchanged
                </button>
              )}
              <button type="button" className={`${BTN} ${BTN_SM}`} onClick={() => setAdding(true)}>
                Add allergy
              </button>
            </div>
          </div>
          <AllergyTable
            records={data.records}
            vs={vs}
            onCriticality={(r, code) => edit(r, { criticality: code })}
            substanceExtra={(r) =>
              r.review ? null : (
                <IngredientCode
                  substance={r.substance}
                  code={r.substance_code}
                  display={r.substance_code_display}
                  onChange={(code) => edit(r, { substance_code: code })}
                />
              )
            }
            actions={(r) =>
              r.suspected && r.review ? (
                <span className="text-[12px] text-ink-500">Reviewer: {r.review.reviewer}</span>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {r.verification_status === "UNCONFIRMED" && (
                    <button
                      type="button"
                      className={`${BTN} ${BTN_SM}`}
                      onClick={() => void run((t) => verifyAllergy(t, r.id, "CONFIRMED"))}
                    >
                      Confirm
                    </button>
                  )}
                  {r.clinical_status === "RESOLVED" ? (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => edit(r, { status: "ACTIVE" })}
                    >
                      Re-activate
                    </button>
                  ) : removing === r.id ? (
                    <select
                      className={`${INPUT} min-w-[180px]`}
                      aria-label={`Remove ${r.substance}`}
                      autoFocus
                      value=""
                      onBlur={() => setRemoving(null)}
                      onChange={(e) => {
                        setRemoving(null);
                        if (e.target.value)
                          edit(r, { status: e.target.value as "RESOLVED" | "REFUTED" });
                      }}
                    >
                      <option value="">Remove because…</option>
                      <option value="RESOLVED">No longer applies</option>
                      <option value="REFUTED">Not this reaction</option>
                    </select>
                  ) : (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => setRemoving(r.id)}
                    >
                      Remove
                    </button>
                  )}
                </div>
              )
            }
          />
          <p className="text-[12px] text-ink-500">
            An allergy blocks prescribing a matching medicine; an intolerance, ADR or suspected
            allergy warns.
          </p>
        </div>
      )}

      {suspecting && (
        <SuspectedAllergyDialog
          patientId={patientId}
          vs={vs}
          onClose={() => setSuspecting(false)}
          onSaved={(next) => {
            setSuspecting(false);
            saved(next);
          }}
        />
      )}
      {adding && (
        <AddAllergyDialog
          patientId={patientId}
          vs={vs}
          unconfirmed={thirdParty}
          onClose={() => setAdding(false)}
          onSaved={(next) => {
            setAdding(false);
            saved(next);
          }}
        />
      )}
    </div>
  );
}

/** Record a known allergy or reaction (clinician-entered, so confirmed). */
function AddAllergyDialog({
  patientId,
  vs,
  onClose,
  onSaved,
  unconfirmed = false,
}: {
  patientId: string;
  vs: ValueSetsApi;
  unconfirmed?: boolean;
  onClose: () => void;
  onSaved: (data: IntakeAllergy) => void;
}) {
  const { accessToken } = useAuth();
  const [form, setForm] = useState({
    substance: "",
    substance_code: "",
    allergy_type: "ALLERGY" as AllergyType,
    reaction: "",
    severity: "UNKNOWN",
    criticality: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!accessToken || saving) return;
    if (!form.substance.trim()) return setError("Enter the substance.");
    if (!form.criticality) return setError("Select the criticality.");
    setSaving(true);
    setError(null);
    addIntakeAllergy(accessToken, patientId, {
      ...form,
      substance: form.substance.trim(),
      reaction: form.reaction.trim(),
      unconfirmed: unconfirmed || undefined,
    })
      .then(onSaved)
      .catch((e) => setError(errorText(e, "Couldn't add the allergy.")))
      .finally(() => setSaving(false));
  }

  return (
    <DialogFrame title="Add allergy" onClose={onClose}>
      <form className="grid grid-cols-1 gap-3 sm:grid-cols-2" onSubmit={submit} noValidate>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className={INTAKE_LABEL}>Substance</span>
          <input
            className={INPUT}
            aria-label="Substance"
            placeholder="e.g. Penicillin"
            value={form.substance}
            onChange={(e) => setForm((f) => ({ ...f, substance: e.target.value }))}
          />
          <IngredientCode
            substance={form.substance}
            code={form.substance_code}
            display={form.substance_code ? form.substance : ""}
            onChange={(code, entry) =>
              setForm((f) => ({
                ...f,
                substance_code: code,
                substance: entry ? entry.generic_name : f.substance,
              }))
            }
          />
        </div>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Type</span>
          <select
            className={INPUT}
            value={form.allergy_type}
            onChange={(e) =>
              setForm((f) => ({ ...f, allergy_type: e.target.value as AllergyType }))
            }
          >
            {vs.options("allergy-type").map((o) => (
              <option key={o.code} value={o.code}>
                {o.display}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Reaction</span>
          <input
            className={INPUT}
            placeholder="e.g. rash"
            value={form.reaction}
            onChange={(e) => setForm((f) => ({ ...f, reaction: e.target.value }))}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Severity</span>
          <select
            className={INPUT}
            value={form.severity}
            onChange={(e) => setForm((f) => ({ ...f, severity: e.target.value }))}
          >
            {vs.options("allergy-severity").map((o) => (
              <option key={o.code} value={o.code}>
                {o.display}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Criticality</span>
          <select
            className={INPUT}
            value={form.criticality}
            onChange={(e) => setForm((f) => ({ ...f, criticality: e.target.value }))}
          >
            <option value="">Select</option>
            {vs.options("allergy-criticality").map((o) => (
              <option key={o.code} value={o.code}>
                {o.display}
              </option>
            ))}
          </select>
        </label>
        {error && (
          <div className="sm:col-span-2">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        <div className="mt-1 flex justify-end gap-2 sm:col-span-2">
          <button type="button" className={BTN_GHOST} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className={BTN} disabled={saving}>
            {saving ? "Saving…" : "Add allergy"}
          </button>
        </div>
      </form>
    </DialogFrame>
  );
}

/** The substance's Kenya Core ingredient code: shown when coded, chosen from the
 * national ingredient list otherwise. Never filled in from the text automatically. */
function IngredientCode({
  substance,
  code,
  display,
  onChange,
}: {
  substance: string;
  code: string;
  display: string;
  onChange: (code: string, entry?: DrugIndexEntry) => void;
}) {
  const { accessToken } = useAuth();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function search(q: string) {
    if (!accessToken || q.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, q.trim(), ["INGREDIENT"]));
      setError(null);
    } catch (e) {
      setError(errorText(e, "Couldn't search the ingredient list."));
    }
  }

  if (code && !open)
    return (
      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-ink-700">
        <Tag tone="brand">Coded: {display || code}</Tag>
        <span className="text-ink-500">{code}</span>
        <button type="button" className="underline" onClick={() => setOpen(true)}>
          Change
        </button>
        <button type="button" className="underline" onClick={() => onChange("")}>
          Remove code
        </button>
      </div>
    );

  if (!open)
    return (
      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-ink-500">
        Not coded
        <button
          type="button"
          className="underline"
          onClick={() => {
            setOpen(true);
            setQuery(substance);
            void search(substance);
          }}
        >
          Code to ingredient
        </button>
      </div>
    );

  return (
    <div className="mt-1 flex flex-col gap-1">
      <div className="flex gap-1">
        <input
          className={`${INPUT} min-w-[140px]`}
          aria-label={`Search ingredient for ${substance || "new substance"}`}
          placeholder="Search ingredient"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void search(query);
            }
          }}
        />
        <button
          type="button"
          className={`${BTN_GHOST} ${BTN_SM}`}
          onClick={() => void search(query)}
        >
          Search
        </button>
        <button
          type="button"
          className={`${BTN_GHOST} ${BTN_SM}`}
          onClick={() => {
            setOpen(false);
            setMatches(null);
          }}
        >
          Cancel
        </button>
      </div>
      <ErrorNote>{error}</ErrorNote>
      {matches && matches.length === 0 && (
        <p className="text-[11.5px] text-ink-500">
          No national ingredient matches. Leave it as text if it is a class or not a medicine.
        </p>
      )}
      {matches && matches.length > 0 && (
        <ul className="max-h-40 overflow-y-auto rounded-lg border border-surface-border text-[12.5px]">
          {matches.map((m) => (
            <li key={m.code}>
              <button
                type="button"
                className="w-full px-2 py-1 text-left hover:bg-surface-bg"
                onClick={() => {
                  onChange(m.code, m);
                  setOpen(false);
                  setMatches(null);
                }}
              >
                {m.generic_name} <span className="text-ink-500">{m.code}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
