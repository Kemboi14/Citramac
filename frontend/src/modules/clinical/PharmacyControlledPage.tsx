import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { DocumentActions } from "../../components/DocumentActions";
import {
  confirmControlledCheck,
  declineControlledCheck,
  getControlledRegister,
  listControlledChecks,
  listControlledMedicines,
  listStores,
  markControlled,
  searchDrugIndex,
  unmarkControlled,
  type ControlledCheck,
  type ControlledMedicine,
  type DrugIndexEntry,
  type Held,
  type RegisterRow,
  type Store,
} from "../../lib/pharmacyApi";
import { formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field, PageHeader } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";
import { useCanManagePharmacy } from "./pharmacyAccess";

/** Shown by a stock form when the server held the change for a second check. */
export function HeldCallout({ held }: { held: Held }) {
  const inConsole = useLocation().pathname.startsWith("/org-admin");
  return (
    <Callout tone="warning" role="status">
      Waiting for a second check: a controlled medicine is on it, so nothing has moved yet. Another
      member of pharmacy staff
      {held.check.kind === "stocktake" ? " — an Org Admin for stock-take corrections —" : ""}{" "}
      confirms it under{" "}
      <Link
        className="underline"
        to={inConsole ? "/org-admin/pharmacy/controlled" : "/clinical/pharmacy/controlled"}
      >
        Controlled medicines
      </Link>
      .
    </Callout>
  );
}

/**
 * Controlled medicines (apps/pharmacy/controlled.py): the facility's list, stock
 * changes waiting for a second person, and the running register.
 */
export function PharmacyControlledPage() {
  const { accessToken, profile } = useAuth();
  const canManage = useCanManagePharmacy();
  const [marked, setMarked] = useState<ControlledMedicine[] | null>(null);
  const [checks, setChecks] = useState<ControlledCheck[] | null>(null);
  const [stores, setStores] = useState<Store[]>([]);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const reload = () => setVersion((v) => v + 1);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    Promise.all([
      listControlledMedicines(accessToken),
      listControlledChecks(accessToken, "PENDING"),
      listStores(accessToken),
    ])
      .then(([m, c, s]) => {
        if (cancelled) return;
        setMarked(m);
        setChecks(c.results);
        setStores(s.results);
        setError(null);
      })
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load controlled medicines.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, version]);

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Pharmacy & medication"
        title="Controlled medicines"
        subtitle="The facility's list, stock changes waiting for a second check, and the register."
      />
      <ErrorNote>{error}</ErrorNote>
      <Card title={`Waiting for a second check${checks ? ` (${checks.length})` : ""}`}>
        {checks === null ? (
          <p className="text-sm text-ink-500">{error ? "Couldn't load." : "Loading…"}</p>
        ) : checks.length === 0 ? (
          <p className="text-sm text-ink-700">Nothing waiting.</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {checks.map((c) => (
              <CheckRow key={c.id} check={c} own={c.requested_by === profile?.id} onDone={reload} />
            ))}
          </ul>
        )}
      </Card>
      <MarkedCard marked={marked ?? []} canManage={canManage} onChanged={reload} />
      {marked && marked.length > 0 && stores.length > 0 && (
        <RegisterCard marked={marked} stores={stores} />
      )}
    </div>
  );
}

function CheckRow({
  check,
  own,
  onDone,
}: {
  check: ControlledCheck;
  own: boolean;
  onDone: () => void;
}) {
  const { accessToken } = useAuth();
  const [reason, setReason] = useState("");
  const [declining, setDeclining] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function act(run: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await run();
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't save. Nothing has moved — try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="rounded-md border border-surface-border p-3 text-[13px]">
      <div className="font-medium text-ink-900">{check.summary}</div>
      <div className="text-ink-500">
        {check.store_name} · asked by {check.requested_by_name} ·{" "}
        {formatDateTime(check.requested_at)}
      </div>
      {own ? (
        <p className="mt-2 text-ink-500">Your own request: someone else checks it.</p>
      ) : (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            className={`${BTN} ${BTN_SM}`}
            disabled={busy}
            onClick={() => void act(() => confirmControlledCheck(accessToken!, check.id))}
          >
            Confirm — I checked it
          </button>
          {declining ? (
            <>
              <input
                className={`${INPUT} !w-auto min-w-[16rem]`}
                aria-label="Why it is declined"
                placeholder="Why it is declined"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                disabled={busy || !reason.trim()}
                onClick={() =>
                  void act(() => declineControlledCheck(accessToken!, check.id, reason.trim()))
                }
              >
                Decline
              </button>
            </>
          ) : (
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={() => setDeclining(true)}
            >
              Decline…
            </button>
          )}
        </div>
      )}
      <ErrorNote>{error}</ErrorNote>
    </li>
  );
}

