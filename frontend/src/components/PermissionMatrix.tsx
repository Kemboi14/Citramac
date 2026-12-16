import { Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { Permission } from "../lib/governanceApi";
import { ConfirmDialog } from "./ConfirmDialog";

/**
 * The permission catalogue (backend apps/accounts/catalogue.py) grouped by area:
 * each permission's plain-language name, what it allows, and its code. Used by
 * both Roles & Permissions screens.
 */
export function PermissionMatrix({
  permissions,
  selected,
  disabled,
  onToggle,
}: {
  permissions: Permission[];
  selected: Set<number>;
  disabled?: boolean;
  onToggle: (id: number) => void;
}) {
  const [query, setQuery] = useState("");
  const [showDetails, setShowDetails] = useState(false);
  const groups = useMemo(() => {
    const result = new Map<string, Permission[]>();
    for (const permission of permissions) {
      const key = permission.module_label || "Other";
      result.set(key, [...(result.get(key) ?? []), permission]);
    }
    return [...result.entries()];
  }, [permissions]);
  const normalizedQuery = query.trim().toLowerCase();
  const visibleGroups = groups
    .map(
      ([module, items]) =>
        [
          module,
          items.filter(
            (permission) =>
              !normalizedQuery ||
              `${permission.label} ${permission.codename} ${permission.description} ${module}`
                .toLowerCase()
                .includes(normalizedQuery),
          ),
          items,
        ] as const,
    )
    .filter(([, visible]) => visible.length > 0);
  const visibleCount = visibleGroups.reduce((count, [, visible]) => count + visible.length, 0);

  if (permissions.length === 0) {
    return <p className="text-sm text-ink-500">No permissions apply to this role.</p>;
  }
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">Search permissions</span>
          <Search
            size={15}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-500"
          />
          <input
            className="w-full rounded-sm border border-surface-border bg-surface-card py-2 pl-8 pr-3 text-sm text-ink-900 outline-none transition-colors focus:border-brand-green"
            placeholder="Search permissions"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <button
          type="button"
          aria-pressed={showDetails}
          onClick={() => setShowDetails((current) => !current)}
          className="self-start rounded-md border border-surface-border px-3 py-2 text-sm font-medium text-ink-700 hover:bg-surface-bg sm:self-auto"
        >
          {showDetails ? "Hide details" : "Show details"}
        </button>
      </div>
      <p className="text-xs text-ink-500" aria-live="polite">
        {normalizedQuery
          ? `${visibleCount} of ${permissions.length} permissions match`
          : `${permissions.length} permissions across ${groups.length} categories`}
      </p>
      {visibleGroups.length === 0 ? (
        <p className="rounded-md bg-surface-bg px-4 py-3 text-sm text-ink-500">
          No permissions match this search.
        </p>
      ) : (
        visibleGroups.map(([module, items, allItems]) => (
          <fieldset key={module} className="rounded-md border border-surface-border">
            <legend className="ml-3 px-1 text-xs font-bold uppercase tracking-wide text-ink-500">
              {module} · {allItems.filter((permission) => selected.has(permission.id)).length} of{" "}
              {allItems.length} selected
            </legend>
            <ul className="divide-y divide-surface-border">
              {items.map((p) => (
                <li key={p.id}>
                  <label
                    className={`flex items-start gap-3 px-4 py-2.5 ${disabled ? "" : "cursor-pointer hover:bg-surface-bg"}`}
                  >
                    <input
                      type="checkbox"
                      className="mt-0.5 h-4 w-4 accent-brand-green"
                      checked={selected.has(p.id)}
                      disabled={disabled}
                      onChange={() => onToggle(p.id)}
                    />
                    <span className="min-w-0">
                      <span className="block text-sm font-medium text-ink-900">
                        {p.label || p.codename}
                      </span>
                      {showDetails && (
                        <>
                          {p.description && (
                            <span className="block text-[13px] text-ink-700">{p.description}</span>
                          )}
                          <span className="mt-0.5 block font-mono text-[11px] text-ink-500">
                            {p.codename}
                          </span>
                        </>
                      )}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
        ))
      )}
    </div>
  );
}

/** "Are you sure?" before a role's permissions change: lists exactly what is
 * given and taken away. */
export function PermissionChangeDialog({
  open,
  roleName,
  userCount,
  permissions,
  before,
  after,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  roleName: string;
  userCount: number | null;
  permissions: Permission[];
  before: Set<number>;
  after: Set<number>;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const name = (id: number) => {
    const p = permissions.find((x) => x.id === id);
    return p ? p.label || p.codename : `Permission ${id}`;
  };
  const added = [...after].filter((id) => !before.has(id)).map(name);
  const removed = [...before].filter((id) => !after.has(id)).map(name);
  return (
    <ConfirmDialog
      open={open}
      title={`Save changes to ${roleName}?`}
      confirmLabel="Yes, save changes"
      busyLabel="Saving…"
      tone={removed.length ? "danger" : "primary"}
      busy={busy}
      error={error}
      onConfirm={onConfirm}
      onCancel={onCancel}
    >
      <div className="flex flex-col gap-3 text-sm text-ink-700">
        <p>
          This changes what{" "}
          {userCount === null
            ? "everyone with this role"
            : `the ${userCount} ${userCount === 1 ? "person" : "people"} with this role`}{" "}
          can do, from their next action.
        </p>
        {added.length > 0 && (
          <div>
            <div className="font-semibold text-ink-900">Will be given</div>
            <ul className="ml-5 list-disc">
              {added.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
          </div>
        )}
        {removed.length > 0 && (
          <div>
            <div className="font-semibold text-status-red">Will be taken away</div>
            <ul className="ml-5 list-disc">
              {removed.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </ConfirmDialog>
  );
}
