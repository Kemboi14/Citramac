import { useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  cancelStockTake,
  countStockTakeBatch,
  finaliseStockTake,
  startStockTake,
  type StockTake,
  type Store,
  isHeld,
  type Held,
} from "../../lib/pharmacyApi";
import { formatDate, formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";
import { HeldCallout } from "./PharmacyControlledPage";

function signed(n: number) {
  return n > 0 ? `+${n}` : String(n);
}

/**
 * A stock-take: a blind count of the store, batch by batch. The system's figure
 * is shown only once a batch is counted. Finalising turns each difference into a
 * stock count correction; batches not counted are left as they are.
 */
export function StockTakeCard({
  store,
  stockTakes,
  onChanged,
}: {
  store: Store;
  stockTakes: StockTake[];
  onChanged: () => void;
}) {
  const { accessToken } = useAuth();
  const open = stockTakes.find((t) => t.status === "OPEN") ?? null;
  const past = stockTakes.filter((t) => t.status !== "OPEN").slice(0, 5);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<StockTake | null>(null);
  const [held, setHeld] = useState<Held | null>(null);

  async function start() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      await startStockTake(accessToken, store.id);
      onChanged();
    } catch (e) {
      setError(errorText(e, "Couldn't start the stock-take."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={open ? `Stock-take in progress — ${store.name}` : "Stock-take"}>
      <div className="flex flex-col gap-3">
        <ErrorNote>{error}</ErrorNote>
        {held && <HeldCallout held={held} />}
        {result?.result && (
          <Callout tone="success" role="status">
            Stock-take finalised: {result.result.corrected} batch(es) corrected,{" "}
            {result.result.unchanged} matched.
            {result.result.not_counted.length > 0 && (
              <>
                {" "}
                Not counted, left as they were:{" "}
                {result.result.not_counted
                  .map((b) => `${b.drug_name} batch ${b.batch_number}`)
                  .join("; ")}
                .
              </>
            )}
          </Callout>
        )}
        {open ? (
          <OpenStockTake
            key={open.id}
            take={open}
            onChanged={onChanged}
            onFinalised={(t) => {
              setHeld(isHeld(t) ? t : null);
              setResult(isHeld(t) ? null : t);
              onChanged();
            }}
          />
        ) : (
          <>
            <p className="text-[13px] text-ink-700">
              Count what is on the shelf, batch by batch. The system&apos;s figure is shown only
              after each batch is counted, and finalising corrects stock to the count.
            </p>
            <div>
              <button type="button" className={BTN} disabled={busy} onClick={() => void start()}>
                Start a stock-take
              </button>
            </div>
          </>
        )}
        {past.length > 0 && (
          <details className="text-[12.5px] text-ink-700">
            <summary className="cursor-pointer">Earlier stock-takes ({past.length})</summary>
            <ul className="mt-1 flex flex-col gap-1">
              {past.map((t) => {
                const corrected = t.lines.filter((l) => l.difference !== 0).length;
                return (
                  <li key={t.id}>
                    {formatDate(t.started_at)} — {t.status_label}
                    {t.status === "FINALISED" &&
                      `: ${t.lines.length} batch(es) counted, ${corrected} corrected`}
                    {t.status === "CANCELLED" && `: ${t.cancel_reason}`} ({t.closed_by_name || "—"})
                  </li>
                );
              })}
            </ul>
          </details>
        )}
      </div>
    </Card>
  );
}

function OpenStockTake({
  take,
  onChanged,
  onFinalised,
}: {
  take: StockTake;
  onChanged: () => void;
  onFinalised: (t: StockTake | Held) => void;
}) {
  const { accessToken } = useAuth();
  const [drafts, setDrafts] = useState<Map<string, string>>(() => new Map());
  const [recounting, setRecounting] = useState<Set<string>>(() => new Set());
  const [confirming, setConfirming] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const lineFor = new Map(take.lines.map((l) => [l.stock_item, l]));
  const differences = take.lines.filter((l) => l.difference !== 0);
  const notCounted = take.to_count.filter((b) => !lineFor.has(b.stock_item));

  async function act(action: () => Promise<unknown>, fallback: string) {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setConfirming(false);
      setError(errorText(e, fallback));
    } finally {
      setBusy(false);
    }
  }

  function save(stockItem: string) {
    const value = drafts.get(stockItem) ?? "";
    void act(async () => {
      await countStockTakeBatch(accessToken!, take.id, {
        stock_item: stockItem,
        counted: Number(value),
        note: "",
      });
      setDrafts((d) => {
        const next = new Map(d);
        next.delete(stockItem);
        return next;
      });
      setRecounting((r) => {
        const next = new Set(r);
        next.delete(stockItem);
        return next;
      });
      onChanged();
    }, "Couldn't save the count. Nothing was lost — try again.");
  }

  const valid = (v: string | undefined) =>
    v !== undefined && v.trim() !== "" && Number.isInteger(Number(v)) && Number(v) >= 0;

  return (
    <div className="flex flex-col gap-3">
      <p className="text-[13px] text-ink-700">
        Started {formatDateTime(take.started_at)} by {take.started_by_name || "—"}.{" "}
        {take.lines.length} of {take.to_count.length} batch(es) counted.
      </p>
      <ErrorNote>{error}</ErrorNote>
      <div className="overflow-x-auto">
        <table className={TABLE}>
          <thead>
            <tr>
              <th className={TH}>Medicine</th>
              <th className={TH}>Batch</th>
              <th className={TH}>Expiry</th>
              <th className={TH}>Counted</th>
              <th className={`${TH} text-right`}>System</th>
              <th className={`${TH} text-right`}>Difference</th>
            </tr>
          </thead>
          <tbody>
            {take.to_count.map((b) => {
              const line = lineFor.get(b.stock_item);
              const editing = !line || recounting.has(b.stock_item);
              const draft = drafts.get(b.stock_item);
              return (
                <tr key={b.stock_item}>
                  <td className={TD}>{b.drug_name}</td>
                  <td className={TD}>{b.batch_number}</td>
                  <td className={TD}>{formatDate(b.expiry_date)}</td>
                  <td className={TD}>
                    {editing ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="number"
                          min={0}
                          step={1}
                          inputMode="numeric"
                          aria-label={`Count of ${b.drug_name} batch ${b.batch_number}`}
                          className={`${INPUT} w-24`}
                          value={draft ?? ""}
                          onChange={(e) =>
                            setDrafts((d) => new Map(d).set(b.stock_item, e.target.value))
                          }
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && valid(draft)) {
                              e.preventDefault();
                              save(b.stock_item);
                            }
                          }}
                        />
                        <button
                          type="button"
                          className={`${BTN} ${BTN_SM}`}
                          disabled={busy || !valid(draft)}
                          onClick={() => save(b.stock_item)}
                        >
                          Save
                        </button>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2">
                        <span className="tabular-nums">{line!.counted}</span>
                        <button
                          type="button"
                          className={`${BTN_GHOST} ${BTN_SM}`}
                          onClick={() => setRecounting((r) => new Set(r).add(b.stock_item))}
                        >
                          Recount
                        </button>
                      </div>
                    )}
                  </td>
                  <td className={`${TD} text-right tabular-nums`}>
                    {line ? (
                      line.expected
                    ) : (
                      <span className="text-ink-500">hidden until counted</span>
                    )}
                  </td>
                  <td className={`${TD} text-right tabular-nums`}>
                    {line ? (line.difference === 0 ? "—" : signed(line.difference)) : ""}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {confirming ? (
        <Callout tone="warning" label="Confirm">
          <p>
            Finalise this stock-take? {differences.length} batch(es) will be corrected to the count
            {differences.length > 0 &&
              ` (${differences.map((l) => `${l.drug_name} ${l.batch_number} ${signed(l.difference)}`).join("; ")})`}
            .{" "}
            {notCounted.length > 0 &&
              `${notCounted.length} batch(es) not counted will be left as they are. `}
            This can&apos;t be undone except by another adjustment.
          </p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              className={BTN}
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  onFinalised(await finaliseStockTake(accessToken!, take.id));
                }, "Couldn't finalise. Nothing was applied — try again.")
              }
            >
              {busy ? "Finalising…" : "Yes, finalise"}
            </button>
            <button
              type="button"
              className={BTN_GHOST}
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              Back
            </button>
          </div>
        </Callout>
      ) : cancelling ? (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Why cancel it?" htmlFor="st-cancel" className="min-w-64 flex-1">
            <input
              id="st-cancel"
              className={INPUT}
              value={reason}
              maxLength={255}
              onChange={(e) => setReason(e.target.value)}
            />
          </Field>
          <button
            type="button"
            className={BTN}
            disabled={busy || !reason.trim()}
            onClick={() =>
              void act(async () => {
                await cancelStockTake(accessToken!, take.id, reason.trim());
                onChanged();
              }, "Couldn't cancel the stock-take.")
            }
          >
            Cancel stock-take
          </button>
          <button type="button" className={BTN_GHOST} onClick={() => setCancelling(false)}>
            Back
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={BTN}
            disabled={take.lines.length === 0}
            onClick={() => setConfirming(true)}
          >
            Finalise
          </button>
          <button type="button" className={BTN_GHOST} onClick={() => setCancelling(true)}>
            Cancel stock-take
          </button>
        </div>
      )}
    </div>
  );
}
