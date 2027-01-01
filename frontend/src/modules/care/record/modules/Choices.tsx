import { FIELD_LABEL } from "../../shared/styles";

/** A short list with every option in view, chosen in one tap (or the arrow keys).
 * Nothing is chosen beforehand: each answer is the clinician's own. */
export function Choices({
  label,
  name,
  options,
  value,
  onChange,
  none,
  disabled,
  className = "",
}: {
  label: string;
  name: string;
  options: { code: string; display: string }[];
  value: string;
  onChange: (code: string) => void;
  /** An optional question: the words for leaving it unanswered. */
  none?: string;
  disabled?: boolean;
  className?: string;
}) {
  const shown = none === undefined ? options : [{ code: "", display: none }, ...options];
  return (
    <fieldset disabled={disabled} className={`min-w-0 ${className}`}>
      <legend className={FIELD_LABEL}>{label}</legend>
      <div className="mt-1.5 flex flex-wrap gap-2">
        {shown.map((option) => (
          <label
            key={option.code}
            className={disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer"}
          >
            <input
              type="radio"
              name={name}
              required={none === undefined}
              className="peer sr-only"
              checked={value === option.code}
              onChange={() => onChange(option.code)}
            />
            <span className="flex min-h-[40px] items-center border border-surface-border px-3.5 text-[13px] text-ink-900 transition-colors hover:border-brand-green peer-checked:border-brand-green peer-checked:bg-brand-green-tint peer-checked:font-semibold peer-checked:text-brand-green peer-focus-visible:ring-2 peer-focus-visible:ring-brand-green">
              {option.display}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
