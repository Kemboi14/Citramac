import { Plus, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import {
  getObservationConfig,
  type MedicalReviewSummary,
  type ObservationConfig,
  type ReviewActionKind,
} from "../../../../lib/carePathwayApi";
import { searchLoinc, type LoincCode } from "../../../../lib/limsApi";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { formatDateTime } from "../../shared/format";
import { BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT as FIELD } from "../../shared/styles";
import { ErrorNote, Field } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { Choices } from "./Choices";
import {
  actionReady,
  hoursFromNow,
  isUntouched,
  newAction,
  type ActionDraft,
  type PlanDraft,
} from "./reviewPlan";

const INPUT = `${FIELD} !rounded-none`;
/** A boxed button, and how it looks when it is the one chosen. */
const BOX =
  "flex min-h-[40px] items-center gap-1.5 border px-3.5 text-left text-[13px] transition-colors disabled:cursor-not-allowed disabled:opacity-50";
const BOX_OFF = "border-surface-border text-ink-900 enabled:hover:border-brand-green";
const BOX_ON = "border-brand-green bg-brand-green-tint font-semibold text-brand-green";
const LINK =
  "text-[12.5px] font-semibold text-ink-700 underline-offset-2 hover:text-ink-900 hover:underline disabled:opacity-50";
type Staff = MedicalReviewSummary["staff"];

const KINDS: { kind: ReviewActionKind; label: string; many?: boolean; nurse?: boolean }[] = [
  { kind: "LAB_TESTS", label: "Order lab tests" },
  { kind: "REPEAT_VITALS", label: "Repeat vital signs", nurse: true },
  { kind: "OBSERVATION_LEVEL", label: "Change observation level" },
  { kind: "PSYCHIATRIC_REVIEW", label: "Request psychiatric review" },
  { kind: "NURSING_INSTRUCTION", label: "Nursing instruction", many: true, nurse: true },
  { kind: "OTHER", label: "Write your own", many: true },
];
const TITLE = new Map(KINDS.map((k) => [k.kind, k.label]));
const REVIEW_URGENCY = [
  { code: "urgent", display: "Urgent" },
  { code: "routine", display: "Routine" },
];
const TRANSFER_URGENCY = [
  { code: "asap", display: "Emergency — now" },
  { code: "urgent", display: "Urgent" },
];

/** "What happens next": one action is written at a time, then becomes a line in
 * the plan. Signing carries each out where it is done (medical_review_plan.py). */
export function MedicalReviewPlan({
  plan,
  staff,
  transfer,
  onChange,
}: {
  plan: PlanDraft;
  staff: Staff;
  /** The outcome is a transfer: ask where, why and how urgently. */
  transfer: boolean;
  onChange: (plan: PlanDraft) => void;
}) {
  const id = useId();
  const vs = useValueSets();
  const { open } = plan;
  const setTransfer = (changes: Partial<PlanDraft["transfer"]>) =>
    onChange({ ...plan, transfer: { ...plan.transfer, ...changes } });
  const hasNurse = staff.some((p) => p.nurse);
  const available = KINDS.filter(
    ({ kind, many, nurse }) =>
      (many || !plan.actions.some((a) => a.kind === kind)) && (hasNurse || !nurse),
  );
  const listed = plan.actions.filter((a) => a.key !== open?.key);

  /** The plan with the open action saved into it, when it is complete. */
  const saved = (): PlanDraft => {
    if (!open || !actionReady(open)) return { ...plan, open: null };
    return {
      ...plan,
      open: null,
      actions: plan.actions.some((a) => a.key === open.key)
        ? plan.actions.map((a) => (a.key === open.key ? open : a))
        : [...plan.actions, open],
    };
  };
  // Moving on saves a complete action. A half-written one is finished or closed first.
  const canMoveOn = !open || actionReady(open) || isUntouched(open);

  /** The action in one line, as it reads in the plan. */
  const detail = (a: ActionDraft) => {
    const person = staff.find((p) => p.id === a.assignee)?.name;
    switch (a.kind) {
      case "LAB_TESTS":
        return `${a.tests.map((t) => t.name).join(", ")} (${vs.label("lab-order-priority", a.priority)})`;
      case "OBSERVATION_LEVEL":
        return `${a.level_name} — ${a.reason}`;
      case "PSYCHIATRIC_REVIEW":
        return REVIEW_URGENCY.find((u) => u.code === a.urgency)?.display;
      default:
        return [a.text, person, `by ${formatDateTime(a.due_at)}`].filter(Boolean).join(" · ");
    }
  };

  return (
    <div className="flex flex-col gap-4">
      {transfer && (
        <section
          aria-label="Transfer"
          className="flex flex-col gap-4 border border-surface-border p-4"
        >
          <h3 className="text-[13px] font-bold text-ink-900">Transfer</h3>
          <div className="grid grid-cols-1 gap-x-5 gap-y-4 sm:grid-cols-2">
            <Field label="Where to" htmlFor={`${id}-to`}>
              <input
                id={`${id}-to`}
                className={INPUT}
                maxLength={250}
                value={plan.transfer.destination}
                onChange={(e) => setTransfer({ destination: e.target.value })}
              />
            </Field>
            <Field label="Why" htmlFor={`${id}-why`}>
              <input
                id={`${id}-why`}
                className={INPUT}
                maxLength={250}
                value={plan.transfer.reason}
                onChange={(e) => setTransfer({ reason: e.target.value })}
              />
            </Field>
          </div>
          <Choices
            label="How urgent"
            name={`${id}-urgency`}
            options={TRANSFER_URGENCY}
            value={plan.transfer.urgency}
            onChange={(urgency) => setTransfer({ urgency })}
          />
        </section>
      )}

      <div role="group" aria-labelledby={`${id}-next`}>
        <span id={`${id}-next`} className={FIELD_LABEL}>
          What happens next
        </span>
        {listed.length > 0 && (
          <ul
            aria-label="Plan"
            className="mt-1.5 divide-y divide-surface-border border border-surface-border"
          >
            {listed.map((action) => {
              const title = TITLE.get(action.kind) ?? "";
              return (
                <li
                  key={action.key}
                  className="flex flex-wrap items-baseline gap-x-4 gap-y-1 px-3.5 py-2.5 text-[13px]"
                >
                  <span className="font-semibold text-ink-900 sm:w-44">{title}</span>
                  <span className="min-w-0 flex-1 break-words text-ink-700">{detail(action)}</span>
                  <button
                    type="button"
                    disabled={!canMoveOn}
                    aria-label={`Change ${title}`}
                    onClick={() => onChange({ ...saved(), open: action })}
                    className={LINK}
                  >
                    Change
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove ${title}`}
                    onClick={() =>
                      onChange({
                        ...plan,
                        actions: plan.actions.filter((a) => a.key !== action.key),
                      })
                    }
                    className={LINK}
                  >
                    Remove
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <div className="mt-2 flex flex-wrap gap-2">
          {available.map(({ kind, label }) => {
            const on = open?.kind === kind;
            return (
              <button
                key={kind}
                type="button"
                aria-pressed={on}
                disabled={!on && !canMoveOn}
                onClick={() => !on && onChange({ ...saved(), open: newAction(kind) })}
                className={`${BOX} ${on ? BOX_ON : BOX_OFF}`}
              >
                <Plus className="h-3.5 w-3.5" /> {label}
              </button>
            );
          })}
        </div>
        {!hasNurse && (
          <p className="mt-2 text-[12.5px] text-ink-500">
            Nursing tasks appear here once your Org Admin adds a nurse to this branch.
          </p>
        )}
        {open && (
          <ActionEditor
            key={open.key}
            action={open}
            staff={staff}
            onChange={(changes) => onChange({ ...plan, open: { ...open, ...changes } })}
            onKeep={() => onChange(saved())}
            onClose={() => onChange({ ...plan, open: null })}
          />
        )}
      </div>

      <Field label="Note (optional)" htmlFor={`${id}-note`}>
        <AutoResizeTextarea
          id={`${id}-note`}
          rows={2}
          maxLength={2000}
          value={plan.note}
          onChange={(e) => onChange({ ...plan, note: e.target.value })}
        />
      </Field>
    </div>
  );
}

/** The one action being written. */
function ActionEditor({
  action,
  staff,
  onChange,
  onKeep,
  onClose,
}: {
  action: ActionDraft;
  staff: Staff;
  onChange: (changes: Partial<ActionDraft>) => void;
  onKeep: () => void;
  onClose: () => void;
}) {
  const title = TITLE.get(action.kind) ?? "";
  const section = useRef<HTMLElement>(null);
  // Opening an action takes the keyboard straight to it.
  useEffect(() => section.current?.focus(), []);
  return (
    <section
      ref={section}
      tabIndex={-1}
      aria-label={title}
      className="mt-3 flex flex-col gap-4 border border-surface-border p-4 outline-none"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[13px] font-bold text-ink-900">{title}</h3>
        <button
          type="button"
          onClick={onClose}
          aria-label={`Close ${title}`}
          className="grid h-7 w-7 place-items-center text-ink-500 hover:text-ink-900"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      <ActionFields action={action} staff={staff} onChange={onChange} />
      <button
        type="button"
        disabled={!actionReady(action)}
        onClick={onKeep}
        className={`${BTN_GHOST} ${BTN_SM} self-start !rounded-none`}
      >
        Save to plan
      </button>
    </section>
  );
}

function ActionFields({
  action,
  staff,
  onChange,
}: {
  action: ActionDraft;
  staff: Staff;
  onChange: (changes: Partial<ActionDraft>) => void;
}) {
  const id = useId();
  if (action.kind === "LAB_TESTS") return <LabFields action={action} onChange={onChange} />;
  if (action.kind === "OBSERVATION_LEVEL")
    return <LevelFields action={action} onChange={onChange} />;
  if (action.kind === "PSYCHIATRIC_REVIEW")
    return (
      <Choices
        label="How urgent"
        name={`${id}-urgency`}
        options={REVIEW_URGENCY}
        value={action.urgency}
        onChange={(urgency) => onChange({ urgency })}
      />
    );

  const people = action.kind === "OTHER" ? staff : staff.filter((p) => p.nurse);
  return (
    <>
      {action.kind !== "REPEAT_VITALS" && (
        <Field label="What is to be done" htmlFor={`${id}-text`}>
          <input
            id={`${id}-text`}
            className={INPUT}
            maxLength={250}
            value={action.text}
            onChange={(e) => onChange({ text: e.target.value })}
          />
        </Field>
      )}
      <Field
        label={action.kind === "OTHER" ? "Who does it" : "Nurse"}
        htmlFor={`${id}-who`}
        className="sm:w-1/2"
      >
        {/* A list of staff can be long, so this one stays a drop-down. */}
        <select
          id={`${id}-who`}
          className={INPUT}
          value={action.assignee}
          onChange={(e) => onChange({ assignee: e.target.value })}
        >
          <option value="">— choose —</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </Field>
      <WhenField label="When" value={action.due_at} onChange={(due_at) => onChange({ due_at })} />
    </>
  );
}

const SOON: [string, number][] = [
  ["1 hour", 1],
  ["4 hours", 4],
  ["Tomorrow", 24],
];

/** A date and time, with the common ones in one tap. */
export function WhenField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id}>
      <div className="flex flex-wrap gap-2">
        {SOON.map(([name, hours]) => (
          <button
            key={name}
            type="button"
            onClick={() => onChange(hoursFromNow(hours))}
            className={`${BOX} ${BOX_OFF}`}
          >
            {name}
          </button>
        ))}
        <input
          id={id}
          type="datetime-local"
          className={`${INPUT} !w-auto`}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </div>
    </Field>
  );
}

/** "Glucose [Mass/volume] in Serum or Plasma" → "Glucose in Serum or Plasma". */
const testName = (description: string) => description.replace(/\s*\[[^\]]*\]/g, "");

function LabFields({
  action,
  onChange,
}: {
  action: ActionDraft;
  onChange: (changes: Partial<ActionDraft>) => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const id = useId();
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<LoincCode[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    const timer = setTimeout(
      () =>
        searchLoinc(accessToken, query.trim())
          .then((rows) => {
            if (cancelled) return;
            setFound(rows);
            setError(null);
          })
          .catch(() => !cancelled && setError("Couldn't load the laboratory tests.")),
      query ? 250 : 0,
    );
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [accessToken, query]);

  // Chosen tests come first, so they stay in view when the search changes.
  const chosen = new Set(action.tests.map((t) => t.code));
  const shown = [
    ...action.tests,
    ...found
      .filter((f) => !chosen.has(f.code))
      .map((f) => ({ code: f.code, name: testName(f.description) })),
  ];
  const toggle = (test: { code: string; name: string }) =>
    onChange({
      tests: chosen.has(test.code)
        ? action.tests.filter((t) => t.code !== test.code)
        : [...action.tests, test],
    });

  return (
    <>
      <ErrorNote>{error}</ErrorNote>
      <Field label="Find a test" htmlFor={`${id}-find`} className="sm:w-1/2">
        <input
          id={`${id}-find`}
          type="search"
          className={INPUT}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </Field>
      <div role="group" aria-label="Tests" className="flex flex-wrap gap-2">
        {shown.map((test) => {
          const on = chosen.has(test.code);
          return (
            <button
              key={test.code}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(test)}
              className={`${BOX} ${on ? BOX_ON : BOX_OFF}`}
            >
              {test.name}
            </button>
          );
        })}
      </div>
      <Choices
        label="Priority"
        name={`${id}-priority`}
        options={vs.options("lab-order-priority")}
        value={action.priority}
        onChange={(priority) => onChange({ priority })}
      />
    </>
  );
}

function LevelFields({
  action,
  onChange,
}: {
  action: ActionDraft;
  onChange: (changes: Partial<ActionDraft>) => void;
}) {
  const { accessToken } = useAuth();
  const id = useId();
  const [levels, setLevels] = useState<ObservationConfig["levels"]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getObservationConfig(accessToken)
      .then((config) => !cancelled && setLevels(config.levels))
      .catch(() => !cancelled && setError("Couldn't load the observation levels."));
    return () => {
      cancelled = true;
    };
  }, [accessToken]);
  return (
    <>
      <ErrorNote>{error}</ErrorNote>
      <Choices
        label="Level"
        name={`${id}-level`}
        options={levels}
        value={action.level}
        onChange={(level) =>
          onChange({ level, level_name: levels.find((l) => l.code === level)?.display ?? level })
        }
      />
      <Field label="Reason" htmlFor={`${id}-reason`}>
        <input
          id={`${id}-reason`}
          className={INPUT}
          maxLength={250}
          value={action.reason}
          onChange={(e) => onChange({ reason: e.target.value })}
        />
      </Field>
    </>
  );
}
