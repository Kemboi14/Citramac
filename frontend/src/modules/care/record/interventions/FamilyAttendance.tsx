import { Plus, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import {
  addFamilyMember,
  getFamilyAttendance,
  recordFamilyConsent,
  type FamilyAttendance,
  type FamilyAttendanceOptions,
} from "../../../../lib/psychotherapyNoteApi";
import { errorText } from "../../triage/helpers";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";

const CHIP =
  "inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] transition-colors";
const chip = (on: boolean) =>
  `${CHIP} ${on ? "border-brand-green bg-brand-green-tint text-ink-900" : "border-surface-border bg-surface-card text-ink-700 hover:border-brand-green"}`;

/** Prepare session, family: who is attending — set before the session begins.
 * Family involvement consent is recorded here when missing, and a family
 * member added here joins the client's contacts for later sessions. */
export function FamilyAttendancePicker({
  patientId,
  value,
  onChange,
}: {
  patientId: string;
  value: FamilyAttendance;
  onChange: (next: FamilyAttendance) => void;
}) {
  const { accessToken } = useAuth();
  const [options, setOptions] = useState<FamilyAttendanceOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [member, setMember] = useState({ name: "", relationship: "", phone: "" });
  const [pickClinician, setPickClinician] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    getFamilyAttendance(accessToken, patientId)
      .then((o) => {
        setOptions(o);
        // The clinician running the session is attending.
        if (!value.clinician_ids.length && o.clinicians[0])
          onChange({ ...value, clinician_ids: [o.clinicians[0].id] });
      })
      .catch((e) => setError(errorText(e, "Couldn't load who can attend.")));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load once per client
  }, [accessToken, patientId]);

  if (!options) return error ? <ErrorNote>{error}</ErrorNote> : null;

  const toggle = (key: "clinician_ids" | "family_ids", id: string) => {
    const list = value[key].includes(id) ? value[key].filter((x) => x !== id) : [...value[key], id];
    onChange({ ...value, [key]: list, ...(key === "family_ids" ? { none_present: false } : {}) });
  };
  const consent = async (decision: "YES" | "NO") => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      setOptions(await recordFamilyConsent(accessToken, patientId, decision));
      if (decision === "NO") onChange({ ...value, family_ids: [], none_present: true });
    } catch (e) {
      setError(errorText(e, "Couldn't record the client's decision."));
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    if (!accessToken || !member.name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const row = await addFamilyMember(accessToken, patientId, member);
      setOptions({ ...options, family: [...options.family, row] });
      onChange({ ...value, family_ids: [...value.family_ids, row.id], none_present: false });
      setMember({ name: "", relationship: "", phone: "" });
      setAdding(false);
    } catch (e) {
      setError(errorText(e, "Couldn't add the family member."));
    } finally {
      setBusy(false);
    }
  };

  const chosenClinicians = options.clinicians.filter((c) => value.clinician_ids.includes(c.id));
  const otherClinicians = options.clinicians.filter((c) => !value.clinician_ids.includes(c.id));

  return (
    <section className="rounded-xl border border-surface-border bg-surface-card p-4">
      <h4 className="text-[14px] font-semibold text-ink-900">Who is attending</h4>
      <div className="mt-3 flex flex-col gap-4">
        <div>
          <p className={FIELD_LABEL}>Clinicians</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            {chosenClinicians.map((c, i) => (
              <span key={c.id} className={chip(true)}>
                {c.name}
                {i > 0 && (
                  <button
                    type="button"
                    aria-label={`Remove ${c.name}`}
                    onClick={() => toggle("clinician_ids", c.id)}
                    className="text-ink-500 hover:text-ink-900"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </span>
            ))}
            {pickClinician ? (
              <select
                aria-label="Add a clinician"
                className={`${INPUT} w-auto py-1.5`}
                autoFocus
                value=""
                onChange={(e) => {
                  if (e.target.value) toggle("clinician_ids", e.target.value);
                  setPickClinician(false);
                }}
                onBlur={() => setPickClinician(false)}
              >
                <option value="">Choose a colleague…</option>
                {otherClinicians.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            ) : (
              otherClinicians.length > 0 && (
                <button
                  type="button"
                  className={chip(false)}
                  onClick={() => setPickClinician(true)}
                >
                  <Plus className="h-3.5 w-3.5" /> Add clinician
                </button>
              )
            )}
          </div>
        </div>

        <div>
          <p className={FIELD_LABEL}>Family members</p>
          {options.family_consent_required ? (
            <div className="mt-1.5 rounded-lg bg-surface-bg px-3 py-2.5 text-[13px] text-ink-700">
              {options.family_consent === "NO"
                ? "The client has declined to involve family."
                : "Does the client agree to involve family in their care?"}
              <div className="mt-2 flex gap-2">
                <button
                  type="button"
                  className={`${BTN} ${BTN_SM}`}
                  disabled={busy}
                  onClick={() => void consent("YES")}
                >
                  {options.family_consent === "NO" ? "Client now agrees" : "Yes, client agrees"}
                </button>
                {options.family_consent !== "NO" && (
                  <button
                    type="button"
                    className={`${BTN_GHOST} ${BTN_SM}`}
                    disabled={busy}
                    onClick={() => void consent("NO")}
                  >
                    No
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              {options.family.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={value.family_ids.includes(m.id)}
                  className={chip(value.family_ids.includes(m.id))}
                  onClick={() => toggle("family_ids", m.id)}
                >
                  {m.name}
                  {m.relationship && <span className="text-ink-500">· {m.relationship}</span>}
                </button>
              ))}
              {!adding && (
                <button type="button" className={chip(false)} onClick={() => setAdding(true)}>
                  <Plus className="h-3.5 w-3.5" /> Add family member
                </button>
              )}
            </div>
          )}
          {adding && (
            <div className="mt-2 grid gap-2 rounded-lg border border-surface-border p-3 sm:grid-cols-3">
              <input
                aria-label="Full name"
                className={INPUT}
                placeholder="Full name *"
                autoFocus
                value={member.name}
                onChange={(e) => setMember({ ...member, name: e.target.value })}
              />
              <input
                aria-label="Relationship to the client"
                className={INPUT}
                placeholder="Relationship (e.g. Mother)"
                value={member.relationship}
                onChange={(e) => setMember({ ...member, relationship: e.target.value })}
              />
              <input
                aria-label="Phone"
                className={INPUT}
                placeholder="Phone"
                inputMode="tel"
                value={member.phone}
                onChange={(e) => setMember({ ...member, phone: e.target.value })}
              />
              <div className="flex gap-2 sm:col-span-3">
                <button
                  type="button"
                  className={`${BTN} ${BTN_SM}`}
                  disabled={busy || !member.name.trim()}
                  onClick={() => void add()}
                >
                  Add and select
                </button>
                <button
                  type="button"
                  className={`${BTN_GHOST} ${BTN_SM}`}
                  onClick={() => setAdding(false)}
                >
                  Cancel
                </button>
              </div>
              <p className="text-[12px] text-ink-500 sm:col-span-3">
                Saved to the client’s contacts, so later sessions offer them too.
              </p>
            </div>
          )}
          <label className="mt-2.5 flex items-center gap-2 text-[13px] text-ink-700">
            <input
              type="checkbox"
              checked={value.none_present}
              onChange={(e) =>
                onChange({
                  ...value,
                  none_present: e.target.checked,
                  family_ids: e.target.checked ? [] : value.family_ids,
                })
              }
            />
            No family members present this session
          </label>
        </div>
      </div>
      <ErrorNote>{error}</ErrorNote>
    </section>
  );
}

/** Ready when a clinician is attending and family is chosen or confirmed absent. */
export const attendanceReady = (a: FamilyAttendance) =>
  a.clinician_ids.length > 0 && (a.family_ids.length > 0 || a.none_present);
