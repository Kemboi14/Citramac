import type { IntakeField, IntakeSections } from "../../../../lib/carePathwayApi";
import { INTAKE_LABEL, INPUT } from "../../shared/styles";
import { CheckChoices, RadioChoices, SelectChoices } from "../../shared/ui";
import type { ValueSetsApi } from "../../shared/useValueSets";
import { ListTextarea } from "./ListTextarea";
import DateInput from "../../../../components/DateInput";

export type SectionValues = Record<string, unknown>;

export function sectionValues(sections: IntakeSections, key: string): SectionValues {
  // eslint-disable-next-line security/detect-object-injection -- keys come from the served schema.
  return sections[key] ?? {};
}

const text = (value: unknown) => (typeof value === "string" ? value : "");
const list = (value: unknown) => (Array.isArray(value) ? (value as string[]) : []);

/** One schema-driven control: label + input bound to a section value. */
export function FieldControl({
  idPrefix,
  field,
  value,
  vs,
  onChange,
  carriedFrom,
  pills = false,
  labelPrefix,
  wideClass = "sm:col-span-2",
}: {
  idPrefix: string;
  field: IntakeField;
  value: unknown;
  vs: ValueSetsApi;
  onChange: (value: unknown) => void;
  /** Where a pre-filled value came from (Registration / Triage), shown as a chip. */
  carriedFrom?: string;
  /** Render a multi-choice field as toggle pills (mockup `chips`). */
  pills?: boolean;
  /** Prefixed to the label, e.g. "Alcohol — Amount / pattern". */
  labelPrefix?: string;
  /** Column span of a full-width field in its grid. */
  wideClass?: string;
}) {
  const id = `${idPrefix}-${field.key}`;
  const wide = field.full || field.type === "multi" || field.type === "textarea";
  let control: React.ReactNode;
  switch (field.type) {
    case "textarea":
      control = (
        <ListTextarea
          id={id}
          rows={field.rows ?? 2}
          value={text(value)}
          required={field.required}
          onChange={onChange}
        />
      );
      break;
    case "select": {
      const options = vs.options(field.valueset ?? "");
      // A short answer (Yes / No, three options or fewer) is answered with one
      // click and shows every choice at once; longer lists stay a drop-down.
      control =
        options.length > 0 && options.length <= 3 ? (
          <RadioChoices
            name={id}
            labelledBy={`${id}-label`}
            options={options}
            value={text(value)}
            onChange={onChange}
          />
        ) : (
          <SelectChoices
            id={id}
            options={options}
            placeholder="— select —"
            value={text(value)}
            onChange={onChange}
          />
        );
      break;
    }
    case "multi": {
      const options = vs.options(field.valueset ?? "");
      // "None" stands alone: ticking it clears the rest, ticking another clears it.
      const pick = (codes: string[]) => {
        const before = list(value);
        if (!codes.includes("NONE") || codes.length === 1) return onChange(codes);
        onChange(before.includes("NONE") ? codes.filter((c) => c !== "NONE") : ["NONE"]);
      };
      if (pills) {
        control = (
          <PillChoices
            labelledBy={`${id}-label`}
            options={options}
            highlight={field.highlight ?? []}
            value={list(value)}
            onChange={pick}
          />
        );
        break;
      }
      control = (
        <CheckChoices
          options={options}
          value={list(value)}
          onChange={pick}
          columns={options.length > 6 ? 2 : undefined}
        />
      );
      break;
    }
    case "check":
      control = (
        <label className="flex items-center gap-2 text-[13px] text-ink-900">
          <input
            id={id}
            type="checkbox"
            checked={value === true}
            onChange={(e) => onChange(e.target.checked)}
          />
          {field.label}
        </label>
      );
      break;
    default:
      control = (
        <div className="flex items-center gap-2">
          {field.type === "date" ? (
            <DateInput
              id={id}
              className={INPUT}
              value={text(value)}
              required={field.required}
              onChange={(e) => onChange(e.target.value)}
            />
          ) : (
            <input
              id={id}
              type={
                field.type === "datetime"
                  ? "datetime-local"
                  : field.type === "number"
                    ? "number"
                    : "text"
              }
              className={INPUT}
              min={field.min}
              max={field.max}
              value={text(value)}
              required={field.required}
              onChange={(e) => onChange(e.target.value)}
            />
          )}
          {field.unit && <span className="text-xs text-ink-500">{field.unit}</span>}
        </div>
      );
  }
  return (
    <div className={`flex min-w-0 flex-col gap-1 ${wide ? wideClass : ""}`}>
      {field.type !== "check" && (
        <label id={`${id}-label`} htmlFor={id} className={`${INTAKE_LABEL} block`}>
          {labelPrefix ? `${labelPrefix} — ` : ""}
          {field.label}
          {field.required && <span className="ml-1 text-priority-red">*</span>}
          {field.restricted && (
            <span className="ml-1.5 rounded bg-priority-orange-tint px-1 text-[10px] text-priority-orange">
              restricted
            </span>
          )}
        </label>
      )}
      {control}
      {carriedFrom && (
        <p className="text-xs leading-5 text-brand-green-dark">
          ✓ Pre-filled from {carriedFrom} — confirm or update
        </p>
      )}
      {field.hint && <p className="text-xs leading-5 text-ink-700">{field.hint}</p>}
    </div>
  );
}

/** Toggle pills for a multi-choice field (mockup `.chipc`): chosen pills turn
 * green, or red for a highlighted (clinically significant) code. Each pill is
 * a real checkbox, so state is never conveyed by colour alone. */
function PillChoices({
  labelledBy,
  options,
  highlight,
  value,
  onChange,
}: {
  labelledBy: string;
  options: { code: string; display: string }[];
  highlight: string[];
  value: string[];
  onChange: (codes: string[]) => void;
}) {
  return (
    <div role="group" aria-labelledby={labelledBy} className="flex flex-wrap gap-2">
      {options.map((option) => {
        const on = value.includes(option.code);
        const hi = highlight.includes(option.code);
        const tone = on
          ? hi
            ? "border-priority-red bg-priority-red-tint text-priority-red"
            : "border-brand-green bg-brand-green-tint text-brand-green-dark"
          : "border-surface-border bg-surface-bg text-ink-900";
        return (
          <label
            key={option.code}
            className={`inline-flex min-h-[36px] max-w-full cursor-pointer items-center gap-2 whitespace-normal break-words rounded-full border px-3 py-1.5 text-[13px] font-medium leading-5 transition-colors ${tone}`}
          >
            <input
              type="checkbox"
              className="h-[15px] w-[15px]"
              checked={on}
              onChange={(e) =>
                onChange(
                  e.target.checked
                    ? [...value, option.code]
                    : value.filter((c) => c !== option.code),
                )
              }
            />
            {option.display}
          </label>
        );
      })}
    </div>
  );
}
