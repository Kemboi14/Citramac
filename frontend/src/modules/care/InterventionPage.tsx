import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import {
  completePlanAction,
  getInterventionView,
  recordGoalProgress,
  type InterventionView,
} from "../../lib/carePlanDeliveryApi";
import { formatDate, formatDateTime } from "./shared/format";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "./shared/styles";
import { Card, ErrorNote, PageHeader } from "./shared/ui";
import { useValueSets } from "./shared/useValueSets";
import { errorText } from "./triage/helpers";

const PROGRESS = "care-plan-goal-progress";
const FREQUENCY = "care-plan-frequency";
const DL = "grid gap-x-6 gap-y-1.5 text-[13px] sm:grid-cols-[150px_minmax(0,1fr)]";

/** One intervention, everything about it on one page (design §5): the client,
 * the approved plan, the goals it serves with their progress, what is expected,
 * previous deliveries and sessions, recent signed notes — then where to document
 * the session and record progress against the goal. */
export function InterventionPage() {
  const { patientId = "", actionKey = "" } = useParams();
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [data, setData] = useState<InterventionView | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    if (!accessToken) return;
    getInterventionView(accessToken, patientId, actionKey)
      .then(setData)
      .catch((e) => setError(errorText(e, "Couldn't load the intervention.")));
  }, [accessToken, patientId, actionKey]);
  useEffect(load, [load]);

  if (!data) {
    return (
      <div>
        <PageHeader title="Intervention" />
        {error ? (
          <ErrorNote>{error}</ErrorNote>
        ) : (
          <p className="text-[13px] text-ink-500">Loading…</p>
        )}
      </div>
    );
  }

  const a = data.action;
  const interventions = `/clinical/clients/${patientId}/interventions`;
  const expected: [string, string][] = [
    ["Responsible", a.responsible?.name ?? "No one named"],
    ["Also taking part", a.participants.map((p) => p.name).join(", ")],
    ["Frequency", vs.label(FREQUENCY, a.frequency)],
    [
      "Sessions",
      a.planned_sessions ? `${data.deliveries.length} of ${a.planned_sessions} delivered` : "",
    ],
    ["Instructions", a.instructions],
    ["Due", a.due_at ? formatDate(a.due_at) : ""],
  ];

  return (
    <div className="flex max-w-[960px] flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[12.5px] text-ink-500">
            {data.client.name}
            {data.client.citramac_number ? ` · ${data.client.citramac_number}` : ""}
          </p>
          <h2 className="font-display text-[22px] font-semibold text-ink-900">{a.title}</h2>
          <p className="mt-1 flex flex-wrap gap-2 text-[12.5px] text-ink-500">
            <span className="rounded-full bg-surface-bg px-2 py-0.5 font-semibold text-ink-700">
              {a.status_display}
            </span>
            {a.you_are_responsible && (
              <span className="rounded-full bg-brand-green-tint px-2 py-0.5 font-semibold text-brand-green">
                You are responsible
              </span>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {data.modules.map((m, i) => (
            <Link
              key={m.code}
              to={`${interventions}?module=${m.code}`}
              className={`${i === 0 ? BTN : BTN_GHOST} ${BTN_SM}`}
            >
              Document in {m.name}
            </Link>
          ))}
          <Link to={interventions} className={`${BTN_GHOST} ${BTN_SM}`}>
            Close
          </Link>
        </div>
      </header>

      {a.can_complete && (
        <CompleteAction
          patientId={patientId}
          actionKey={actionKey}
          goals={a.closing_goals}
          onDone={load}
        />
      )}

      <Card title="What is expected">
        <dl className={DL}>
          {expected
            .filter(([, v]) => v)
            .map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-ink-500">{k}</dt>
                <dd className="whitespace-pre-wrap text-ink-900">{v}</dd>
              </div>
            ))}
        </dl>
        {a.tasks.length > 0 && (
          <ul className="mt-3 flex flex-col gap-1 border-t border-surface-border pt-3 text-[13px]">
            {a.tasks.map((t) => (
              <li
                key={t.label}
                className={t.done_at ? "text-ink-500 line-through" : "text-ink-900"}
              >
                {t.label}
                {t.assignee && <span className="text-ink-500"> · {t.assignee}</span>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title={`Goals this works towards · ${data.goals.length}`}>
        {data.goals.length === 0 ? (
          <p className="text-[13px] text-priority-orange">Not linked to a goal yet.</p>
        ) : (
          <ul className="flex flex-col divide-y divide-surface-border">
            {data.goals.map((g) => (
              <GoalProgress
                key={g.id}
                patientId={patientId}
                goal={g}
                notes={data.recent_notes}
                canRecord={g.signed}
                onRecorded={load}
              />
            ))}
          </ul>
        )}
      </Card>

      <Card title="Approved care plan">
        <dl className={DL}>
          <dt className="text-ink-500">Version</dt>
          <dd className="text-ink-900">
            {data.plan.version
              ? `v${data.plan.version} · signed by ${data.plan.signed_by}${data.plan.signed_at ? `, ${formatDate(data.plan.signed_at)}` : ""}`
              : "Not signed yet"}
          </dd>
          <dt className="text-ink-500">Primary clinician</dt>
          <dd className="text-ink-900">{data.plan.primary_clinician || "—"}</dd>
          <dt className="text-ink-500">Care coordinator</dt>
          <dd className="text-ink-900">{data.plan.coordinator || "—"}</dd>
          <dt className="text-ink-500">Next review</dt>
          <dd className="text-ink-900">
            {data.plan.review_date ? formatDate(data.plan.review_date) : "—"}
          </dd>
          <dt className="text-ink-500">Formulation</dt>
          <dd className="whitespace-pre-wrap text-ink-900">{data.plan.formulation.text || "—"}</dd>
        </dl>
        <Link
          to={`/clinical/clients/${patientId}/care-plan`}
          className="mt-3 inline-block text-[12.5px] font-semibold text-brand-green hover:underline"
        >
          Open the care plan →
        </Link>
      </Card>

      <Card title={`Previous deliveries · ${data.deliveries.length}`}>
        {data.deliveries.length === 0 ? (
          <p className="text-[13px] text-ink-500">Nothing delivered yet.</p>
        ) : (
          <ul className="flex flex-col divide-y divide-surface-border">
            {data.deliveries.map((d) => (
              <li key={d.id} className="py-2 text-[13px]">
                <p className="font-semibold text-ink-900">
                  {formatDateTime(d.at)} · {d.what}
                  <span className="font-normal text-ink-500"> · {d.by}</span>
                  {d.completes && (
                    <span className="ml-2 text-[11.5px] text-brand-green">
                      completed the action
                    </span>
                  )}
                </p>
                {[d.note, d.response, d.outcome, d.next_action].filter(Boolean).map((t) => (
                  <p key={t} className="whitespace-pre-wrap text-ink-700">
                    {t}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        )}
      </Card>

      {data.sessions.length > 0 && (
        <Card title="Sessions">
          <ul className="flex flex-col gap-1 text-[13px]">
            {data.sessions.map((s) => (
              <li key={s.id} className={s.upcoming ? "text-ink-900" : "text-ink-500"}>
                {formatDateTime(s.at)} · {s.with} · {s.status.toLowerCase()}
              </li>
            ))}
          </ul>
        </Card>
      )}

      {data.recent_notes.length > 0 && (
        <Card title="Recent signed notes">
          <ul className="flex flex-col gap-1 text-[13px] text-ink-700">
            {data.recent_notes.map((n) => (
              <li key={n.id}>
                {formatDateTime(n.at)} · {n.type.replaceAll("_", " ").toLowerCase()} · {n.author}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[12px] text-ink-500">
            Open a note in the client record; each note keeps its own access rules.
          </p>
        </Card>
      )}
    </div>
  );
}

function GoalProgress({
  patientId,
  goal,
  notes,
  canRecord,
  onRecorded,
}: {
  patientId: string;
  goal: InterventionView["goals"][number];
  notes: InterventionView["recent_notes"];
  canRecord: boolean;
  onRecorded: () => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState("");
  const [note, setNote] = useState("");
  const mine = notes.filter((n) => n.you_wrote);
  const [source, setSource] = useState(mine[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const latest = goal.progress[0];
  const ready = status && (status === "NOT_ASSESSED" || note.trim().length >= 5);

  async function save() {
    if (!accessToken || !ready) return;
    setBusy(true);
    setError(null);
    try {
      await recordGoalProgress(accessToken, patientId, goal.id, {
        status,
        note,
        source_note: source || undefined,
      });
      setOpen(false);
      setStatus("");
      setNote("");
      onRecorded();
    } catch (e) {
      setError(errorText(e, "Couldn't record the progress."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-[13.5px] font-semibold text-ink-900">{goal.description}</p>
          {goal.expected_outcome && (
            <p className="text-[12.5px] text-ink-700">Expected: {goal.expected_outcome}</p>
          )}
          <p className="text-[12.5px] text-ink-500">
            {latest
              ? `${vs.label(PROGRESS, latest.status)} · ${latest.recorded_by}, ${formatDate(latest.recorded_at)}`
              : "No progress recorded yet"}
          </p>
        </div>
        {canRecord && !open && (
          <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(true)}>
            Record progress
          </button>
        )}
      </div>
      {open && (
        <div className="mt-3 grid grid-cols-1 gap-3 border-t border-surface-border pt-3 sm:grid-cols-3">
          <ErrorNote>{error}</ErrorNote>
          <label className="flex flex-col gap-1.5">
            <span className={FIELD_LABEL}>Progress</span>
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
            <span className={FIELD_LABEL}>From session note</span>
            <select className={INPUT} value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">— not from a note —</option>
              {mine.map((n) => (
                <option key={n.id} value={n.id}>
                  {formatDateTime(n.at)} · {n.type.replaceAll("_", " ").toLowerCase()}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5 sm:col-span-3">
            <span className={FIELD_LABEL}>Based on</span>
            <input className={INPUT} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <div className="flex gap-2 sm:col-span-3">
            <button
              type="button"
              className={`${BTN} ${BTN_SM}`}
              disabled={busy || !ready}
              onClick={() => void save()}
            >
              Record progress
            </button>
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={() => setOpen(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </li>
  );
}

/** Close the action once its work is done, with a short summary (a signed
 * care-plan note on the action). Needed for therapy modules, whose signed
 * session notes never close an action themselves. */
function CompleteAction({
  patientId,
  actionKey,
  goals,
  onDone,
}: {
  patientId: string;
  actionKey: string;
  goals: { id: string; description: string }[];
  onDone: () => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [outcomes, setOutcomes] = useState<Record<string, string>>({});
  const [open, setOpen] = useState(false);
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function complete() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await completePlanAction(accessToken, patientId, actionKey, summary, outcomes);
      setOpen(false);
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't complete the action."));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="flex items-center justify-between gap-3 rounded-xl border border-surface-border bg-surface-card px-4 py-3">
        <p className="text-[13px] text-ink-700">Is the work for this action done?</p>
        <button type="button" className={`${BTN} ${BTN_SM}`} onClick={() => setOpen(true)}>
          Complete this action
        </button>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-surface-border bg-surface-card px-4 py-3">
      <ErrorNote>{error}</ErrorNote>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>What was achieved</span>
        <textarea
          spellCheck
          autoCorrect="on"
          className={INPUT}
          rows={3}
          placeholder="e.g. Four family sessions held; family agreed a support plan"
          value={summary}
          onChange={(e) => setSummary(e.target.value)}
        />
      </label>
      {goals.map((g) => (
        <label key={g.id} className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            This is the last open action for “{g.description}”. Goal outcome
          </span>
          <select
            className={INPUT}
            value={outcomes[g.id] ?? ""}
            onChange={(e) => setOutcomes((v) => ({ ...v, [g.id]: e.target.value }))}
          >
            <option value="">— choose —</option>
            {vs.options("care-plan-goal-outcome").map((c) => (
              <option key={c.code} value={c.code}>
                {c.display}
              </option>
            ))}
            <option value="KEEP_OPEN">Keep the goal open</option>
          </select>
        </label>
      ))}
      <div className="flex gap-2">
        <button
          type="button"
          className={`${BTN} ${BTN_SM}`}
          disabled={busy || summary.trim().length < 10 || goals.some((g) => !outcomes[g.id])}
          onClick={() => void complete()}
        >
          {busy ? "Completing…" : "Complete"}
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </div>
  );
}
