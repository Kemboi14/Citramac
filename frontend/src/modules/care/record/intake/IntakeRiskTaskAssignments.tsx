import { useEffect, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import { getIntakeTaskAssignees, type IntakeRiskTaskAction } from "../../../../lib/carePathwayApi";
import { errorText } from "../../triage/helpers";
import { INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";

export function IntakeRiskTaskAssignments({
  patientId,
  selectedActionCodes,
  value,
  onChange,
}: {
  patientId: string;
  selectedActionCodes: string[];
  value: Record<string, string>;
  onChange: (value: Record<string, string>) => void;
}) {
  const { accessToken } = useAuth();
  const [result, setResult] = useState<{
    key: string;
    actions: IntakeRiskTaskAction[];
    error?: string;
  } | null>(null);
  const actionKey = [...new Set(selectedActionCodes)].sort().join(",");

  useEffect(() => {
    if (!accessToken || !actionKey) return;
    let cancelled = false;
    getIntakeTaskAssignees(accessToken, patientId, actionKey.split(","))
      .then((result) => {
        if (cancelled) return;
        setResult({ key: actionKey, actions: result.actions });
      })
      .catch((e) => {
        if (cancelled) return;
        setResult({
          key: actionKey,
          actions: [],
          error: errorText(e, "Couldn't load the eligible clinicians."),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, patientId, actionKey]);

  const currentResult = result?.key === actionKey ? result : null;
  const actions = actionKey ? (currentResult?.actions ?? null) : [];
  const error = currentResult?.error ?? null;
  const selected = actions?.filter((action) => selectedActionCodes.includes(action.code)) ?? [];
  if (!actionKey || (actions?.length === 0 && !error)) return null;

  return (
    <section className="border-t border-surface-border pt-3" aria-labelledby="intake-task-heading">
      <h3 id="intake-task-heading" className="text-[13px] font-semibold text-ink-900">
        Assign follow-up actions
      </h3>
      <p className="mt-1 text-[12px] text-ink-500">
        Each selected follow-up becomes a task in the named clinician’s My Tasks.
      </p>
      {actions === null && (
        <p role="status" className="mt-2 text-[12px] text-ink-500">
          Loading eligible clinicians…
        </p>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
      {selected.map((action) => (
        <div
          key={action.code}
          className="grid gap-1 border-b border-surface-border py-3 sm:grid-cols-[minmax(12rem,1fr)_minmax(16rem,1.3fr)] sm:items-center"
        >
          <label htmlFor={`intake-task-${action.code}`} className="text-[13px] text-ink-800">
            {action.label}
          </label>
          <select
            id={`intake-task-${action.code}`}
            className={INPUT}
            value={value[action.code] ?? ""}
            disabled={action.people.length === 0}
            onChange={(event) => onChange({ ...value, [action.code]: event.target.value })}
          >
            <option value="">
              {action.people.length
                ? "Choose a responsible clinician"
                : "No eligible clinician at this branch"}
            </option>
            {action.people.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </select>
        </div>
      ))}
    </section>
  );
}
