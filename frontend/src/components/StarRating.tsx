import { Star } from "lucide-react";
import { useState } from "react";

const LABELS = ["", "Very poor", "Poor", "Fair", "Good", "Excellent"];

/** Read-only stars, e.g. in a table. `null` (no rating given) shows a dash. */
export function StarDisplay({ value, size = 16 }: { value: number | null; size?: number }) {
  if (value === null) return <span className="text-ink-500">—</span>;
  return (
    <span className="inline-flex items-center gap-0.5" aria-label={`${value} of 5 stars`}>
      {[1, 2, 3, 4, 5].map((n) => (
        <Star
          key={n}
          aria-hidden="true"
          style={{ width: size, height: size }}
          className={n <= value ? "fill-amber-400 text-amber-400" : "text-ink-300"}
        />
      ))}
    </span>
  );
}

/** A 1–5 star picker, keyboard operable as a radio group. */
export function StarInput({
  value,
  onChange,
  label,
}: {
  value: number | null;
  onChange: (value: number) => void;
  label: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const shown = hover ?? value ?? 0;
  return (
    <div className="flex items-center gap-3">
      <div
        role="radiogroup"
        aria-label={label}
        className="flex items-center gap-1"
        onMouseLeave={() => setHover(null)}
      >
        {[1, 2, 3, 4, 5].map((n) => (
          <button
            key={n}
            type="button"
            role="radio"
            aria-checked={value === n}
            aria-label={`${n} star${n === 1 ? "" : "s"} — ${LABELS[n]}`}
            onMouseEnter={() => setHover(n)}
            onClick={() => onChange(n)}
            className="rounded p-0.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-green"
          >
            <Star
              aria-hidden="true"
              className={`h-7 w-7 transition-colors ${n <= shown ? "fill-amber-400 text-amber-400" : "text-ink-300"}`}
            />
          </button>
        ))}
      </div>
      <span className="text-[13px] text-ink-600">{shown ? LABELS[shown] : "Not rated"}</span>
    </div>
  );
}
