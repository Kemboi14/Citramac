import { useEffect, useState } from "react";
import { useAuth } from "../../../auth/useAuth";
import { ApiError } from "../../../lib/apiClient";
import {
  getTaskOwners,
  registerTriageTasks,
  type CareTask,
  type TaskPerson,
} from "../../../lib/carePathwayApi";
import type { SigningTask } from "../../../lib/triageV4Api";
import { formatDateTime } from "../shared/format";
import { BTN, INPUT } from "../shared/styles";
import { ErrorNote, Field } from "../shared/ui";

/**
 * Every triage task is assigned to a named member of the clinical staff, picked
 * from a drop-down (owner rule, 2026-11-10). No team and no free text. The list
 * holds only staff who can open the triage's branch (task_assignees.py).
 * A Section N action can go to several people (owner decision, 2026-12-01): the
 * first is the lead, and the server enforces who may lead (triage_care_plan).
 */

/** The clinical staff a task on this triage can be assigned to. */
export function useTaskPeople(triageId: string) {
  const { accessToken } = useAuth();
  const [people, setPeople] = useState<TaskPerson[] | null>(null);
  const [leadScope, setLeadScope] = useState<Record<string, string[]>>({});
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getTaskOwners(accessToken, triageId)
      .then((r) => {
        if (cancelled) return;
        setPeople(r.people);
        setLeadScope(r.lead_scope ?? {});
        setError(null);
      })
      .catch(() => {
        if (!cancelled) setError("Couldn't load the staff list — check your connection.");
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, triageId]);
  return { people, leadScope, error };
}

export function PersonSelect({
  id,
  value,
  people,
  disabled,
  invalid,
  onChange,
}: {
  id: string;
  value: string;
  people: TaskPerson[] | null;
  disabled?: boolean;
  invalid?: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <select
      id={id}
      className={INPUT}
      value={value}
      disabled={disabled || !people}
      required
      aria-invalid={invalid || undefined}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{people ? "— choose a person —" : "Loading staff…"}</option>
      {(people ?? []).map((p) => (
        <option key={p.id} value={p.id}>
          {p.name}
        </option>
      ))}
    </select>
  );
}

/** Who may lead `code`: everyone offered, unless the action needs a scope of practice. */
function canLead(leadScope: Record<string, string[]>, code: string, personId: string) {
  const allowed = leadScope[code];
  return !allowed || allowed.includes(personId);
}

/**
 * The clinicians for one ticked action, as chips: the first is the lead.
 * Others can be made lead or removed; "Add a clinician" lists the rest of the
 * staff, marking those who can't lead this action.
 */
