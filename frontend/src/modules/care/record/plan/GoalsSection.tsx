import { useState } from "react";
import { ChevronDown, Flag, Pencil, TrendingUp, Trash2 } from "lucide-react";
import { RowActionsMenu, type RowAction } from "../../../../components/RowActionsMenu";
import { useAuth } from "../../../../auth/useAuth";
import type { CarePlanGoalRow, PlanWorkspace } from "../../../../lib/carePathwayApi";
import {
  addPlanGoal,
  editPlanGoal,
  endPlanGoal,
  recordGoalProgress,
  removePlanGoal,
  type GoalInput,
} from "../../../../lib/carePlanDeliveryApi";
import { formatDate } from "../../shared/format";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";

const CATEGORY = "care-plan-goal-category";
const OUTCOME = "care-plan-goal-outcome";
const LIST =
  "max-w-[880px] divide-y divide-surface-border overflow-hidden rounded-xl border border-surface-border bg-surface-card";
const SECTION_TITLE = "text-[11px] font-bold uppercase tracking-[.5px] text-ink-500";

type Mode =
  | { kind: "add" }
  | { kind: "edit"; id: string }
  | { kind: "end"; id: string }
  | { kind: "progress"; id: string }
  | null;
const PROGRESS = "care-plan-goal-progress";
const PROGRESS_TONE: Record<string, string> = {
  IMPROVING: "text-priority-green",
  ACHIEVED: "text-priority-green",
  WORSENING: "text-priority-red",
};

/** Treatment goals: what the client should achieve. Every action in the plan
 * is linked to at least one goal. A signed goal is never edited — it is ended
 * with its outcome, and a new goal is added. */
