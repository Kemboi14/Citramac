import { useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  getStockSummary,
  setStockLevel,
  type StockItem,
  type StockSummary,
  type Store,
} from "../../lib/pharmacyApi";
import { BTN, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field, StatusPill } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";

/**
 * Minimum levels per medicine in a store. A medicine whose in-date stock is at or
 * below its minimum is low; a daily alert tells pharmacy staff and the Org Admin
 * (apps/pharmacy/stock_alerts.py). Counts are hidden while a stock-take is open.
 */
export function StockLevelsCard({
  store,
  stock,
  canManage,
  version,
}: {
  store: Store;
  stock: StockItem[];
  canManage: boolean;
  /** Changes whenever the page reloads the store's stock. */
  version: number;
}) {
  const { accessToken } = useAuth();
  const [summary, setSummary] = useState<StockSummary | null>(null);
  const [drug, setDrug] = useState("");
  const [minimum, setMinimum] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getStockSummary(accessToken, store.id)
      .then((s) => !cancelled && setSummary(s))
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load the minimum levels.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, store.id, version]);

  // shortcut: a minimum is set for a medicine this store has held; add a drug-index
  // search here if stores need minimums for medicines they have never stocked.
  const medicines = [...new Map(stock.map((b) => [b.drug, b.drug_label])).entries()].sort((a, b) =>
    a[1].localeCompare(b[1]),
  );

  async function save() {
    const value = Number(minimum);
    if (!accessToken || !drug || minimum === "" || !Number.isInteger(value) || value < 0) {
      setError("Choose a medicine and a minimum of 0 or more.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setSummary(await setStockLevel(accessToken, store.id, { drug, minimum: value }));
      setDrug("");
      setMinimum("");
    } catch (e) {
      setError(errorText(e, "Couldn't save the minimum."));
    } finally {
      setBusy(false);
    }
  }

  const low = summary?.low.length ?? 0;
  return (
    <Card
      title={`Minimum levels — ${store.name}`}
      aside={low > 0 ? <StatusPill tone="warning">{low} low</StatusPill> : null}
      bodyClassName="overflow-x-auto"
    >
      <div className="flex flex-col gap-3 p-[18px]">
        <ErrorNote>{error}</ErrorNote>
        {summary?.counting && (
          <Callout tone="info">
            Stock-take in progress: figures are hidden and no alert is sent until it is closed.
          </Callout>
        )}
        {summary && summary.levels.length === 0 && (
          <p className="text-sm text-ink-700">
            No minimum levels set. Set one to be alerted when a medicine runs low.
          </p>
        )}
        {summary && summary.levels.length > 0 && (
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Medicine</th>
                <th className={`${TH} text-right`}>In-date on hand</th>
                <th className={`${TH} text-right`}>Minimum</th>
                <th className={TH}>Set by</th>
              </tr>
            </thead>
            <tbody>
              {summary.levels.map((lv) => (
                <tr key={lv.drug}>
                  <td className={TD}>
                    <div className="flex flex-wrap items-center gap-2">
                      {lv.drug_label}
                      {lv.low && (
                        <StatusPill tone={lv.on_hand === 0 ? "danger" : "warning"}>Low</StatusPill>
                      )}
                    </div>
                  </td>
                  <td className={`${TD} text-right tabular-nums`}>{lv.on_hand ?? "—"}</td>
                  <td className={`${TD} text-right tabular-nums`}>{lv.minimum}</td>
                  <td className={TD}>{lv.set_by}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {canManage && medicines.length > 0 && (
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Medicine" htmlFor="level-drug" className="w-80">
              <select
                id="level-drug"
                className={INPUT}
                value={drug}
                onChange={(e) => setDrug(e.target.value)}
              >
                <option value="">— choose —</option>
                {medicines.map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Minimum (units)" htmlFor="level-minimum" className="w-36">
              <input
                id="level-minimum"
                className={INPUT}
                type="number"
                min={0}
                step={1}
                value={minimum}
                onChange={(e) => setMinimum(e.target.value)}
              />
            </Field>
            <button type="button" className={BTN} onClick={save} disabled={busy}>
              {busy ? "Saving…" : "Set minimum"}
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}
