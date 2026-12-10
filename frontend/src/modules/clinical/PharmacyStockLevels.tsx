import { useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  getStockSummary,
  getStoreValue,
  listMedicinePacks,
  setMedicinePack,
  setStockLevel,
  type MedicinePacks,
  type StoreValue,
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

/** Base unit and pack size per medicine, for the organisation (apps/pharmacy/valuation.py). */
export function PackSizesCard({ stock, canManage }: { stock: StockItem[]; canManage: boolean }) {
  const { accessToken } = useAuth();
  const [data, setData] = useState<MedicinePacks | null>(null);
  const [drug, setDrug] = useState("");
  const [unit, setUnit] = useState("TABLET");
  const [size, setSize] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    listMedicinePacks(accessToken)
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load the pack sizes.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken]);

  const medicines = [...new Map(stock.map((b) => [b.drug, b.drug_label])).entries()].sort((a, b) =>
    a[1].localeCompare(b[1]),
  );

  async function save() {
    const n = Number(size);
    if (!accessToken || !drug || !Number.isInteger(n) || n < 1) {
      setError("Choose a medicine and a pack size of 1 or more.");
      return;
    }
    setError(null);
    try {
      setData(await setMedicinePack(accessToken, { drug, base_unit: unit, pack_size: n }));
      setDrug("");
      setSize("");
    } catch (e) {
      setError(errorText(e, "Couldn't save the pack size."));
    }
  }

  return (
    <Card title="Pack sizes" bodyClassName="overflow-x-auto p-[18px]">
      <div className="flex flex-col gap-3">
        <ErrorNote>{error}</ErrorNote>
        <p className="text-[13px] text-ink-700">
          Stock is counted in the base unit. With a pack size set, a delivery can be received in
          packs.
        </p>
        {data && data.packs.length > 0 && (
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Medicine</th>
                <th className={TH}>Counted in</th>
                <th className={`${TH} text-right`}>Pack size</th>
              </tr>
            </thead>
            <tbody>
              {data.packs.map((p) => (
                <tr key={p.drug}>
                  <td className={TD}>{p.drug_label}</td>
                  <td className={TD}>{p.base_unit_label}</td>
                  <td className={`${TD} text-right tabular-nums`}>{p.pack_size}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {canManage && data && medicines.length > 0 && (
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Medicine" htmlFor="pack-drug" className="w-80">
              <select
                id="pack-drug"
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
            <Field label="Counted in" htmlFor="pack-unit" className="w-40">
              <select
                id="pack-unit"
                className={INPUT}
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
              >
                {data.base_units.map((u) => (
                  <option key={u.value} value={u.value}>
                    {u.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Pack size" htmlFor="pack-size" className="w-28">
              <input
                id="pack-size"
                className={INPUT}
                type="number"
                min={1}
                step={1}
                value={size}
                onChange={(e) => setSize(e.target.value)}
              />
            </Field>
            <button type="button" className={BTN} onClick={() => void save()}>
              Set pack size
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}

/** Stock value of a store. Shown only to finance staff and the Org Admin: the
 * server answers 403 to anyone else, and then nothing is shown. */
export function StockValueCard({ store, version }: { store: Store; version: number }) {
  const { accessToken } = useAuth();
  const [value, setValue] = useState<StoreValue | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getStoreValue(accessToken, store.id)
      .then((v) => !cancelled && setValue(v))
      .catch(() => !cancelled && setValue(null));
    return () => {
      cancelled = true;
    };
  }, [accessToken, store.id, version]);

  if (!value) return null;
  const money = (v: string | number) =>
    Number(v).toLocaleString("en-KE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return (
    <Card
      title={`Stock value — ${store.name}`}
      aside={
        <span className="text-[13px] font-semibold tabular-nums">
          {value.currency} {money(value.total)}
        </span>
      }
      bodyClassName="overflow-x-auto p-[18px]"
    >
      <div className="flex flex-col gap-3">
        {value.uncosted > 0 && (
          <Callout tone="warning">
            {value.uncosted} batch(es) have no cost and are not in the total.
          </Callout>
        )}
        <table className={TABLE}>
          <thead>
            <tr>
              <th className={TH}>Medicine</th>
              <th className={TH}>Batch</th>
              <th className={`${TH} text-right`}>On hand</th>
              <th className={`${TH} text-right`}>Cost per unit</th>
              <th className={`${TH} text-right`}>Value</th>
            </tr>
          </thead>
          <tbody>
            {value.rows.map((r) => (
              <tr key={r.id}>
                <td className={TD}>{r.drug_label}</td>
                <td className={TD}>{r.batch_number}</td>
                <td className={`${TD} text-right tabular-nums`}>{r.quantity_on_hand}</td>
                <td className={`${TD} text-right tabular-nums`}>
                  {r.unit_cost === null ? "—" : money(r.unit_cost)}
                </td>
                <td className={`${TD} text-right tabular-nums`}>
                  {r.value === null ? "No cost" : money(r.value)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