export function GoalsSection({
  patientId,
  ws,
  onChange,
  disabled,
}: {
  patientId: string;
  ws: PlanWorkspace;
  onChange: (next: PlanWorkspace) => void;
  disabled: boolean;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [mode, setMode] = useState<Mode>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showEnded, setShowEnded] = useState(false);
  const [openGoals, setOpenGoals] = useState<Set<string>>(new Set());
  const toggleGoal = (id: string) =>
    setOpenGoals((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const live = ws.goals.filter((g) => !g.ended_at);
  const ended = ws.goals.filter((g) => g.ended_at);
  const actionName = (key: string) => ws.actions.find((a) => a.key === key)?.name ?? key;

  async function run(work: (token: string) => Promise<PlanWorkspace>, failure: string) {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      onChange(await work(accessToken));
      setMode(null);
    } catch (e) {
      setError(errorText(e, failure));
    } finally {
      setBusy(false);
    }
  }

  function actions(goal: CarePlanGoalRow): RowAction[] {
    if (goal.signed) {
      return [
        {
          label: "Record progress",
          icon: <TrendingUp aria-hidden className="h-4 w-4 text-ink-500" />,
          onSelect: () => setMode({ kind: "progress", id: goal.id }),
        },
        {
          label: "End goal",
          icon: <Flag aria-hidden className="h-4 w-4 text-ink-500" />,
          onSelect: () => setMode({ kind: "end", id: goal.id }),
        },
      ];
    }
    return [
      {
        label: "Edit",
        icon: <Pencil aria-hidden className="h-4 w-4 text-ink-500" />,
        onSelect: () => setMode({ kind: "edit", id: goal.id }),
      },
      {
        label: "Remove",
        icon: <Trash2 aria-hidden className="h-4 w-4" />,
        tone: "danger",
        onSelect: () =>
          void run((t) => removePlanGoal(t, patientId, goal.id), "Couldn't remove the goal."),
      },
    ];
  }

  return (
    <section aria-labelledby="plan-goals">
      <div className="mb-2 flex max-w-[880px] items-baseline justify-between gap-3">
        <h3 id="plan-goals" className={SECTION_TITLE}>
          Treatment goals · {live.length}
        </h3>
        {!disabled && mode?.kind !== "add" && (
          <button
            type="button"
            className="text-[12.5px] font-semibold text-ink-500 hover:text-ink-900"
            onClick={() => {
              setError(null);
              setMode({ kind: "add" });
            }}
          >
            + Add a goal
          </button>
        )}
      </div>
      <ErrorNote>{error}</ErrorNote>

      {live.length === 0 && mode?.kind !== "add" ? (
        <p className="max-w-[880px] rounded-xl border border-dashed border-surface-border px-4 py-5 text-center text-[13px] text-ink-500">
          No goals yet. Add what the client should achieve; each action in the plan is then linked
          to the goal it works towards.
        </p>
      ) : (
        <ol className={LIST}>
          {live.map((g, i) => (
            <li key={g.id}>
              {mode?.kind === "edit" && mode.id === g.id ? (
                <div className="px-4 py-3">
                  <GoalForm
                    initial={g}
                    busy={busy}
                    submitLabel="Save"
                    onCancel={() => setMode(null)}
                    onSubmit={(body) =>
                      run((t) => editPlanGoal(t, patientId, g.id, body), "Couldn't save the goal.")
                    }
                  />
                </div>
              ) : (
                <>
                  <div className="flex items-center gap-3 px-4 py-2.5">
                    <span className="w-5 flex-none text-[12.5px] font-semibold text-ink-500">
                      {i + 1}.
                    </span>
                    <button
                      type="button"
                      aria-expanded={openGoals.has(g.id)}
                      onClick={() => toggleGoal(g.id)}
                      className="min-w-0 flex-1 truncate text-left text-[13.5px] font-semibold text-ink-900 hover:underline"
                    >
                      {g.description}
                    </button>
                    {g.action_keys.length === 0 ? (
                      <span className="hidden text-[12px] font-semibold text-priority-orange sm:inline">
                        No action yet
                      </span>
                    ) : g.progress[0] ? (
                      <span
                        className={`hidden text-[12px] font-semibold sm:inline ${PROGRESS_TONE[g.progress[0].status] ?? "text-ink-500"}`}
                      >
                        {vs.label(PROGRESS, g.progress[0].status)}
                      </span>
                    ) : (
                      <span className="hidden w-40 truncate text-[12px] text-ink-500 md:inline">
                        {vs.label(CATEGORY, g.category)}
                      </span>
                    )}
                    {!disabled && !mode ? (
                      <RowActionsMenu label={`Actions for goal ${i + 1}`} actions={actions(g)} />
                    ) : (
                      <span className="w-8" />
                    )}
                    <button
                      type="button"
                      aria-label={openGoals.has(g.id) ? "Hide details" : "Show details"}
                      aria-expanded={openGoals.has(g.id)}
                      onClick={() => toggleGoal(g.id)}
                      className="grid h-8 w-8 flex-none place-items-center rounded-md text-ink-400 hover:bg-surface-bg hover:text-ink-900"
                    >
                      <ChevronDown
                        aria-hidden
                        className={`h-4 w-4 transition-transform ${openGoals.has(g.id) ? "rotate-180" : ""}`}
                      />
                    </button>
                  </div>
                  {openGoals.has(g.id) && (
                    <dl className="grid gap-x-6 gap-y-1 bg-surface-bg px-4 pb-3 pl-12 pt-2 text-[12.5px] sm:grid-cols-[130px_minmax(0,1fr)]">
                      <dt className="text-ink-500">Area</dt>
                      <dd className="text-ink-900">{vs.label(CATEGORY, g.category)}</dd>
                      {g.expected_outcome && (
                        <>
                          <dt className="text-ink-500">Expected outcome</dt>
                          <dd className="text-ink-900">{g.expected_outcome}</dd>
                        </>
                      )}
                      {g.target_date && (
                        <>
                          <dt className="text-ink-500">Target</dt>
                          <dd className="text-ink-900">{formatDate(g.target_date)}</dd>
                        </>
                      )}
                      <dt className="text-ink-500">Actions</dt>
                      <dd className="text-ink-900">
                        {g.action_keys.map(actionName).join(", ") || "None linked yet"}
                      </dd>
                      {g.progress.length > 0 && (
                        <>
                          <dt className="text-ink-500">Progress</dt>
                          <dd className="flex flex-col gap-1 text-ink-900">
                            {g.progress.map((p) => (
                              <span key={p.id}>
                                <span className="font-semibold">
                                  {vs.label(PROGRESS, p.status)}
                                </span>
                                <span className="text-ink-500">
                                  {" "}
                                  · {p.recorded_by}, {formatDate(p.recorded_at)}
                                </span>
                                {p.note && <span className="block text-ink-700">{p.note}</span>}
                              </span>
                            ))}
                          </dd>
                        </>
                      )}
                    </dl>
                  )}
                  {mode?.kind === "progress" && mode.id === g.id && (
                    <div className="px-4 pb-3">
                      <ProgressForm
                        busy={busy}
                        onCancel={() => setMode(null)}
                        onSubmit={(body) =>
                          run(
                            (t) => recordGoalProgress(t, patientId, g.id, body),
                            "Couldn't record the progress.",
                          )
                        }
                      />
                    </div>
                  )}
                  {mode?.kind === "end" && mode.id === g.id && (
                    <div className="px-4 pb-3">
                      <EndGoalForm
                        busy={busy}
                        onCancel={() => setMode(null)}
                        onSubmit={(body) =>
                          run(
                            (t) => endPlanGoal(t, patientId, g.id, body),
                            "Couldn't end the goal.",
                          )
                        }
                      />
                    </div>
                  )}
                </>
              )}
            </li>
          ))}
          {mode?.kind === "add" && (
            <li className="px-4 py-3">
              <GoalForm
                busy={busy}
                submitLabel="Add goal"
                onCancel={() => setMode(null)}
                onSubmit={(body) =>
                  run((t) => addPlanGoal(t, patientId, body), "Couldn't add the goal.")
                }
              />
            </li>
          )}
        </ol>
      )}

      {ended.length > 0 && (
        <div className="mt-2 max-w-[880px]">
          <button
            type="button"
            aria-expanded={showEnded}
            className="text-[12.5px] font-semibold text-ink-500 hover:text-ink-900"
            onClick={() => setShowEnded((v) => !v)}
          >
            {showEnded ? "Hide" : "Show"} ended goals ({ended.length})
          </button>
          {showEnded && (
            <ul className="mt-2 flex flex-col gap-1.5">
              {ended.map((g) => (
                <li key={g.id} className="text-[12.5px] text-ink-700">
                  <span className="font-semibold">{g.description}</span>
                  <span className="text-ink-500">
                    {" "}
                    · {vs.label(OUTCOME, g.outcome)} · {g.ended_by},{" "}
                    {g.ended_at ? formatDate(g.ended_at) : ""} · “{g.end_reason}”
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function GoalForm({
  initial,
  busy,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  initial?: CarePlanGoalRow;
  busy: boolean;
  submitLabel: string;
  onSubmit: (body: GoalInput) => void;
  onCancel: () => void;
}) {
  const vs = useValueSets();
  const [category, setCategory] = useState(initial?.category ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [outcome, setOutcome] = useState(initial?.expected_outcome ?? "");
  const [target, setTarget] = useState(initial?.target_date ?? "");
  const ready = category && description.trim().length >= 5;
  return (
    <form
      className="grid grid-cols-1 gap-3 sm:grid-cols-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready)
          onSubmit({
            category,
            description,
            expected_outcome: outcome,
            target_date: target || null,
          });
      }}
    >
      <label className="flex flex-col gap-1.5 sm:col-span-2">
        <span className={FIELD_LABEL}>
          Goal <span className="text-priority-red">*</span>
        </span>
        <input
          className={INPUT}
          autoFocus
          maxLength={500}
          placeholder="e.g. Improve anxiety management"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>
          Area <span className="text-priority-red">*</span>
        </span>
        <select className={INPUT} value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">— choose —</option>
          {vs.options(CATEGORY).map((c) => (
            <option key={c.code} value={c.code}>
              {c.display}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5 sm:col-span-2">
        <span className={FIELD_LABEL}>Expected outcome</span>
        <input
          className={INPUT}
          maxLength={500}
          placeholder="e.g. Uses coping strategies; functioning improves at work"
          value={outcome}
          onChange={(e) => setOutcome(e.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>Target date</span>
        <input
          type="date"
          className={INPUT}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
        />
      </label>
      <div className="flex gap-2 sm:col-span-3">
        <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={busy || !ready}>
          {busy ? "Saving…" : submitLabel}
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function EndGoalForm({
  busy,
  onSubmit,
  onCancel,
}: {
  busy: boolean;
  onSubmit: (body: { outcome: string; reason: string }) => void;
  onCancel: () => void;
}) {
  const vs = useValueSets();
  const [outcome, setOutcome] = useState("");
  const [reason, setReason] = useState("");
  const ready = outcome && reason.trim().length >= 5;
  return (
    <form
      className="mt-3 grid grid-cols-1 gap-3 border-t border-surface-border pt-3 sm:grid-cols-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) onSubmit({ outcome, reason });
      }}
    >
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>
          Outcome <span className="text-priority-red">*</span>
        </span>
        <select className={INPUT} value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">— choose —</option>
          {vs.options(OUTCOME).map((c) => (
            <option key={c.code} value={c.code}>
              {c.display}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5 sm:col-span-2">
        <span className={FIELD_LABEL}>
          Why <span className="text-priority-red">*</span>
        </span>
        <input className={INPUT} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="flex gap-2 sm:col-span-3">
        <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={busy || !ready}>
          End goal
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function ProgressForm({
  busy,
  onSubmit,
  onCancel,
}: {
  busy: boolean;
  onSubmit: (body: { status: string; note: string }) => void;
  onCancel: () => void;
}) {
  const vs = useValueSets();
  const [status, setStatus] = useState("");
  const [note, setNote] = useState("");
  const ready = status && (status === "NOT_ASSESSED" || note.trim().length >= 5);
  return (
    <form
      className="mt-3 grid grid-cols-1 gap-3 border-t border-surface-border pt-3 sm:grid-cols-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) onSubmit({ status, note });
      }}
    >
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>
          Progress <span className="text-priority-red">*</span>
        </span>
        <select className={INPUT} value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">— choose —</option>
          {vs.options(PROGRESS).map((c) => (
            <option key={c.code} value={c.code}>
              {c.display}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5 sm:col-span-2">
        <span className={FIELD_LABEL}>
          Based on {status !== "NOT_ASSESSED" && <span className="text-priority-red">*</span>}
        </span>
        <input
          className={INPUT}
          placeholder="e.g. Reports sleeping 6 hours; GAD-7 down from 15 to 10"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      <div className="flex gap-2 sm:col-span-3">
        <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={busy || !ready}>
          Record progress
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
