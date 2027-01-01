import type { InterventionContext } from "../../../../lib/carePathwayApi";

/** What the record already holds, so nothing is typed twice (v4
 * `appendModuleRecord`). Opened on request: the banner shows the alerts. */
export function ClinicalContext({ context }: { context: InterventionContext }) {
  const rows: [string, string, string?][] = [
    ["Allergies", context.allergies || "Not recorded"],
    ["Diagnosis", context.diagnoses.join("; ") || "Not recorded"],
    [
      "Risk",
      context.risk || "No signed risk formulation recorded",
      context.risk_change_72h ? `Next 24–72 h: ${context.risk_change_72h}` : undefined,
    ],
    ["Active alerts", context.alerts.join("; ") || "None recorded"],
    ["Current medicines", context.medicines.join("; ") || "No current medication recorded"],
  ];
  return (
    <details className="border border-surface-border px-3.5">
      <summary className="flex min-h-[36px] cursor-pointer items-center text-[13px] font-semibold text-ink-900">
        Clinical context
      </summary>
      {rows.map(([label, value, source]) => (
        <div
          key={label}
          className="grid grid-cols-[130px_1fr] gap-3 border-t border-surface-border py-2.5 text-[13px]"
        >
          <span className="font-semibold text-ink-500">{label}</span>
          <span className="text-ink-900">
            {value}
            {source && <span className="mt-0.5 block text-[12px] text-ink-500">{source}</span>}
          </span>
        </div>
      ))}
    </details>
  );
}
