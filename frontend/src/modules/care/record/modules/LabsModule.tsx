import { useState } from "react";
import {
  acknowledgeLab,
  cancelLabOrder,
  correctLabResult,
  enterLabResult,
  getLabs,
  orderLabs,
  type LabsState,
} from "../../../../lib/carePathwayApi";
import { useValueSets } from "../../shared/useValueSets";
import { formatDateTime } from "../../shared/format";
import { BTN, BTN_DANGER, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../../shared/styles";
import { Callout, ErrorNote, Tag } from "../../shared/ui";
import { Row } from "./ClinicalExtras";
import { useModule } from "./useModule";

type Flag = "NORMAL" | "ABNORMAL" | "CRITICAL";
const FLAGS: [Flag, string][] = [
  ["NORMAL", "Normal"],
  ["ABNORMAL", "Abnormal"],
  ["CRITICAL", "Critical"],
];
const ORDER_STATUS: Record<string, string> = {
  ORDERED: "Ordered",
  SPECIMEN_COLLECTED: "Specimen collected",
  RESULT_PENDING: "Result entered — awaiting laboratory validation",
  RESULT_VALIDATED: "Resulted",
  SPECIMEN_REJECTED: "Sample rejected — recollect",
  CANCELLED: "Cancelled",
};
type Draft = { value: string; unit: string; ref: string; flag: Flag; reason: string };
const BLANK: Draft = { value: "", unit: "", ref: "", flag: "NORMAL", reason: "" };

/** Lab work over the lims store. Order sets and tests come from configuration
 * (LAB_ORDER_SETS); a result is typed from the laboratory report with the flag
 * the report gives, then validated by the laboratory before it shows here.
 * Abnormal, critical and corrected results stay open until a prescriber
 * acknowledges them. An order with no result can be cancelled with a reason; a
 * validated result is corrected by a new one (never edited), which the
 * laboratory validates again. */
export function LabsModule({ patientId }: { patientId: string }) {
  const { data, error, act } = useModule<LabsState>(patientId, getLabs);
  const vs = useValueSets();
  const [entry, setEntry] = useState<Record<string, Draft>>({});
  const blank = BLANK;
  const patch = (id: string, p: Partial<Draft>) =>
    setEntry((x) => ({ ...x, [id]: { ...(x[id] ?? blank), ...p } }));
  const clear = (id: string) =>
    setEntry((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
  const [priority, setPriority] = useState("routine");
  const [reason, setReason] = useState("");
  // Open inline forms: "cancel:<order>" or "correct:<result>".
  const [open, setOpen] = useState<string | null>(null);
  const sets = Object.entries(data?.order_sets ?? {});
  const awaiting = (data?.orders ?? []).filter(
    (o) => o.status !== "RESULT_VALIDATED" && o.status !== "CANCELLED",
  );
  const cancelled = (data?.orders ?? []).filter((o) => o.status === "CANCELLED");
  const priorities = vs.options("lab-order-priority");
  return (
    <div className="flex flex-col gap-3">
      <ErrorNote>{error}</ErrorNote>
      {sets.length === 0 && (
        <Callout>
          No order sets are configured for this facility yet — tests and their codes come from the
          facility’s laboratory configuration.
        </Callout>
      )}
      {sets.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <select
              className={INPUT}
              aria-label="Priority"
              value={priority}
              onChange={(e) => setPriority(e.target.value)}
            >
              {priorities.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.display}
                </option>
              ))}
            </select>
            <input
              className={`${INPUT} sm:col-span-2`}
              aria-label="Reason for the tests"
              placeholder="Reason for the tests (optional)"
              maxLength={255}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
          <Row>
            {sets.map(([name, codes]) => (
              <button
                key={name}
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() =>
                  void act((t) => orderLabs(t, patientId, codes, { priority, reason })).then(
                    (ok) => ok && (setReason(""), setPriority("routine")),
                  )
                }
              >
                Order set: {name}
              </button>
            ))}
          </Row>
        </div>
      )}
      {awaiting.length > 0 && (
        <ul className="flex flex-col gap-2">
          {awaiting.map((o) => {
            const x = entry[o.id] ?? blank;
            return (
              <li key={o.id} className="rounded-lg border border-surface-border p-2.5 text-[13px]">
                <Row>
                  <strong>{o.name}</strong>
                  <span className="text-ink-500">
                    ordered {formatDateTime(o.ordered_at)}
                    {o.ordered_by ? ` · ${o.ordered_by}` : ""}
                  </span>
                  {o.priority !== "routine" && (
                    <Tag tone={o.priority === "stat" ? "risk" : "warn"}>
                      {vs.label("lab-order-priority", o.priority)}
                    </Tag>
                  )}
                  <Tag
                    tone={
                      o.status === "SPECIMEN_REJECTED"
                        ? "risk"
                        : o.status === "RESULT_PENDING"
                          ? "warn"
                          : "neutral"
                    }
                  >
                    {ORDER_STATUS[o.status] ?? o.status}
                  </Tag>
                  {o.status !== "RESULT_PENDING" && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => setOpen(open === `cancel:${o.id}` ? null : `cancel:${o.id}`)}
                    >
                      Cancel order
                    </button>
                  )}
                </Row>
                {o.reason && <p className="mt-1 text-ink-700">Reason: {o.reason}</p>}
                {o.specimens
                  .filter((sp) => sp.rejected)
                  .map((sp) => (
                    <p key={sp.id} className="mt-1 text-priority-red">
                      Sample {sp.barcode} rejected:{" "}
                      {vs.label("specimen-reject-reason", sp.rejected_reason)}
                      {sp.rejected_note ? ` — ${sp.rejected_note}` : ""}
                    </p>
                  ))}
                {open === `cancel:${o.id}` && (
                  <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-4">
                    <input
                      className={`${INPUT} sm:col-span-3`}
                      aria-label="Why is the order cancelled?"
                      placeholder="Why is the order cancelled? (required)"
                      value={x.reason}
                      onChange={(e) => patch(o.id, { reason: e.target.value })}
                    />
                    <button
                      type="button"
                      className={`${BTN_DANGER} ${BTN_SM}`}
                      disabled={!x.reason.trim()}
                      onClick={() =>
                        void act((t) => cancelLabOrder(t, o.id, x.reason.trim())).then(
                          (ok) => ok && (clear(o.id), setOpen(null)),
                        )
                      }
                    >
                      Confirm cancel
                    </button>
                  </div>
                )}
                {(o.status === "ORDERED" || o.status === "SPECIMEN_COLLECTED") && (
                  <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-5">
                    <input
                      className={INPUT}
                      aria-label="Result value"
                      placeholder="Result value"
                      value={x.value}
                      onChange={(e) => patch(o.id, { value: e.target.value })}
                    />
                    <input
                      className={INPUT}
                      aria-label="Unit"
                      placeholder="Unit (as reported)"
                      value={x.unit}
                      onChange={(e) => patch(o.id, { unit: e.target.value })}
                    />
                    <input
                      className={INPUT}
                      aria-label="Reference range"
                      placeholder="Reference range (as reported)"
                      value={x.ref}
                      onChange={(e) => patch(o.id, { ref: e.target.value })}
                    />
                    <select
                      className={INPUT}
                      aria-label="Flag"
                      value={x.flag}
                      onChange={(e) => patch(o.id, { flag: e.target.value as Flag })}
                    >
                      {FLAGS.map(([c, l]) => (
                        <option key={c} value={c}>
                          {l}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      disabled={!x.value.trim()}
                      onClick={() =>
                        void act((t) =>
                          enterLabResult(t, o.id, {
                            value: x.value.trim(),
                            interpretation: x.flag,
                            unit: x.unit,
                            reference_range: x.ref,
                          }),
                        ).then((ok) => ok && clear(o.id))
                      }
                    >
                      Enter result
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {data?.results.length === 0 && (
        <p className="text-[13px] text-ink-500">No validated results yet.</p>
      )}
      {data && data.results.length > 0 && (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Test</th>
                <th className={TH}>Result</th>
                <th className={TH}>Reference</th>
                <th className={TH}>Status</th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((r) => (
                <tr key={r.id}>
                  <td className={TD}>
                    <strong>{r.name}</strong>
                    <div className="text-[11px] text-ink-500">
                      ordered {formatDateTime(r.ordered_at)}
                      {r.ordered_by ? ` · ${r.ordered_by}` : ""}
                    </div>
                  </td>
                  <td className={TD}>
                    <strong>{r.value}</strong> {r.unit}{" "}
                    {r.critical ? (
                      <Tag tone="risk">Critical</Tag>
                    ) : r.abnormal ? (
                      <Tag tone="warn">Abnormal</Tag>
                    ) : (
                      <Tag tone="brand">Normal</Tag>
                    )}
                    {r.corrects && (
                      <div className="mt-1 text-[12px] text-ink-700">
                        <Tag tone="warn">Corrected</Tag> was {r.corrects.value} {r.corrects.unit}
                        {r.corrects.reason ? ` — ${r.corrects.reason}` : ""}
                      </div>
                    )}
                    {r.correction_pending && (
                      <div className="mt-1">
                        <Tag tone="warn">Correction awaiting validation</Tag>
                      </div>
                    )}
                    {open === `correct:${r.id}` && (
                      <CorrectionForm
                        draft={entry[`r:${r.id}`] ?? blank}
                        onChange={(p) => patch(`r:${r.id}`, p)}
                        onSubmit={(d) =>
                          void act((t) =>
                            correctLabResult(t, r.id, {
                              value: d.value.trim(),
                              interpretation: d.flag,
                              reason: d.reason.trim(),
                              unit: d.unit,
                              reference_range: d.ref,
                            }),
                          ).then((ok) => ok && (clear(`r:${r.id}`), setOpen(null)))
                        }
                      />
                    )}
                  </td>
                  <td className={TD}>{r.reference_range || "—"}</td>
                  <td className={TD}>
                    {!r.correction_pending && (
                      <button
                        type="button"
                        className={`${BTN_GHOST} ${BTN_SM} mb-1`}
                        onClick={() =>
                          setOpen(open === `correct:${r.id}` ? null : `correct:${r.id}`)
                        }
                      >
                        Correct
                      </button>
                    )}
                    {r.acknowledged ? (
                      <span className="text-[12px] text-ink-500">
                        acknowledged {r.acknowledged_by} {formatDateTime(r.acknowledged_at)}
                      </span>
                    ) : r.needs_acknowledging ? (
                      data.can_acknowledge ? (
                        <button
                          type="button"
                          className={`${BTN} ${BTN_SM}`}
                          onClick={() => void act((t) => acknowledgeLab(t, r.id))}
                        >
                          Acknowledge
                        </button>
                      ) : (
                        <span className="text-[12px] text-priority-red">
                          awaiting prescriber acknowledgement
                        </span>
                      )
                    ) : (
                      <span className="text-[12px] text-ink-500">
                        {formatDateTime(r.recorded_at)}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {cancelled.length > 0 && (
        <details className="text-[13px]">
          <summary className="cursor-pointer text-ink-700">
            Cancelled orders ({cancelled.length})
          </summary>
          <ul className="mt-2 flex flex-col gap-1">
            {cancelled.map((o) => (
              <li key={o.id} className="text-ink-700">
                {o.name} — cancelled {formatDateTime(o.cancelled_at)}
                {o.cancelled_by ? ` by ${o.cancelled_by}` : ""}: {o.cancel_reason}
              </li>
            ))}
          </ul>
        </details>
      )}
      <p className="text-xs text-ink-500">
        Reference ranges come from the laboratory report, not this screen. A correction comes from
        the laboratory&apos;s amended report; the original result is kept.
      </p>
    </div>
  );
}

function CorrectionForm({
  draft,
  onChange,
  onSubmit,
}: {
  draft: Draft;
  onChange: (p: Partial<Draft>) => void;
  onSubmit: (d: Draft) => void;
}) {
  return (
    <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
      <input
        className={INPUT}
        aria-label="Corrected value"
        placeholder="Corrected value"
        value={draft.value}
        onChange={(e) => onChange({ value: e.target.value })}
      />
      <select
        className={INPUT}
        aria-label="Corrected flag"
        value={draft.flag}
        onChange={(e) => onChange({ flag: e.target.value as Flag })}
      >
        {FLAGS.map(([c, l]) => (
          <option key={c} value={c}>
            {l}
          </option>
        ))}
      </select>
      <input
        className={INPUT}
        aria-label="Corrected unit"
        placeholder="Unit (as reported)"
        value={draft.unit}
        onChange={(e) => onChange({ unit: e.target.value })}
      />
      <input
        className={INPUT}
        aria-label="Corrected reference range"
        placeholder="Reference range (as reported)"
        value={draft.ref}
        onChange={(e) => onChange({ ref: e.target.value })}
      />
      <input
        className={`${INPUT} sm:col-span-2`}
        aria-label="Why is the result corrected?"
        placeholder="Why is the result corrected? (required)"
        value={draft.reason}
        onChange={(e) => onChange({ reason: e.target.value })}
      />
      <button
        type="button"
        className={`${BTN} ${BTN_SM}`}
        disabled={!draft.value.trim() || !draft.reason.trim()}
        onClick={() => onSubmit(draft)}
      >
        Save correction
      </button>
    </div>
  );
}
