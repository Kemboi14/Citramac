import { useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import type { PlanAction, PlanWorkspace } from "../../../../lib/carePathwayApi";
import { setActionDelivery, type DeliveryInput } from "../../../../lib/carePlanDeliveryApi";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";

const FREQUENCY = "care-plan-frequency";

/** One line under an action in the plan: who delivers it and the goals it serves. */
export function DeliverySummary({ act, ws }: { act: PlanAction; ws: PlanWorkspace }) {
  const vs = useValueSets();
  const live = ws.goals.filter((g) => !g.ended_at);
  const numbers = act.goal_ids
    .map((id) => live.findIndex((g) => g.id === id) + 1)
    .filter((n) => n > 0)
    .sort((a, b) => a - b);
  const ended = ws.goals.filter((g) => g.ended_at && act.goal_ids.includes(g.id));
  const done = act.status === "COMPLETED";
  return (
    <p className="flex flex-wrap gap-x-3 gap-y-0.5 px-4 pb-2.5 text-[12px] text-ink-500">
      {done && <span className="font-semibold text-brand-green">Completed</span>}
      {act.responsible ? (
        <span>
          Responsible: <span className="font-semibold text-ink-900">{act.responsible.name}</span>
        </span>
      ) : (
        !done && <span className="font-semibold text-priority-orange">No one responsible yet</span>
      )}
      {numbers.length > 0 && <span>Goal {numbers.join(", ")}</span>}
      {ended.length > 0 && (
        <span>
          {ended.length === 1 ? "Goal ended" : `${ended.length} goals ended`}
          {ended.every((g) => g.outcome === "ACHIEVED") ? " · achieved" : ""}
        </span>
      )}
      {!done && numbers.length === 0 && (
        <span className="font-semibold text-priority-orange">Not linked to a goal</span>
      )}
      {act.frequency && <span>{vs.label(FREQUENCY, act.frequency)}</span>}
      {act.planned_sessions && <span>{act.planned_sessions} sessions planned</span>}
      {act.participants.length > 0 && (
        <span>With {act.participants.map((p) => p.name).join(", ")}</span>
      )}
    </p>
  );
}

/** Goals, responsible clinician, others taking part and frequency for one action.
 * Only staff whose role covers the action are offered as responsible. */
export function DeliveryEditor({
  patientId,
  act,
  ws,
  onChange,
  onClose,
}: {
  patientId: string;
  act: PlanAction;
  ws: PlanWorkspace;
  onChange: (next: PlanWorkspace) => void;
  onClose: () => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const goals = ws.goals.filter((g) => !g.ended_at);
  const [goalIds, setGoalIds] = useState<string[]>(act.goal_ids);
  const [responsible, setResponsible] = useState(act.responsible?.id ?? "");
  const [participants, setParticipants] = useState<string[]>(act.participants.map((p) => p.id));
  const [frequency, setFrequency] = useState(act.frequency);
  const [sessions, setSessions] = useState(act.planned_sessions?.toString() ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changingSigned = act.reassign_needs_reason && responsible !== (act.responsible?.id ?? "");
  const others = ws.staff.filter((s) => s.id !== responsible);

  const toggle = (list: string[], id: string) =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id];

  async function save() {
    if (!accessToken) return;
    const body: DeliveryInput = {
      goals: goalIds,
      participants: participants.filter((p) => p !== responsible),
      frequency,
      planned_sessions: sessions ? Number(sessions) : null,
    };
    if (act.can_reassign) body.responsible = responsible;
    if (changingSigned) body.reason = reason;
    setBusy(true);
    setError(null);
    try {
      onChange(await setActionDelivery(accessToken, patientId, act.key, body));
      onClose();
    } catch (e) {
      setError(errorText(e, "Couldn't save who delivers this action."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-4 border-t border-surface-border bg-surface-bg px-4 py-3">
      <ErrorNote>{error}</ErrorNote>
      <fieldset className="flex flex-col gap-1.5">
        <legend className={`${FIELD_LABEL} mb-1.5`}>
          Works towards <span className="text-priority-red">*</span>
        </legend>
        {goals.length === 0 ? (
          <p className="text-[12.5px] text-ink-500">Add a treatment goal above first.</p>
        ) : (
          goals.map((g, i) => (
            <label key={g.id} className="flex items-start gap-2 text-[13px] text-ink-900">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={goalIds.includes(g.id)}
                onChange={() => setGoalIds((v) => toggle(v, g.id))}
              />
              <span>
                <span className="font-semibold">Goal {i + 1}.</span> {g.description}
              </span>
            </label>
          ))
        )}
      </fieldset>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            Responsible <span className="text-priority-red">*</span>
          </span>
          {act.can_reassign ? (
            <select
              className={INPUT}
              value={responsible}
              onChange={(e) => setResponsible(e.target.value)}
            >
              <option value="">— choose —</option>
              {act.eligible.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          ) : (
            <span className="py-2 text-[13px] text-ink-900">
              {act.responsible?.name ?? "—"}
              <span className="block text-[11.5px] text-ink-500">
                The care coordinator reassigns signed actions.
              </span>
            </span>
          )}
          <span className="text-[11.5px] text-ink-500">Needs {act.scope}.</span>
        </label>
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>Frequency</span>
          <select
            className={INPUT}
            value={frequency}
            onChange={(e) => setFrequency(e.target.value)}
          >
            <option value="">— not set —</option>
            {vs.options(FREQUENCY).map((c) => (
              <option key={c.code} value={c.code}>
                {c.display}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>Sessions planned</span>
          <input
            type="number"
            min={1}
            max={100}
            className={INPUT}
            value={sessions}
            onChange={(e) => setSessions(e.target.value)}
          />
        </label>
      </div>

      {changingSigned && (
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            Reason for reassigning <span className="text-priority-red">*</span>
          </span>
          <input className={INPUT} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
      )}

      {others.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[12.5px] font-semibold text-ink-500 hover:text-ink-900">
            Others taking part{participants.length ? ` (${participants.length})` : ""}
          </summary>
          <div className="mt-2 grid grid-cols-1 gap-1 sm:grid-cols-2">
            {others.map((s) => (
              <label key={s.id} className="flex items-center gap-2 text-[13px] text-ink-900">
                <input
                  type="checkbox"
                  checked={participants.includes(s.id)}
                  onChange={() => setParticipants((v) => toggle(v, s.id))}
                />
                {s.name}
              </label>
            ))}
          </div>
        </details>
      )}

      <div className="flex gap-2">
        <button
          type="button"
          className={`${BTN} ${BTN_SM}`}
          disabled={busy || (changingSigned && reason.trim().length < 5)}
          onClick={() => void save()}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onClose}>
          Cancel
        </button>
      </div>
    </div>
  );
}
