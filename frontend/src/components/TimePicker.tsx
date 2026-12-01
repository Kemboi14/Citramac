import { useEffect, useId, useRef, useState } from "react";
import { Clock } from "lucide-react";

const HOURS = Array.from({ length: 12 }, (_, i) => i + 1);
const MINUTES = Array.from({ length: 12 }, (_, i) => i * 5);
const PERIODS = ["AM", "PM"] as const;
type Period = (typeof PERIODS)[number];

const pad = (n: number) => String(n).padStart(2, "0");

/** "14:05" → {hour 2, minute 5, period PM}; blank or malformed → null. */
function parse(value: string) {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const h24 = Number(match[1]);
  return {
    hour: h24 % 12 === 0 ? 12 : h24 % 12,
    minute: Number(match[2]),
    period: (h24 < 12 ? "AM" : "PM") as Period,
  };
}

function toValue(hour: number, minute: number, period: Period) {
  const h24 = (hour % 12) + (period === "PM" ? 12 : 0);
  return `${pad(h24)}:${pad(minute)}`;
}

/** "14:05" → "2:05 PM". */
export function formatTime12(value: string) {
  const t = parse(value);
  return t ? `${t.hour}:${pad(t.minute)} ${t.period}` : "";
}

function Column<T extends string | number>({
  label,
  options,
  selected,
  render,
  onPick,
}: {
  label: string;
  options: readonly T[];
  selected: T | undefined;
  render: (o: T) => string;
  onPick: (o: T) => void;
}) {
  return (
    <div
      role="listbox"
      aria-label={label}
      className="flex max-h-56 flex-col gap-0.5 overflow-y-auto p-1"
    >
      {options.map((o) => {
        const active = o === selected;
        return (
          <button
            key={String(o)}
            type="button"
            role="option"
            aria-selected={active}
            onClick={() => onPick(o)}
            ref={(el) => {
              if (active && el) el.scrollIntoView?.({ block: "nearest" });
            }}
            className={`rounded-md px-3 py-1.5 text-[13px] tabular-nums transition-colors ${
              active
                ? "bg-brand-green font-semibold text-on-primary"
                : "text-ink-700 hover:bg-surface-bg"
            }`}
          >
            {render(o)}
          </button>
        );
      })}
    </div>
  );
}

/**
 * A time field in the app's own style, replacing the browser's native time
 * pop-up (which can't be styled). Value is "HH:MM" in 24-hour time, exactly
 * like `<input type="time">`, so callers keep their state and API unchanged.
 * Minutes are offered in 5-minute steps; an existing off-step value is kept.
 */
export function TimePicker({
  value,
  onChange,
  required = false,
  className = "",
  placeholder = "Select time",
  "aria-label": ariaLabel,
}: {
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  className?: string;
  placeholder?: string;
  "aria-label"?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const current = parse(value);
  const hour = current?.hour ?? 9;
  const minute = current?.minute ?? 0;
  const period = current?.period ?? "AM";
  const minutes =
    current && !MINUTES.includes(current.minute)
      ? [...MINUTES, current.minute].sort((a, b) => a - b)
      : MINUTES;

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={ariaLabel ? `${ariaLabel}: ${formatTime12(value) || "not set"}` : undefined}
        onClick={() => setOpen((v) => !v)}
        className={`flex items-center justify-between gap-2 text-left normal-case tracking-normal ${className}`}
      >
        <span className={value ? "font-medium text-ink-900" : "text-ink-400"}>
          {formatTime12(value) || placeholder}
        </span>
        <Clock aria-hidden className="h-4 w-4 flex-shrink-0 text-ink-400" />
      </button>
      {/* Keeps the browser's own "please fill in this field" check on submit. */}
      <input
        tabIndex={-1}
        aria-hidden
        required={required}
        value={value}
        onChange={() => undefined}
        className="pointer-events-none absolute bottom-0 left-1/2 h-px w-px opacity-0"
      />
      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label={ariaLabel ?? "Choose a time"}
          className="absolute left-0 top-full z-30 mt-1.5 w-64 animate-scale-in overflow-hidden rounded-lg border border-surface-border bg-surface-card shadow-md"
        >
          <div className="grid grid-cols-3 divide-x divide-surface-border text-center">
            <Column
              label="Hour"
              options={HOURS}
              selected={current ? hour : undefined}
              render={(h) => String(h)}
              onPick={(h) => onChange(toValue(h, minute, period))}
            />
            <Column
              label="Minute"
              options={minutes}
              selected={current ? minute : undefined}
              render={pad}
              onPick={(m) => onChange(toValue(hour, m, period))}
            />
            <Column
              label="AM or PM"
              options={PERIODS}
              selected={current ? period : undefined}
              render={(p) => p}
              onPick={(p) => onChange(toValue(hour, minute, p))}
            />
          </div>
          <div className="flex items-center justify-between border-t border-surface-border px-3 py-2">
            <button
              type="button"
              onClick={() => onChange("")}
              className="text-[12px] font-semibold text-ink-500 hover:text-ink-900"
            >
              Clear
            </button>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded-md bg-brand-green px-3 py-1 text-[12px] font-semibold text-on-primary hover:bg-brand-green-dark"
            >
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