function MarkedCard({
  marked,
  canManage,
  onChanged,
}: {
  marked: ControlledMedicine[];
  canManage: boolean;
  onChanged: () => void;
}) {
  const { accessToken } = useAuth();
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[]>([]);
  const [note, setNote] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function search() {
    if (!accessToken || query.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, query.trim()));
    } catch (e) {
      setError(errorText(e, "Couldn't search the drug index."));
    }
  }

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      setMatches([]);
      setQuery("");
      setNote("");
      setRemoving(null);
      setReason("");
      onChanged();
    } catch (e) {
      setError(errorText(e, "Couldn't save."));
    }
  }

  return (
    <Card title="Marked controlled">
      <div className="flex flex-col gap-3">
        <p className="text-[13px] text-ink-700">
          The facility&apos;s own list: check each against the national controlled-drug schedule.
          Every order for a marked medicine is a controlled-drug order, and its stock changes need a
          second person.
        </p>
        <ErrorNote>{error}</ErrorNote>
        {marked.length === 0 ? (
          <p className="text-sm text-ink-700">No medicine is marked controlled.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Medicine</th>
                  <th className={TH}>Note</th>
                  <th className={TH}>Marked by</th>
                  {canManage && (
                    <th className={TH}>
                      <span className="sr-only">Actions</span>
                    </th>
                  )}
                </tr>
              </thead>
              <tbody>
                {marked.map((m) => (
                  <tr key={m.id}>
                    <td className={TD}>{m.drug_label}</td>
                    <td className={TD}>{m.note}</td>
                    <td className={TD}>
                      {m.marked_by_name} · {formatDateTime(m.marked_at)}
                    </td>
                    {canManage && (
                      <td className={`${TD} text-right`}>
                        {removing === m.id ? (
                          <div className="flex justify-end gap-2">
                            <input
                              className={`${INPUT} !w-auto`}
                              aria-label="Why it is no longer controlled"
                              placeholder="Why it is no longer controlled"
                              value={reason}
                              onChange={(e) => setReason(e.target.value)}
                            />
                            <button
                              type="button"
                              className={`${BTN_GHOST} ${BTN_SM}`}
                              disabled={!reason.trim()}
                              onClick={() =>
                                void run(() => unmarkControlled(accessToken!, m.id, reason.trim()))
                              }
                            >
                              Remove
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className={`${BTN_GHOST} ${BTN_SM}`}
                            onClick={() => setRemoving(m.id)}
                          >
                            Remove…
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {canManage && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Find a medicine" htmlFor="cd-search" className="w-80">
                <input
                  id="cd-search"
                  className={INPUT}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && void search()}
                />
              </Field>
              <Field label="Note (optional)" htmlFor="cd-note" className="w-72">
                <input
                  id="cd-note"
                  className={INPUT}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                />
              </Field>
              <button type="button" className={BTN_GHOST} onClick={() => void search()}>
                Search
              </button>
            </div>
            {matches.length > 0 && (
              <ul className="flex flex-col gap-1 text-[13px]">
                {matches.slice(0, 10).map((d) => (
                  <li key={d.code} className="flex items-center justify-between gap-3">
                    <span>{d.label}</span>
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => void run(() => markControlled(accessToken!, d.code, note))}
                    >
                      Mark controlled
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

function RegisterCard({ marked, stores }: { marked: ControlledMedicine[]; stores: Store[] }) {
  const { accessToken } = useAuth();
  const [store, setStore] = useState(stores[0].id);
  const [drug, setDrug] = useState(marked[0].drug);
  const [rows, setRows] = useState<RegisterRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getControlledRegister(accessToken, store, drug)
      .then((r) => {
        if (cancelled) return;
        setRows(r.rows);
        setError(null);
      })
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load the register.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, store, drug]);

  const label = marked.find((m) => m.drug === drug)?.drug_label ?? drug;
  return (
    <Card
      title="Register"
      aside={
        <DocumentActions
          path={`/pharmacy/controlled-register/print/?store=${encodeURIComponent(store)}&drug=${encodeURIComponent(drug)}`}
          filename={`cd-register-${label}`}
          label={`Controlled medicine register — ${label}`}
          formats={["pdf"]}
        />
      }
      bodyClassName="overflow-x-auto p-[18px]"
    >
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap gap-3">
          <Field label="Store" htmlFor="cd-store" className="w-64">
            <select
              id="cd-store"
              className={INPUT}
              value={store}
              onChange={(e) => setStore(e.target.value)}
            >
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Medicine" htmlFor="cd-drug" className="w-80">
            <select
              id="cd-drug"
              className={INPUT}
              value={drug}
              onChange={(e) => setDrug(e.target.value)}
            >
              {marked.map((m) => (
                <option key={m.drug} value={m.drug}>
                  {m.drug_label}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <ErrorNote>{error}</ErrorNote>
        {rows && rows.length === 0 && (
          <p className="text-sm text-ink-700">No stock of this medicine in this store.</p>
        )}
        {rows && rows.length > 0 && (
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Date</th>
                  <th className={TH}>Entry</th>
                  <th className={TH}>Batch</th>
                  <th className={`${TH} text-right`}>In / out</th>
                  <th className={`${TH} text-right`}>Balance</th>
                  <th className={TH}>By</th>
                  <th className={TH}>Checked by</th>
                  <th className={TH}>Client</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td className={TD}>{r.at ? formatDateTime(r.at) : "—"}</td>
                    <td className={TD}>{r.type}</td>
                    <td className={TD}>{r.batch}</td>
                    <td className={`${TD} text-right tabular-nums`}>
                      {r.quantity > 0 ? `+${r.quantity}` : r.quantity}
                    </td>
                    <td className={`${TD} text-right tabular-nums`}>{r.balance}</td>
                    <td className={TD}>{r.by}</td>
                    <td className={TD}>{r.checked_by}</td>
                    <td className={TD}>{r.client}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}
