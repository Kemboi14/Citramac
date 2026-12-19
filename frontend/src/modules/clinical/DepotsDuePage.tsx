import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { EmptyState } from "../../components/EmptyState";
import { getDepotsDue, recordDepot, type DepotDue } from "../../lib/carePathwayApi";
import { clientRecordPath } from "../care/shared/recordRoutes";
import { formatDate } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TD, TH } from "../care/shared/styles";
import { ErrorNote, Tag } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";

type Outcome = "ADMINISTERED" | "REFUSED" | "WITHHELD";
const OUTCOME_WORD: Record<Outcome, string> = {
  ADMINISTERED: "Given",
  REFUSED: "Declined",
  WITHHELD: "Withheld",
};

function dueText(row: DepotDue) {
  if (row.days_overdue > 0)
    return `${row.days_overdue} day${row.days_overdue === 1 ? "" : "s"} overdue`;
  return row.due_on === new Date().toLocaleDateString("en-CA") ? "Due today" : "Due";
}

/** Depot (long-acting) injections due within a week or overdue, at the user's
 * branches. A client who is not admitted has the dose recorded here; an
 * admitted client's dose is charted on the ward MAR. */
export function DepotsDuePage() {
  const { accessToken } = useAuth();
  const [rows, setRows] = useState<DepotDue[] | null>(null);
  const [days, setDays] = useState(7);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getDepotsDue(accessToken)
      .then((data) => {
        if (cancelled) return;
        setRows(data.due);
        setDays(data.within_days);
        setError(null);
      })
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load the depots due.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, version]);

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-900">Depot injections due</h1>
        <p className="mt-1 text-[13px] text-ink-500">
          Due in the next {days} days or overdue. Each next dose is due one interval after the last
          dose given.
        </p>
      </header>
      {error && <ErrorNote>{error}</ErrorNote>}
      {rows !== null && rows.length === 0 && (
        <EmptyState title="No depot injections due">
          Nothing due in the next {days} days.
        </EmptyState>
      )}
      {rows !== null && rows.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
          <table className="w-full border-collapse">
            <thead>
              <tr>
                <th className={TH}>Client</th>
                <th className={TH}>Medicine</th>
                <th className={TH}>Due</th>
                <th className={TH}>Prescriber</th>
                <th className={TH} />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <DepotRow
                  key={row.order}
                  row={row}
                  open={open === row.order}
                  onOpen={() => setOpen(open === row.order ? null : row.order)}
                  onDone={() => {
                    setOpen(null);
                    setVersion((v) => v + 1);
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function DepotRow({
  row,
  open,
  onOpen,
  onDone,
}: {
  row: DepotDue;
  open: boolean;
  onOpen: () => void;
  onDone: () => void;
}) {
  const { accessToken } = useAuth();
  const [outcome, setOutcome] = useState<Outcome>("ADMINISTERED");
  const [notes, setNotes] = useState("");
  const [witness, setWitness] = useState("");
  const [allergyReason, setAllergyReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const awaiting = row.confirmation.state === "AWAITING" || row.confirmation.state === "DECLINED";

  async function save() {
    if (!accessToken || saving) return;
    setSaving(true);
    setError(null);
    try {
      await recordDepot(accessToken, row.patient_id, row.order, {
        outcome,
        notes: notes.trim(),
        ...(row.controlled_drug && outcome === "ADMINISTERED" ? { witness } : {}),
        ...(allergyReason.trim() ? { allergy_override_reason: allergyReason.trim() } : {}),
      });
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't record the dose."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <tr>
        <td className={TD}>
          <Link
            className="font-medium text-brand-green-dark hover:underline"
            to={clientRecordPath(row.patient_id)}
          >
            {row.patient}
          </Link>
          {row.admitted && (
            <span className="block text-[12px] text-ink-500">Admitted — chart on the ward MAR</span>
          )}
        </td>
        <td className={TD}>
          {row.drug} {row.dose} {row.route} · {row.frequency}
          {row.controlled_drug && (
            <>
              {" "}
              <Tag>CD</Tag>
            </>
          )}
          {row.awaiting_confirmation && (
            <span className="block text-[12px] text-priority-red">
              Awaiting the prescriber’s confirmation — not to be given yet
            </span>
          )}
        </td>
        <td className={TD}>
          {formatDate(row.due_on)}
          <span
            className={`block text-[12px] ${row.days_overdue > 0 ? "font-medium text-status-red" : "text-ink-500"}`}
          >
            {dueText(row)}
          </span>
        </td>
        <td className={TD}>{row.prescribed_by}</td>
        <td className={`${TD} text-right`}>
          {!row.admitted && (
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={onOpen}
              disabled={awaiting}
            >
              {open ? "Close" : "Record"}
            </button>
          )}
          {awaiting && (
            <span className="block text-[12px] text-ink-500">
              Not given until the order is confirmed
            </span>
          )}
        </td>
      </tr>
      {open && (
        <tr>
          <td className={TD} colSpan={5}>
            <div className="flex flex-wrap items-end gap-3">
              <fieldset className="flex gap-3 text-[13px]">
                <legend className="sr-only">Outcome</legend>
                {(Object.keys(OUTCOME_WORD) as Outcome[]).map((o) => (
                  <label key={o} className="flex items-center gap-1.5">
                    <input
                      type="radio"
                      name={`outcome-${row.order}`}
                      checked={outcome === o}
                      onChange={() => setOutcome(o)}
                    />
                    {OUTCOME_WORD[o]}
                  </label>
                ))}
              </fieldset>
              {row.controlled_drug && outcome === "ADMINISTERED" && (
                <select
                  className={`${INPUT} !w-auto`}
                  aria-label="Witness"
                  value={witness}
                  onChange={(e) => setWitness(e.target.value)}
                >
                  <option value="">— witness —</option>
                  {row.witnesses.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                    </option>
                  ))}
                </select>
              )}
              <input
                className={`${INPUT} !w-auto min-w-[16rem] flex-1`}
                aria-label={outcome === "ADMINISTERED" ? "Notes (optional)" : "Reason (required)"}
                placeholder={outcome === "ADMINISTERED" ? "Notes (optional)" : "Reason (required)"}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
              <button type="button" className={BTN} onClick={save} disabled={saving}>
                {saving ? "Saving…" : `Record ${OUTCOME_WORD[outcome].toLowerCase()}`}
              </button>
            </div>
            {error && (
              <div className="mt-2 space-y-2">
                <ErrorNote>{error}</ErrorNote>
                {error.toLowerCase().includes("allerg") && (
                  <input
                    className={`${INPUT} w-full`}
                    aria-label="Reason it is still given"
                    placeholder="Reason it is still given, after checking with the prescriber"
                    value={allergyReason}
                    onChange={(e) => setAllergyReason(e.target.value)}
                  />
                )}
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