function ClinicianPicker({
  id,
  code,
  label,
  value,
  people,
  leadScope,
  onChange,
}: {
  id: string;
  code: string;
  label: string;
  value: string[];
  people: TaskPerson[] | null;
  leadScope: Record<string, string[]>;
  onChange: (next: string[]) => void;
}) {
  const nameOf = (personId: string) =>
    people?.find((p) => p.id === personId)?.name ?? "Unknown person";
  const remaining = (people ?? []).filter((p) => !value.includes(p.id));
  const leadInvalid = value.length > 0 && !canLead(leadScope, code, value[0]);
  return (
    <div className="rounded-lg border border-surface-border bg-surface-card p-3">
      <p id={`${id}-label`} className="text-[13px] font-semibold text-ink-900">
        {label}
      </p>
      {value.length > 0 && (
        <ul className="mt-2 flex flex-wrap gap-1.5" aria-labelledby={`${id}-label`}>
          {value.map((personId, index) => (
            <li
              key={personId}
              className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12.5px] ${
                index === 0
                  ? "border-brand-green bg-brand-green-tint text-brand-green-dark"
                  : "border-surface-border bg-surface-bg text-ink-700"
              }`}
            >
              {index === 0 && <span className="font-semibold">Lead ·</span>}
              <span>{nameOf(personId)}</span>
              {index > 0 && canLead(leadScope, code, personId) && (
                <button
                  type="button"
                  className="text-[11.5px] underline hover:text-brand-green-dark"
                  onClick={() => onChange([personId, ...value.filter((v) => v !== personId)])}
                >
                  Make lead
                </button>
              )}
              <button
                type="button"
                className="px-0.5 text-ink-500 hover:text-status-red"
                aria-label={`Remove ${nameOf(personId)}`}
                onClick={() => onChange(value.filter((v) => v !== personId))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <label htmlFor={id} className="sr-only">
        Add a clinician to {label}
      </label>
      <select
        id={id}
        className={`${INPUT} mt-2`}
        value=""
        disabled={!people || remaining.length === 0}
        aria-invalid={value.length === 0 || leadInvalid || undefined}
        onChange={(e) => e.target.value && onChange([...value, e.target.value])}
      >
        <option value="">
          {!people
            ? "Loading staff…"
            : value.length === 0
              ? "— choose the lead clinician —"
              : remaining.length === 0
                ? "Everyone has been added"
                : "+ Add another clinician"}
        </option>
        {remaining.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
            {value.length === 0 && !canLead(leadScope, code, p.id) ? " (can't lead this)" : ""}
          </option>
        ))}
      </select>
      {leadInvalid && (
        <p role="alert" className="mt-1 text-[12px] text-status-red">
          {nameOf(value[0])} can&rsquo;t lead this action. Make someone else lead.
        </p>
      )}
    </div>
  );
}

/**
 * Section N: one row per ticked action, each with one or more clinicians (the
 * first is the lead). "Register as tasks" stays disabled until every ticked
 * action has a lead who may lead it.
 */
export function SectionNTaskRegister({
  triageId,
  actions,
  actionDetails,
  requiredDetailCodes = [],
  schema,
  actionLabel,
  readOnly,
  status = "INITIATED",
  idPrefix,
  onRegistered,
}: {
  triageId: string;
  /** The ticked action codes. */
  actions: string[];
  actionDetails?: Record<string, string>;
  requiredDetailCodes?: string[];
  schema?: "v3" | "v4" | "v5";
  actionLabel: (code: string) => string;
  readOnly: boolean;
  status?: CareTask["status"];
  idPrefix: string;
  /** The triage's tasks after registering; the form clears its ticked actions. */
  onRegistered: (tasks: CareTask[]) => void;
}) {
  const { accessToken } = useAuth();
  const { people, leadScope, error: peopleError } = useTaskPeople(triageId);
  const [assignees, setAssignees] = useState<Record<string, string[]>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const chosen = (code: string) => assignees[code] ?? [];
  const missing = actions.filter((code) => chosen(code).length === 0);
  const badLead = actions.filter(
    (code) => chosen(code).length > 0 && !canLead(leadScope, code, chosen(code)[0]),
  );
  const missingDetails = actions.filter(
    (code) => requiredDetailCodes.includes(code) && !actionDetails?.[code]?.trim(),
  );
  const blocked = !actions.length || missing.length + badLead.length + missingDetails.length > 0;

  async function register() {
    if (!accessToken || readOnly || busy || blocked) return;
    setBusy(true);
    setError(null);
    try {
      const tasks = await registerTriageTasks(accessToken, triageId, {
        tasks: actions.map((code) => ({
          action: code,
          assignees: chosen(code),
          ...(actionDetails?.[code]?.trim() ? { detail: actionDetails[code].trim() } : {}),
        })),
        status,
        schema,
      });
      setAssignees({});
      onRegistered(tasks);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Tasks not registered — check your connection.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (readOnly) return null;
  return (
    <div className="mt-3">
      {actions.length > 0 ? (
        <>
          <p className="mb-2 text-[12.5px] text-ink-500">
            Choose who does each action. The first person is the lead; add others who take part.
            Each person gets their own task, and actions with a care-plan home are added to the care
            plan with these clinicians.
          </p>
          <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
            {actions.map((code) => (
              <ClinicianPicker
                key={code}
                id={`${idPrefix}-assign-${code}`}
                code={code}
                label={actionLabel(code)}
                value={chosen(code)}
                people={people}
                leadScope={leadScope}
                onChange={(next) => setAssignees((current) => ({ ...current, [code]: next }))}
              />
            ))}
          </div>
        </>
      ) : (
        <p className="text-[12.5px] text-ink-500">
          Tick the actions above, then choose who does each one.
        </p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <button type="button" className={BTN} disabled={busy || blocked} onClick={register}>
          {busy ? "Registering…" : "Register as tasks"}
        </button>
        {actions.length > 0 && missing.length > 0 && (
          <span className="text-[12.5px] text-ink-500">
            Choose a lead clinician for every ticked action to register them.
          </span>
        )}
        {missingDetails.length > 0 && (
          <span className="text-[12.5px] text-ink-500">
            Describe “Other” before registering it.
          </span>
        )}
      </div>
      {(error || peopleError) && <ErrorNote>{error ?? peopleError}</ErrorNote>}
    </div>
  );
}

/**
 * Registered Section N tasks, one line per action: who leads, who else takes
 * part, each person's status, and the care-plan action it was added to.
 */
export function RegisteredTaskList({
  tasks,
  statusText,
}: {
  tasks: CareTask[];
  statusText: (task: CareTask) => string;
}) {
  const groups = new Map<string, CareTask[]>();
  for (const task of tasks) {
    const key = `${task.action_code}|${task.action_detail ?? ""}|${task.focus_type ?? ""}`;
    groups.set(key, [...(groups.get(key) ?? []), task]);
  }
  return (
    <ul className="mt-1 space-y-2 text-[13px]">
      {[...groups.values()].map((group) => {
        const ordered = [...group].sort(
          (a, b) =>
            Number(b.care_plan_role === "lead") - Number(a.care_plan_role === "lead") ||
            a.created_at.localeCompare(b.created_at),
        );
        const [lead, ...others] = ordered;
        return (
          <li key={lead.id} className="rounded-md border border-surface-border px-3 py-2">
            <strong>{lead.action_label}</strong>
            {lead.action_detail ? ` · ${lead.action_detail}` : ""}
            {lead.due_at ? ` · due ${formatDateTime(lead.due_at)}` : ""}
            <div className="mt-0.5 text-ink-700">
              Lead: {lead.owner} ({statusText(lead)})
              {others.length > 0 && (
                <>
                  {" · Also: "}
                  {others.map((t) => `${t.owner} (${statusText(t)})`).join(", ")}
                </>
              )}
            </div>
            {lead.care_plan_action && (
              <div className="mt-0.5 text-[12px] text-brand-green-dark">
                ✓ Added to the care plan: {lead.care_plan_action}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** The key the server names when a signing task has no assignee. */
export const signingAssigneeKey = (focus: string) => `task_assignee_${focus}`;

/** The current assignee of each open task, by focus — prefills the signing picks. */
export function existingAssignees(tasks: CareTask[]) {
  const out: Record<string, string> = {};
  for (const t of tasks) {
    if (t.focus_type && t.assignee && t.status !== "COMPLETED") out[t.focus_type] = t.assignee;
  }
  return out;
}

/**
 * The tasks this triage's signature will raise (call-back, PEP decision, duty
 * to protect, psychiatric review…), each with its assignee. The triage cannot
 * be signed until each one has a named person.
 */
export function SigningTaskAssignees({
  triageId,
  tasks,
  value,
  onChange,
  readOnly,
  invalid,
  fieldId,
}: {
  triageId: string;
  tasks: SigningTask[];
  value: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  readOnly: boolean;
  invalid: Set<string>;
  /** The form's id for an answer key, so a sign error can focus the select. */
  fieldId: (key: string) => string;
}) {
  const { people, error } = useTaskPeople(triageId);
  if (readOnly || tasks.length === 0) return null;
  return (
    <div className="mt-4 rounded-lg border border-surface-border bg-surface-bg p-3">
      <p className="text-[13px] font-semibold text-ink-900">Tasks raised when you sign</p>
      <p className="mb-2 text-[12px] text-ink-500">
        Your answers raise these tasks. Choose who does each one before signing.
      </p>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {tasks.map((task) => {
          const key = signingAssigneeKey(task.focus);
          return (
            <Field
              key={task.focus}
              label={task.label}
              htmlFor={fieldId(key)}
              hint={[
                `Usually: ${task.role}`,
                task.due_at ? `due ${formatDateTime(task.due_at)}` : "",
              ]
                .filter(Boolean)
                .join(" · ")}
              error={invalid.has(key) ? "Choose a person for this task." : undefined}
            >
              <PersonSelect
                id={fieldId(key)}
                value={value[task.focus] ?? ""}
                people={people}
                invalid={invalid.has(key)}
                onChange={(person) => onChange({ ...value, [task.focus]: person })}
              />
            </Field>
          );
        })}
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
    </div>
  );
}
