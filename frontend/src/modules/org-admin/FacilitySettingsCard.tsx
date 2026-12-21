import { useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  getFacilitySettings,
  updateFacilitySettings,
  type FacilitySettings,
} from "../../lib/carePathwayApi";
import { formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT } from "../care/shared/styles";
import { Card, ErrorNote, Tag } from "../care/shared/ui";
import { useRecordData } from "../care/record/useRecordData";
import { errorText } from "../care/triage/helpers";

type Row = { code?: string; display: string; active: boolean; standard: boolean };

/** Org Admin: the facility's own waiting areas, offered at triage under "Where
 * the person waits", and the patient category a new registration starts with
 * (clinical meeting 2026-12-18). Every change is audited. */
export function FacilitySettingsCard() {
  const { accessToken } = useAuth();
  const { data, error } = useRecordData(
    "facility-settings",
    0,
    (token) => getFacilitySettings(token),
    "Couldn't load the facility settings.",
  );
  const [saved, setSaved] = useState<FacilitySettings | null>(null);
  const settings = saved ?? data;
  const [rows, setRows] = useState<Row[] | null>(null);
  const [category, setCategory] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const areas: Row[] = rows ?? settings?.waiting_areas ?? [];
  const chosenCategory = category ?? settings?.default_patient_category ?? "";
  const dirty = rows !== null || category !== null;
  const readOnly = !settings?.can_edit;

  const blankName = areas.some((a) => !a.display.trim());

  const update = (i: number, patch: Partial<Row>) => {
    setNotice(null);
    setRows(areas.map((row, j) => (j === i ? { ...row, ...patch } : row)));
  };

  const discard = () => {
    setRows(null);
    setCategory(null);
    setSaveError(null);
  };

  async function save() {
    if (!accessToken || busy) return;
    setBusy(true);
    setSaveError(null);
    setNotice(null);
    try {
      const next = await updateFacilitySettings(accessToken, {
        ...(rows
          ? {
              waiting_areas: rows.map(({ code, display, active }) => ({
                ...(code ? { code } : {}),
                display,
                active,
              })),
            }
          : {}),
        ...(category !== null ? { default_patient_category: category } : {}),
      });
      setSaved(next);
      setRows(null);
      setCategory(null);
      setNotice("Facility settings saved.");
    } catch (err) {
      setSaveError(errorText(err, "Couldn't save the facility settings."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Waiting areas and new-client defaults" className="mt-6">
      <ErrorNote>{error ?? saveError}</ErrorNote>
      {!settings ? (
        !error && <p className="text-[13px] text-ink-500">Loading…</p>
      ) : (
        <div className="flex flex-col gap-4 text-[13px]">
          <div>
            <p className="font-semibold text-ink-900">Waiting areas</p>
            <p className="mb-2 text-[12px] text-ink-500">
              Offered at triage under “Where the person waits”. Rename or stop using the standard
              areas to match this facility, and add your own. “Ward bed” still means an admission is
              being considered.
            </p>
            <ul className="flex flex-col gap-2">
              {areas.map((area, i) => (
                <li key={area.code ?? `new-${i}`} className="flex flex-wrap items-center gap-2">
                  <input
                    aria-label="Waiting area name"
                    className={`${INPUT} basis-full sm:min-w-[16rem] sm:flex-1 sm:basis-auto`}
                    value={area.display}
                    maxLength={80}
                    disabled={readOnly}
                    onChange={(e) => update(i, { display: e.target.value })}
                  />
                  <label className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={area.active}
                      disabled={readOnly}
                      onChange={(e) => update(i, { active: e.target.checked })}
                    />
                    In use
                  </label>
                  {area.standard ? (
                    <Tag tone="neutral">standard</Tag>
                  ) : (
                    !area.code &&
                    !readOnly && (
                      <button
                        type="button"
                        className={`${BTN_GHOST} ${BTN_SM}`}
                        onClick={() => {
                          setNotice(null);
                          setRows(areas.filter((_, j) => j !== i));
                        }}
                      >
                        Remove
                      </button>
                    )
                  )}
                </li>
              ))}
            </ul>
            {!readOnly && (
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM} mt-2`}
                onClick={() => {
                  setNotice(null);
                  setRows([...areas, { display: "", active: true, standard: false }]);
                }}
              >
                Add a waiting area
              </button>
            )}
          </div>
          <label className="flex max-w-sm flex-col gap-1">
            <span className="font-semibold text-ink-900">New clients start as</span>
            <select
              className={INPUT}
              value={chosenCategory}
              disabled={readOnly}
              onChange={(e) => {
                setNotice(null);
                setCategory(e.target.value);
              }}
            >
              <option value="">Outpatient (platform default)</option>
              {settings.patient_categories.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.display}
                </option>
              ))}
            </select>
          </label>
          {settings.changed_at && (
            <p className="text-[12px] text-ink-500">
              Last changed by {settings.changed_by} · {formatDateTime(settings.changed_at)}
            </p>
          )}
          {!readOnly && (
            <div className="flex flex-wrap items-center gap-2 border-t border-surface-border pt-3">
              <button
                type="button"
                className={BTN}
                disabled={busy || !dirty || blankName}
                onClick={() => void save()}
              >
                {busy ? "Saving…" : "Save facility settings"}
              </button>
              {dirty && (
                <button type="button" className={BTN_GHOST} disabled={busy} onClick={discard}>
                  Discard changes
                </button>
              )}
              {dirty && blankName && (
                <span className="text-[12px] text-priority-red">
                  Give every waiting area a name, or remove it.
                </span>
              )}
              {!dirty && notice && (
                <span role="status" className="text-[12px] font-semibold text-brand-green-dark">
                  {notice}
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
