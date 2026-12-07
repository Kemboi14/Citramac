import type { IntakeField, IntakeSectionSpec } from "../../../../lib/carePathwayApi";
import type { ValueSetsApi } from "../../shared/useValueSets";
import { KeyedNotes } from "./KeyedNotes";
import { FieldControl, type SectionValues } from "./fields";

/** Renders every field of a section from the served schema. `skip` hides
 * fields a specialised section draws itself; a `show_when` field is shown only
 * while its controlling answer allows it, and is cleared when hidden (X-08). */
/** A `show_when` rule holds when the answer (one code, or any ticked code) is listed. */
function shownFor(rule: { in: string[] }, answer: unknown) {
  const answers = Array.isArray(answer) ? answer : [answer ?? ""];
  return answers.some((a) => rule.in.includes(String(a)));
}

export function SchemaSection({
  spec,
  values,
  vs,
  onChange,
  skip = [],
  sources,
}: {
  spec: IntakeSectionSpec;
  values: SectionValues;
  vs: ValueSetsApi;
  onChange: (fieldKey: string, value: unknown) => void;
  skip?: string[];
  sources?: Record<string, { stage?: string; version?: number } | undefined>;
}) {
  const visible = (f: IntakeField) =>
    !f.show_when || shownFor(f.show_when, values[f.show_when.field]);
  const fields = spec.fields.filter((f) => !skip.includes(f.key) && visible(f));
  const change = (key: string, value: unknown) => {
    onChange(key, value);
    for (const dependent of spec.fields) {
      if (dependent.show_when?.field === key && !shownFor(dependent.show_when, value)) {
        onChange(dependent.key, undefined);
      }
    }
  };
  const groups: { name: string; fields: IntakeField[] }[] = [];
  for (const field of fields) {
    const name = field.group ?? "";
    const last = groups[groups.length - 1];
    if (last && last.name === name) last.fields.push(field);
    else groups.push({ name, fields: [field] });
  }
  return (
    <div>
      {groups.map((group, index) => (
        <section
          key={`${group.name}-${index}`}
          aria-label={group.name || undefined}
          className={
            group.name ? "mt-5 overflow-hidden rounded-lg border border-surface-border" : undefined
          }
        >
          {group.name && (
            <h4 className="border-b border-surface-border bg-surface-bg px-4 py-2.5 text-[14px] font-semibold text-ink-900">
              {group.name}
            </h4>
          )}
          {/* A named group lays short questions out in aligned columns to keep the form short;
              text boxes and follow-ups take the full width. */}
          <div
            className={
              group.name
                ? "grid grid-cols-1 items-start gap-x-8 gap-y-5 px-4 py-4 sm:grid-cols-2 xl:grid-cols-3"
                : "divide-y divide-surface-border"
            }
          >
            {group.fields.map((field) => {
              // eslint-disable-next-line security/detect-object-injection -- schema key.
              const source = sources?.[field.key];
              const followUp = Boolean(field.show_when);
              return (
                <div
                  key={field.key}
                  className={
                    group.name
                      ? followUp || field.type === "textarea" || field.full
                        ? "col-span-full"
                        : "min-w-0"
                      : followUp
                        ? "!border-t-0 pb-4 pl-4 sm:ml-1"
                        : "py-4 first:pt-1 last:pb-1"
                  }
                >
                  <div
                    className={
                      group.name
                        ? "" // a grouped follow-up is a plain full row, aligned with the columns
                        : followUp
                          ? "border-l-2 border-brand-green/40 pl-4"
                          : field.type === "textarea" || field.type === "multi" || field.full
                            ? ""
                            : "max-w-md"
                    }
                  >
                    {field.type === "keyed_notes" ? (
                      <KeyedNotes
                        idPrefix={`intake-${spec.key}`}
                        field={field}
                        chosen={
                          Array.isArray(values[field.keyed_on ?? ""])
                            ? (values[field.keyed_on ?? ""] as string[])
                            : []
                        }
                        value={values[field.key]}
                        vs={vs}
                        onChange={(value) => change(field.key, value)}
                      />
                    ) : (
                      <FieldControl
                        idPrefix={`intake-${spec.key}`}
                        field={field}
                        value={values[field.key]}
                        vs={vs}
                        onChange={(value) => change(field.key, value)}
                        dropdown={Boolean(group.name)}
                        carriedFrom={
                          source
                            ? `${source.stage ?? "an earlier step"}${source.version ? ` v${source.version}` : ""}`
                            : undefined
                        }
                      />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}
