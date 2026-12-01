import { useEffect, useState } from "react";
import { Pager, usePaged } from "../../components/Pager";
import { Link } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { getMyTasks, type MyTask } from "../../lib/carePathwayApi";
import { formatDateTime } from "./shared/format";
import { clientRecordPath } from "./shared/recordRoutes";
import { ArrowRight } from "lucide-react";
import { EmptyState } from "../../components/EmptyState";
import { Card, ErrorNote, StatusPill, Tag } from "./shared/ui";
import { TabBar } from "./shared/TabBar";
import { BTN, BTN_SM, TABLE, TD, TH } from "./shared/styles";
import { errorText } from "./triage/helpers";

const PAGE_SIZE = 10;

type TaskTab = "all" | "overdue" | "decisions" | "interventions";
const TABS: { key: TaskTab; label: string; match: (t: MyTask) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "overdue", label: "Overdue", match: (t) => t.overdue },
  { key: "decisions", label: "Decisions", match: (t) => t.category === "Decisions" },
  { key: "interventions", label: "Interventions", match: (t) => t.category === "Intervention" },
];

/** The screen the task is done on (the server sends it); an admission decision
 * opens Inpatient Admissions, anything else the client's record. */
function taskLink(t: MyTask) {
  if (t.link) return t.link;
  if (t.kind === "admission_decision")
    return `/clinical/inpatient?patient=${encodeURIComponent(t.patient_id)}`;
  return clientRecordPath(t.patient_id, "snapshot");
}

/** The signed-in clinician's own work, overdue first — items for their clients,
 * tasks given to them or their team, and decisions waiting on them, each saying
 * why it is theirs. Shown a page at a time on its own page (/clinical/tasks). */
export function MyTasks() {
  const { accessToken } = useAuth();
  const [tasks, setTasks] = useState<MyTask[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getMyTasks(accessToken)
      .then((r) => {
        if (cancelled) return;
        setTasks(r.results);
        setError(null);
      })
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load tasks.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken]);

  const [tab, setTab] = useState<TaskTab>("all");
  const all = tasks ?? [];
  const counts = Object.fromEntries(TABS.map((t) => [t.key, all.filter(t.match).length])) as Record<
    TaskTab,
    number
  >;
  const current = TABS.find((t) => t.key === tab) ?? TABS[0];
  const filtered = all.filter(current.match);
  const { rows: shown, pager } = usePaged(filtered, PAGE_SIZE);

  return (
    <Card
      title={
        <span className="inline-flex flex-wrap items-center gap-2">
          My tasks {tasks && <Tag>{all.length}</Tag>}
          {counts.overdue > 0 && <StatusPill tone="danger">{counts.overdue} overdue</StatusPill>}
        </span>
      }
      aside={filtered.length > 0 ? <Pager {...pager} /> : undefined}
      bodyClassName="p-0"
    >
      <ErrorNote>{error}</ErrorNote>
      {!tasks ? (
        !error && <p className="px-5 py-4 text-[13px] text-ink-500">Loading…</p>
      ) : (
        <>
          <div className="px-5 pt-3">
            <TabBar
              label="Show tasks"
              tabs={TABS.map((t) => ({ key: t.key, label: t.label, badge: counts[t.key] }))}
              value={tab}
              onChange={setTab}
            />
          </div>
          {filtered.length === 0 ? (
            <EmptyState
              title={
                all.length === 0 ? "Nothing outstanding" : `No ${current.label.toLowerCase()} tasks`
              }
            />
          ) : (
            <div className="overflow-x-auto">
              <table className={`${TABLE} min-w-[720px]`} aria-label={`My tasks: ${current.label}`}>
                <thead>
                  <tr>
                    <th className={TH}>Task</th>
                    <th className={TH}>Client</th>
                    <th className={TH}>Due</th>
                    <th className={TH}>
                      <span className="sr-only">Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((t) => {
                    const to = taskLink(t);
                    return (
                      <tr key={`${t.patient_id}:${t.key}`} className="hover:bg-surface-bg">
                        <td className={TD}>
                          <div className="font-semibold text-ink-900">{t.text}</div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5">
                            <Tag tone={t.overdue ? "risk" : "neutral"}>{t.category}</Tag>
                            {t.why && <span className="text-[11.5px] text-ink-500">{t.why}</span>}
                          </div>
                        </td>
                        <td className={TD}>
                          <Link
                            to={clientRecordPath(t.patient_id, "snapshot")}
                            className="font-semibold text-ink-900 hover:text-brand-green hover:underline"
                          >
                            {t.patient}
                          </Link>
                        </td>
                        <td className={`${TD} whitespace-nowrap`}>
                          {t.due_at ? (
                            <span
                              className={
                                t.overdue ? "font-semibold text-priority-red" : "text-ink-700"
                              }
                            >
                              {t.overdue ? "Overdue · " : ""}
                              {formatDateTime(t.due_at)}
                            </span>
                          ) : (
                            <span className="text-ink-500">—</span>
                          )}
                        </td>
                        <td className={`${TD} text-right`}>
                          <Link
                            to={to}
                            className={`${BTN} ${BTN_SM} inline-flex items-center gap-1 whitespace-nowrap`}
                            aria-label={`Open: ${t.text} for ${t.patient}`}
                          >
                            Open <ArrowRight size={14} aria-hidden="true" />
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

/** My tasks as a page of its own, opened from the dashboard's task cards. */
export function MyTasksPage() {
  return (
    <div className="flex animate-fade-in flex-col gap-5">
      <div>
        <h1 className="font-display text-xl font-semibold text-ink-900">My tasks</h1>
        <p className="mt-0.5 text-[12.5px] text-ink-500">
          Your work, overdue first: items for your clients, tasks given to you or your team, and
          decisions waiting on you.
        </p>
      </div>
      <MyTasks />
    </div>
  );
}
