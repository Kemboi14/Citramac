import type { IntakeField } from "../../../../lib/carePathwayApi";
import { INTAKE_LABEL } from "../../shared/styles";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import type { ValueSetsApi } from "../../shared/useValueSets";

/** One note per chosen answer: each ticked symptom gets its own row, named,
 * with a box for what the clinician observed, in two columns. Rows follow the
 * ticks above. */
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
        // Two columns on a wide screen; each box starts one line high and grows as
        // the clinician writes, so many ticked symptoms don't lengthen the form.
        <ul className="grid grid-cols-1 gap-x-6 gap-y-3 rounded-lg border border-surface-border bg-surface-card p-4 lg:grid-cols-2">
          {chosen.map((code) => {
            const rowId = `${id}-${code}`;
            return (
              <li key={code} className="flex min-w-0 flex-col gap-1">
                <label htmlFor={rowId} className="text-[13px] font-medium text-ink-900">
                  {vs.label(valueset, code)}
                </label>
                <AutoResizeTextarea
                  id={rowId}
                  rows={1}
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
