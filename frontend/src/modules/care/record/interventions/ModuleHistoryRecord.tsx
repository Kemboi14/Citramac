import { ArrowLeft } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import { ApiError } from "../../../../lib/apiClient";
import {
  voidIntervention,
  type InterventionModule,
  type InterventionRecord,
} from "../../../../lib/carePathwayApi";
import { formatDate, formatDateTime, formatTime } from "../../shared/format";
import { BTN_DANGER, BTN_GHOST, BTN_SM, INPUT } from "../../shared/styles";
import { ErrorNote, Field, Tag } from "../../shared/ui";
import { useValueSets, type ValueSetsApi } from "../../shared/useValueSets";
import { ReviewPlanProgress } from "./ReviewPlanProgress";
import { sameName } from "./scope";

type Entry = [label: string, value: string];

/** Short facts for the top of the record, and its notes in reading order. */
function contents(record: InterventionRecord, module: InterventionModule, vs: ValueSetsApi) {
  const facts: Entry[] = [
    ["Date", formatDate(record.performed_at)],
    ["Time", formatTime(record.performed_at)],
    ["Clinician", record.provider_name || "Not recorded"],
  ];
  const review = record.medical_review;
  let notes: Entry[];
  if (review) {
    facts.push(
      ["Reason", vs.label("medical-review-reason", review.reason)],
      ["Physical cause", vs.label("medical-review-physical-cause", review.physical_cause)],
      ["Outcome", vs.label("medical-review-outcome", review.outcome)],
    );
    if (review.re_review_at) facts.push(["Re-review due", formatDateTime(review.re_review_at)]);
    notes = [
      ["Symptoms and examination", record.note],
      ["Impression", review.impression],
    ];
  } else {
    facts.push(
      ["Intervention", record.intervention],
      ["Quantity", String(record.quantity)],
      [
        "Care-plan action",
        sameName(record.activity_title, module.name) ? "" : record.activity_title,
      ],
    );
    notes = [
      ["What was done", record.note],
      ["Client response", record.response],
      ["Outcome", record.outcome],
      ["Next action", record.next_action],
    ];
  }
  const filled = ([, value]: Entry) => Boolean(value);
  return { facts: facts.filter(filled), notes: notes.filter(filled) };
}

/** One record, opened from the History list. */
export function ModuleHistoryRecord({
  patientId,
  module,
  record,
  onBack,
  onCorrected,
}: {
  patientId: string;
  module: InterventionModule;
  record: InterventionRecord;
  onBack: () => void;
  onCorrected: (message: string) => void;
}) {
  const vs = useValueSets();
  const backRef = useRef<HTMLButtonElement>(null);
  useEffect(() => backRef.current?.focus({ preventScroll: true }), []);
  const { facts, notes } = contents(record, module, vs);

  return (
    <article aria-label={`${module.name} record`} className="max-w-4xl">
      <button
        ref={backRef}
        type="button"
        onClick={onBack}
        className="mb-3 inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-brand-green hover:underline"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> All records
      </button>
      <div className="border border-surface-border">
        {record.voided_at && (
          <p className="border-b border-surface-border px-5 py-3 text-[13px] text-ink-700">
            <Tag tone="warn">Corrected</Tag> {record.void_reason}
          </p>
        )}
        <dl className="grid grid-cols-2 gap-x-6 gap-y-4 border-b border-surface-border bg-surface-bg px-5 py-4 sm:grid-cols-3">
          {facts.map(([label, value]) => (
            <div key={label} className="min-w-0">
              <dt className="text-[12px] text-ink-500">{label}</dt>
              <dd className="mt-0.5 break-words text-[13.5px] font-semibold text-ink-900">
                {value}
              </dd>
            </div>
          ))}
        </dl>
        <div className="flex flex-col gap-5 px-5 py-5">
          {notes.map(([label, value]) => (
            <section key={label}>
              <h3 className="text-[13px] font-bold text-ink-900">{label}</h3>
              <p className="mt-1 whitespace-pre-wrap break-words text-[13.5px] leading-6 text-ink-900">
                {value}
              </p>
            </section>
          ))}
          {record.medical_review && (
            <ReviewPlanProgress
              patientId={patientId}
              recordId={record.id}
              fallback={record.next_action}
            />
          )}
          {notes.length === 0 && !record.medical_review && (
            <p className="text-[13px] text-ink-500">No notes recorded.</p>
          )}
        </div>
      </div>
      {/* A group session is corrected where it was documented. */}
      {!record.voided_at && record.module !== "group_psychotherapy" && (
        <Correction record={record} onCorrected={onCorrected} />
      )}
    </article>
  );
}

/** Marks a record made in error: it stays on file and leaves billing and totals. */
function Correction({
  record,
  onCorrected,
}: {
  record: InterventionRecord;
  onCorrected: (message: string) => void;
}) {
  const { accessToken } = useAuth();
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!accessToken || saving) return;
    if (reason.trim().length < 5) {
      setError("Give the reason for the correction (at least 5 characters).");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await voidIntervention(accessToken, record.id, reason.trim());
      onCorrected("Record corrected; it no longer counts towards delivered totals or billing.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't correct this record.");
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <button
        type="button"
        onClick={() => setEditing(true)}
        className="mt-3 text-[12.5px] text-ink-500 underline hover:text-ink-900"
      >
        Recorded in error?
      </button>
    );
  }
  return (
    <form
      className="mt-3 flex flex-col gap-2.5"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <Field label="Reason for correction" htmlFor={`${id}-reason`}>
        <input
          id={`${id}-reason`}
          className={`${INPUT} !rounded-none`}
          value={reason}
          required
          onChange={(e) => setReason(e.target.value)}
        />
      </Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={`${BTN_DANGER} ${BTN_SM}`} disabled={saving}>
          {saving ? "Correcting…" : "Mark as recorded in error"}
        </button>
        <button
          type="button"
          className={`${BTN_GHOST} ${BTN_SM}`}
          onClick={() => {
            setEditing(false);
            setError(null);
          }}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
