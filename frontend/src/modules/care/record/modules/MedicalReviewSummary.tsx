import { Fragment, useId, useState, type ReactNode } from "react";
import {
  ORDER_STATUS_LABEL,
  type MedicalReviewSummary as Summary,
  type VitalRow,
} from "../../../../lib/carePathwayApi";
import { formatDate, formatDateTime } from "../../shared/format";
import { TABLE, TD, TH } from "../../shared/styles";
import { Tag } from "../../shared/ui";

const HOUR = 3_600_000;
const TONE = new Map([
  ["warn", "text-priority-orange"],
  ["bad", "text-priority-red"],
]);

function DataTable({
  label,
  columns,
  rows,
}: {
  label: string;
  columns: string[];
  rows: { id: string; cells: ReactNode[] }[];
}) {
  return (
    <div className="overflow-x-auto border border-surface-border">
      <table
        aria-label={label}
        className={`${TABLE} [&_td:first-child]:min-w-[104px] [&_tbody_tr:last-child_td]:border-b-0`}
      >
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col" className={TH}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              {row.cells.map((cell, index) => (
                <td key={columns.at(index)} className={TD}>
                  {cell || cell === 0 ? cell : "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A score is a call to act only while its readings are recent. */
function isOld(vitals: VitalRow, now: number) {
  return now - new Date(vitals.recorded_at).getTime() >= 24 * HOUR;
}

/** The few things in the record that need action before deciding. Everything
 * else stays in its own record, one click away (MedicalReviewSummary). */
export function MedicalReviewWarnings({ data, now }: { data: Summary; now: number }) {
  const { vitals, labs } = data;
  const warnings: string[] = [];
  if (vitals?.ews && !isOld(vitals, now) && vitals.ews.response.tone !== "ok")
    warnings.push(`${vitals.ews.label} — ${vitals.ews.response.text}`);
  const open = labs.results.filter((r) => r.critical || r.needs_acknowledging);
  if (open.length)
    warnings.push(
      `Laboratory results needing attention: ${open.map((r) => `${r.name} ${r.value} ${r.unit}`.trim()).join(", ")}.`,
    );
  if (!warnings.length) return null;
  return (
    <ul className="flex flex-col gap-1 text-[13px] font-semibold text-priority-orange">
      {warnings.map((text) => (
        <li key={text}>{text}</li>
      ))}
    </ul>
  );
}

type Tab = "diagnoses" | "medicines" | "laboratory" | "vitals" | "history";

/** What the record holds, read-only: one table at a time, none until asked for.
 * Allergies, priority and alerts are in the client banner above, and earlier
 * reviews on the History tab, so neither is repeated. */
export function MedicalReviewSummary({ data }: { data: Summary }) {
  const id = useId();
  const [open, setOpen] = useState<Tab | null>(null);
  const { diagnoses, vitals, medicines, labs, reported_medicines, intake } = data;
  const tabs: [Tab, string, number][] = [
    ["diagnoses", "Diagnoses", diagnoses.length],
    ["medicines", "Medicines", medicines.length + reported_medicines.length],
    ["laboratory", "Laboratory", labs.results.length + labs.pending.length],
    ["vitals", "Vital signs", vitals ? 1 : 0],
    ["history", "Medical history", intake.history.length],
  ];
  const current = tabs.find(([tab]) => tab === open);

  return (
    <div>
      <div role="group" aria-label="Client record" className="flex flex-wrap gap-2">
        {tabs.map(([tab, label, count]) => (
          <button
            key={tab}
            type="button"
            aria-expanded={open === tab}
            aria-controls={`${id}-panel`}
            onClick={() => setOpen(open === tab ? null : tab)}
            className={`border px-3 py-1.5 text-[12.5px] font-semibold transition-colors ${
              open === tab
                ? "border-brand-green bg-brand-green-tint text-brand-green"
                : "border-surface-border text-ink-700 hover:border-brand-green"
            }`}
          >
            {label}
            {count === 0 && <span className="font-normal text-ink-500"> · none</span>}
          </button>
        ))}
      </div>
      <div id={`${id}-panel`} className={current ? "mt-3" : ""}>
        {current && current[2] === 0 && (
          <p className="text-[13px] text-ink-500">
            Nothing recorded under {current[1].toLowerCase()}.
          </p>
        )}
        {open === "diagnoses" && diagnoses.length > 0 && (
          <DataTable
            label="Diagnoses"
            columns={["Date", "Type", "Name (ICD-11)", "Certainty", "Status"]}
            rows={diagnoses.map((d) => ({
              id: d.id,
              cells: [
                formatDate(d.noted_at),
                d.primary ? "Primary" : "Secondary",
                [d.code, d.name].filter(Boolean).join(" "),
                d.certainty,
                d.status,
              ],
            }))}
          />
        )}
        {open === "medicines" && medicines.length + reported_medicines.length > 0 && (
          <DataTable
            label="Medicines"
            columns={["Medicine", "Dose", "Source", "Status"]}
            rows={[
              ...medicines.map((m) => ({
                id: m.id,
                cells: [
                  m.drug,
                  [m.dose, m.route, m.frequency].filter(Boolean).join(" · "),
                  "Prescribed here",
                  m.status === "on-hold" ? (
                    <Tag tone="risk">{ORDER_STATUS_LABEL[m.status]}</Tag>
                  ) : (
                    ORDER_STATUS_LABEL[m.status]
                  ),
                ],
              })),
              ...reported_medicines.map((m, index) => ({
                id: `reported-${index}`,
                cells: [
                  m.name,
                  [m.dose, m.route, m.frequency].filter(Boolean).join(" · "),
                  "Reported by client",
                  m.status,
                ],
              })),
            ]}
          />
        )}
        {open === "laboratory" && labs.results.length + labs.pending.length > 0 && (
          <DataTable
            label="Laboratory"
            columns={["Date", "Test", "Result", "Reference", "Status"]}
            rows={[
              ...labs.results.map((r) => ({
                id: r.id,
                cells: [
                  formatDate(r.recorded_at),
                  r.name,
                  `${r.value} ${r.unit}`.trim(),
                  r.reference_range,
                  <Fragment key="status">
                    {r.critical ? (
                      <Tag tone="risk">Critical</Tag>
                    ) : r.abnormal ? (
                      <Tag tone="warn">Abnormal</Tag>
                    ) : (
                      "Not flagged"
                    )}
                    {r.needs_acknowledging && <div>Not yet acknowledged</div>}
                    {r.correction_pending && <div>Correction awaiting validation</div>}
                  </Fragment>,
                ],
              })),
              ...labs.pending.map((o) => ({
                id: o.id,
                cells: [formatDate(o.ordered_at), o.name, "Awaiting result", "", o.status],
              })),
            ]}
          />
        )}
        {open === "vitals" && vitals && (
          <DataTable
            label="Vital signs"
            columns={["Taken", "BP", "Pulse", "Resp.", "Temp", "SpO₂", "Glucose", "AVPU", "Score"]}
            rows={[
              {
                id: vitals.id,
                cells: [
                  formatDateTime(vitals.recorded_at),
                  vitals.systolic_bp != null && vitals.diastolic_bp != null
                    ? `${vitals.systolic_bp}/${vitals.diastolic_bp}`
                    : "",
                  vitals.heart_rate,
                  vitals.respiratory_rate,
                  vitals.temperature_c != null ? `${vitals.temperature_c} °C` : "",
                  vitals.spo2 != null
                    ? `${vitals.spo2}%${vitals.supplemental_o2 ? " on O₂" : ""}`
                    : "",
                  vitals.blood_glucose_mmol != null ? `${vitals.blood_glucose_mmol} mmol/L` : "",
                  vitals.consciousness,
                  vitals.ews && (
                    <span
                      key="ews"
                      className={`font-semibold ${TONE.get(vitals.ews.response.tone) ?? ""}`}
                    >
                      {vitals.ews.label}
                    </span>
                  ),
                ],
              },
            ]}
          />
        )}
        {open === "history" && intake.history.length > 0 && (
          <DataTable
            label="Medical history"
            columns={["Question", "Answer"]}
            rows={intake.history.map((row) => ({ id: row.label, cells: [row.label, row.value] }))}
          />
        )}
      </div>
    </div>
  );
}
