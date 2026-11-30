import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import { useCanManagePharmacy } from "./pharmacyAccess";
import {
  DRUG_KIND_SHORT,
  addProductIngredient,
  listMedicinesNeedingIngredients,
  listProductIngredients,
  removeProductIngredient,
  searchDrugIndex,
  type DrugIndexEntry,
  type ProductIngredient,
} from "../../lib/pharmacyApi";
import { formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field, PageHeader } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";

/**
 * Which ingredient(s) each medicine contains. Kenya Core's product codes don't
 * say, so the pharmacist records it once per product; a coded allergy then
 * matches the product by ingredient code at prescribing, as well as by name.
 * A link is removed with a reason, never edited; every change is audited.
 */
export function MedicineIngredientsPage() {
  const { accessToken } = useAuth();
  const canManage = useCanManagePharmacy();
  const [needs, setNeeds] = useState<DrugIndexEntry[] | null>(null);
  const [selected, setSelected] = useState<DrugIndexEntry | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadNeeds = useCallback(async () => {
    if (!accessToken) return;
    try {
      setNeeds(await listMedicinesNeedingIngredients(accessToken));
    } catch (e) {
      setError(errorText(e, "Couldn't load the medicines in use."));
    }
  }, [accessToken]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount.
    void loadNeeds();
  }, [loadNeeds]);

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Pharmacy & medication"
        title="Medicine ingredients"
        subtitle="Record what each medicine contains, so allergy checks match it by ingredient code."
      />
      <ErrorNote>{error}</ErrorNote>

      <MedicineSearch onPick={setSelected} />

      {selected && (
        <IngredientsCard
          key={selected.code}
          medicine={selected}
          canManage={canManage}
          onChanged={() => void loadNeeds()}
          onClose={() => setSelected(null)}
        />
      )}

      <Card
        title="Stocked or prescribed here, ingredients not recorded"
        bodyClassName="overflow-x-auto"
      >
        {needs === null ? (
          <p className="p-[18px] text-sm text-ink-700">Loading…</p>
        ) : needs.length === 0 ? (
          <p className="p-[18px] text-sm text-ink-700">
            Every medicine stocked or prescribed here has its ingredients recorded.
          </p>
        ) : (
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Medicine</th>
                <th className={TH}>Kind</th>
                <th className={TH}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {needs.map((d) => (
                <tr key={d.code}>
                  <td className={TD}>
                    {d.label} <span className="text-ink-500">{d.code}</span>
                  </td>
                  <td className={TD}>{DRUG_KIND_SHORT[d.kind]}</td>
                  <td className={`${TD} text-right`}>
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => setSelected(d)}
                    >
                      {canManage ? "Record ingredients" : "View"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function MedicineSearch({ onPick }: { onPick: (d: DrugIndexEntry) => void }) {
  const { accessToken } = useAuth();
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function search() {
    if (!accessToken || query.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, query.trim(), ["PRODUCT", "LOCAL"]));
      setError(null);
    } catch (e) {
      setError(errorText(e, "Couldn't search the drug index."));
    }
  }

  return (
    <Card title="Find a medicine">
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Medicine" htmlFor="ing-search" className="min-w-64 flex-1">
            <input
              id="ing-search"
              className={INPUT}
              value={query}
              placeholder="Search products and local entries (2+ letters)"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void search();
                }
              }}
            />
          </Field>
          <button
            type="button"
            className={BTN_GHOST}
            disabled={query.trim().length < 2}
            onClick={() => void search()}
          >
            Search
          </button>
        </div>
        <ErrorNote>{error}</ErrorNote>
        {matches && matches.length === 0 && (
          <p className="text-[13px] text-ink-700">No medicine matches “{query}”.</p>
        )}
        {matches && matches.length > 0 && (
          <ul className="flex max-h-56 flex-col overflow-y-auto rounded-lg border border-surface-border">
            {matches.map((m) => (
              <li key={m.code}>
                <button
                  type="button"
                  className="w-full px-3 py-2 text-left text-[13px] hover:bg-surface-bg"
                  onClick={() => {
                    onPick(m);
                    setMatches(null);
                  }}
                >
                  {m.label}{" "}
                  <span className="text-ink-500">
                    {m.code} · {DRUG_KIND_SHORT[m.kind]}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

function IngredientsCard({
  medicine,
  canManage,
  onChanged,
  onClose,
}: {
  medicine: DrugIndexEntry;
  canManage: boolean;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { accessToken } = useAuth();
  const [links, setLinks] = useState<ProductIngredient[] | null>(null);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[] | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      setLinks((await listProductIngredients(accessToken, medicine.code)).results);
    } catch (e) {
      setError(errorText(e, "Couldn't load the ingredients."));
    }
  }, [accessToken, medicine.code]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch when the medicine changes.
    void load();
  }, [load]);

  async function search() {
    if (!accessToken || query.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, query.trim(), ["INGREDIENT"]));
      setError(null);
    } catch (e) {
      setError(errorText(e, "Couldn't search the ingredient list."));
    }
  }

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
      onChanged();
    } catch (e) {
      setError(errorText(e, "Couldn't save. Nothing was changed — try again."));
    } finally {
      setBusy(false);
    }
  }

  const active = (links ?? []).filter((l) => !l.removed_at);
  const removed = (links ?? []).filter((l) => l.removed_at);

  return (
    <Card
      title={`${medicine.label} (${medicine.code})`}
      aside={
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="flex flex-col gap-3">
        {medicine.kind === "LOCAL" && (
          <Callout tone="warning">
            This is a local entry, not nationally coded. Its ingredients can still be recorded.
          </Callout>
        )}
        <ErrorNote>{error}</ErrorNote>
        {links === null ? (
          <p className="text-[13px] text-ink-700">Loading…</p>
        ) : active.length === 0 ? (
          <p className="text-[13px] text-ink-700">
            No ingredients recorded. Allergies are matched to this medicine by name only.
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {active.map((l) => (
              <li
                key={l.id}
                className="flex flex-col gap-2 rounded-lg border border-surface-border p-2 text-[13px]"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <strong>{l.ingredient_label}</strong>
                  <span className="text-ink-500">{l.ingredient}</span>
                  <span className="text-[12px] text-ink-500">
                    recorded by {l.added_by_name || "—"}, {formatDateTime(l.added_at)}
                  </span>
                  {canManage && removing !== l.id && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => {
                        setRemoving(l.id);
                        setReason("");
                      }}
                    >
                      Remove
                    </button>
                  )}
                </div>
                {removing === l.id && (
                  <div className="flex flex-wrap items-end gap-2">
                    <Field
                      label="Why remove it?"
                      htmlFor={`rm-${l.id}`}
                      className="min-w-64 flex-1"
                    >
                      <input
                        id={`rm-${l.id}`}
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
                          await removeProductIngredient(accessToken!, l.id, reason.trim());
                          setRemoving(null);
                        })
                      }
                    >
                      Remove ingredient
                    </button>
                    <button type="button" className={BTN_GHOST} onClick={() => setRemoving(null)}>
                      Cancel
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}

        {canManage && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Add an ingredient" htmlFor="ing-add" className="min-w-64 flex-1">
                <input
                  id="ing-add"
                  className={INPUT}
                  value={query}
                  placeholder="Search the national ingredient list"
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void search();
                    }
                  }}
                />
              </Field>
              <button
                type="button"
                className={BTN_GHOST}
                disabled={query.trim().length < 2}
                onClick={() => void search()}
              >
                Search
              </button>
            </div>
            {matches && matches.length === 0 && (
              <p className="text-[13px] text-ink-700">No national ingredient matches.</p>
            )}
            {matches && matches.length > 0 && (
              <ul className="flex max-h-48 flex-col overflow-y-auto rounded-lg border border-surface-border">
                {matches.map((m) => (
                  <li key={m.code}>
                    <button
                      type="button"
                      disabled={busy}
                      className="w-full px-3 py-2 text-left text-[13px] hover:bg-surface-bg"
                      onClick={() =>
                        void act(async () => {
                          await addProductIngredient(accessToken!, medicine.code, m.code);
                          setMatches(null);
                          setQuery("");
                        })
                      }
                    >
                      {m.generic_name} <span className="text-ink-500">{m.code}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {removed.length > 0 && (
          <details className="text-[12.5px] text-ink-700">
            <summary className="cursor-pointer">Removed ({removed.length})</summary>
            <ul className="mt-1 flex flex-col gap-1">
              {removed.map((l) => (
                <li key={l.id}>
                  {l.ingredient_label} ({l.ingredient}) — removed by {l.removed_by_name || "—"},{" "}
                  {l.removed_at && formatDateTime(l.removed_at)}: {l.removal_reason}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </Card>
  );
}
