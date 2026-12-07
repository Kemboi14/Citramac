import type { IntakeField } from "../../../../lib/carePathwayApi";
import { INPUT, INTAKE_LABEL } from "../../shared/styles";
import type { ValueSetsApi } from "../../shared/useValueSets";

/** One note per chosen answer: each ticked symptom gets its own row, named,
 * with a box for what the clinician observed. Rows follow the ticks above. */
export function KeyedNotes({
  idPrefix,
  field,
  chosen,
  value,
  vs,
  onChange,
}: {
  idPrefix: string;
  field: IntakeField;
  chosen: string[];
  value: unknown;
  vs: ValueSetsApi;
  onChange: (value: Record<string, string>) => void;
}) {
  const notes =
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, string>)
      : {};
  const valueset = field.valueset ?? "";
  const id = `${idPrefix}-${field.key}`;
  return (
    <div className="flex flex-col gap-2">
      <div id={`${id}-label`} className={INTAKE_LABEL}>
        {field.label}
      </div>
      {chosen.length === 0 ? (
        <p className="text-[13px] text-ink-500">Tick a symptom above to describe it.</p>
      ) : (
        <ul className="divide-y divide-surface-border overflow-hidden rounded-lg border border-surface-border bg-surface-card">
          {chosen.map((code) => {
            const rowId = `${id}-${code}`;
            return (
              <li
                key={code}
                className="grid grid-cols-1 gap-2 px-4 py-3 sm:grid-cols-[13rem_1fr] sm:items-start sm:gap-4"
              >
                <label htmlFor={rowId} className="pt-2 text-[13px] font-semibold text-ink-900">
                  {vs.label(valueset, code)}
                </label>
                <textarea
                  id={rowId}
                  rows={2}
                  className={`${INPUT} min-h-[3.25rem] resize-y`}
                  placeholder={field.placeholder}
                  // eslint-disable-next-line security/detect-object-injection -- served code.
                  value={notes[code] ?? ""}
                  onChange={(e) => onChange({ ...notes, [code]: e.target.value })}
                />
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
