/** A row of tabs: one job per tab (same look as Follow-up's lists). */
export function TabBar<T extends string>({
  label,
  tabs,
  value,
  onChange,
}: {
  label: string;
  tabs: { key: T; label: string; badge?: number | string }[];
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div
      role="tablist"
      aria-label={label}
      className="flex flex-wrap gap-1.5 border-b border-surface-border pb-2.5"
    >
      {tabs.map((t) => {
        const active = t.key === value;
        return (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(t.key)}
            className={`whitespace-nowrap rounded-lg px-3 py-2 text-[13px] font-semibold transition-colors duration-150 ${
              active
                ? "bg-brand-green text-on-primary"
                : "text-ink-500 hover:bg-surface-bg hover:text-ink-900"
            }`}
          >
            {t.label}
            {t.badge !== undefined && t.badge !== 0 && (
              <span
                className={`ml-2 rounded-full px-1.5 py-0.5 text-[10px] ${active ? "bg-white/25" : "bg-priority-orange-tint text-priority-orange"}`}
              >
                {t.badge}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
