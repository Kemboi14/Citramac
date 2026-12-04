import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { DonutChart } from "../../components/charts/DonutChart";
import { getCaseload, type CaseloadRow } from "../../lib/caseloadApi";
import type { MyTask } from "../../lib/carePathwayApi";
import { Card } from "./shared/ui";
import { errorText } from "./triage/helpers";

const PRIORITIES = [
  { key: "RED", label: "Red", bar: "bg-priority-red" },
  { key: "ORANGE", label: "Orange", bar: "bg-priority-orange" },
  { key: "YELLOW", label: "Yellow", bar: "bg-priority-yellow" },
  { key: "GREEN", label: "Green", bar: "bg-priority-green" },
  { key: "", label: "Not triaged", bar: "bg-ink-300" },
] as const;

/** One labelled horizontal bar; `part` (optional) is drawn darker inside it. */
function BarRow({
  label,
  value,
  max,
  barClass,
  part,
  partLabel,
  to,
}: {
  /** The list behind this bar; the whole row opens it. */
  to: string;
  label: string;
  value: number;
  max: number;
  barClass: string;
  part?: number;
  partLabel?: string;
}) {
  const width = max > 0 ? Math.max(value > 0 ? 3 : 0, (value / max) * 100) : 0;
  const partWidth = value > 0 && part ? (part / value) * 100 : 0;
  return (
    <Link
      to={to}
      aria-label={`${label}: ${value}, open the list`}
      className="-mx-2 grid grid-cols-[minmax(0,120px)_1fr_auto] items-center gap-3 rounded-md px-2 py-1 text-[12.5px] transition-colors hover:bg-surface-bg focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand-green"
    >
      <span className="truncate text-ink-700" title={label}>
        {label}
      </span>
      <div className="h-2.5 overflow-hidden rounded-full bg-surface-bg">
        <div className={`flex h-full rounded-full ${barClass}`} style={{ width: `${width}%` }}>
          {partWidth > 0 && (
            <div
              className="h-full rounded-full bg-priority-red-solid"
              style={{ width: `${partWidth}%` }}
            />
          )}
        </div>
      </div>
      <span className="whitespace-nowrap font-semibold text-ink-900">
        {value}
        {part ? (
          <span className="ml-1 font-normal text-priority-red">
            ({part} {partLabel})
          </span>
        ) : null}
      </span>
    </Link>
  );
}

/**
 * The signed-in clinician's own work as charts and a table: tasks by type,
 * clients by triage priority, and care-plan actions they are responsible for. Read-only, from the same endpoints as My tasks and My Caseload
 * (no new data, nothing stored).
 */
export function MyWorkCharts({
  interventions,
  tasks,
  tasksError,
}: {
  interventions?: { assigned: number; in_progress: number; completed: number };
  /** Loaded by the dashboard (one request for its figures and these charts). */
  tasks: MyTask[] | null;
  tasksError?: string | null;
}) {
  const { accessToken } = useAuth();
  const [clients, setClients] = useState<CaseloadRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getCaseload(accessToken)
      .then((c) => {
        if (cancelled) return;
        // A client can be on the caseload by more than one route; count them once.
        setClients([...new Map(c.results.map((row) => [row.id, row])).values()]);
      })
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load your work.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken]);

  if (error || tasksError)
    return <p className="mb-4 text-[13px] text-status-red">{error ?? tasksError}</p>;

  const byCategory = new Map<string, { total: number; overdue: number }>();
  for (const t of tasks ?? []) {
    const row = byCategory.get(t.category) ?? { total: 0, overdue: 0 };
    row.total += 1;
    if (t.overdue) row.overdue += 1;
    byCategory.set(t.category, row);
  }
  const categories = [...byCategory.entries()].sort((a, b) => b[1].total - a[1].total);
  const maxTasks = Math.max(0, ...categories.map(([, v]) => v.total));

  const priorityCounts = PRIORITIES.map((p) => ({
    ...p,
    value: (clients ?? []).filter((c) => (c.priority || "") === p.key).length,
  }));
  const maxClients = Math.max(0, ...priorityCounts.map((p) => p.value));

  return (
    <>
      <div className="mb-4 grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card
          title="My tasks by type"
          aside={
            <Link
              to="/clinical/tasks"
              className="text-[12.5px] font-semibold text-brand-green hover:underline"
            >
              Open →
            </Link>
          }
        >
          {!tasks ? (
            <p className="text-[13px] text-ink-500">Loading…</p>
          ) : categories.length === 0 ? (
            <p className="text-[13px] text-ink-500">Nothing outstanding.</p>
          ) : (
            <div className="flex flex-col gap-2.5" aria-label="My tasks by type">
              {categories.map(([category, v]) => (
                <BarRow
                  key={category}
                  label={category}
                  value={v.total}
                  max={maxTasks}
                  barClass="bg-brand-green"
                  part={v.overdue}
                  partLabel="overdue"
                  to="/clinical/tasks"
                />
              ))}
            </div>
          )}
        </Card>

        <Card
          title="My clients by priority"
          aside={
            <Link
              to="/clinical/caseload"
              className="text-[12.5px] font-semibold text-brand-green hover:underline"
            >
              Caseload →
            </Link>
          }
        >
          {!clients ? (
            <p className="text-[13px] text-ink-500">Loading…</p>
          ) : clients.length === 0 ? (
            <p className="text-[13px] text-ink-500">No clients on your caseload.</p>
          ) : (
            <div
              className="flex flex-col gap-2.5"
              aria-label="My clients by latest triage priority"
            >
              {priorityCounts.map((p) => (
                <BarRow
                  key={p.key || "none"}
                  label={p.label}
                  value={p.value}
                  max={maxClients}
                  barClass={p.bar}
                  to="/clinical/caseload"
                />
              ))}
            </div>
          )}
        </Card>

        <Card title="Interventions I'm responsible for">
          {interventions ? (
            <DonutChart
              centerLabel="Actions"
              data={[
                { label: "To start", value: interventions.assigned },
                { label: "In progress", value: interventions.in_progress },
                { label: "Completed", value: interventions.completed },
              ]}
            />
          ) : (
            <p className="text-[13px] text-ink-500">Loading…</p>
          )}
        </Card>
      </div>
    </>
  );
}
