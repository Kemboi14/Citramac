import { useId, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import {
  getMedicalReviewSummary,
  signMedicalReview,
  type InterventionModule,
  type MedicalReviewSummary as MedicalReviewSummaryData,
} from "../../../../lib/carePathwayApi";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { BTN, BTN_SM, INPUT as FIELD } from "../../shared/styles";
import { ErrorNote, Field } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";
import { billingNote } from "../interventions/rates";
import { useRecordData } from "../useRecordData";
import { Choices } from "./Choices";
import { MedicalReviewPlan, WhenField } from "./MedicalReviewPlan";
import { PrescribingModule } from "./PrescribingModule";
import { EMPTY_PLAN, planPayload, planReady } from "./reviewPlan";
import { MedicalReviewSummary, MedicalReviewWarnings } from "./MedicalReviewSummary";

// Square, to match the text areas and tables on this page.
const INPUT = `${FIELD} !rounded-none`;
const RE_REVIEW = "TREAT_AND_RE_REVIEW";

/** What signing does, so the prescriber never updates a second screen. */
const CONSEQUENCE = new Map([
  ["FIT_FOR_CARE_HERE", "Signing closes the open medical review tasks and the care-plan action."],
  [RE_REVIEW, "Signing closes this review's tasks and adds the re-review to your tasks."],
  ["TRANSFER", "Signing closes this review's tasks and adds the transfer to your tasks."],
]);

/** Medical review: the form, any warning to act on first, and the record on request. */
export function MedicalReviewModule({
  patientId,
  module,
  onRecorded,
}: {
  patientId: string;
  module: InterventionModule;
  onRecorded: (message: string) => void;
}) {
  const [now] = useState(() => Date.now());
  const { data, error } = useRecordData(
    patientId,
    0,
    (token) => getMedicalReviewSummary(token, patientId),
    "Couldn't load the medical review summary.",
  );
  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (!data) return <p className="mt-4 text-[13px] text-ink-500">Loading…</p>;
  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <MedicalReviewWarnings data={data} now={now} />
      <MedicalReviewSummary data={data} />
      {data.can_sign ? (
        <MedicalReviewForm
          patientId={patientId}
          module={module}
          staff={data.staff}
          onRecorded={onRecorded}
        />
      ) : (
        <p className="text-[13px] text-ink-500">Only a prescriber can sign a medical review.</p>
      )}
    </div>
  );
}

function MedicalReviewForm({
  patientId,
  module,
  staff,
  onRecorded,
}: {
  patientId: string;
  module: InterventionModule;
  staff: MedicalReviewSummaryData["staff"];
  onRecorded: (message: string) => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const id = useId();
  const [requestId] = useState(() => crypto.randomUUID());
  const [form, setForm] = useState({
    reason: "",
    findings: "",
    physical_cause: "",
    impression: "",
    outcome: "",
    re_review_at: "",
  });
  const [plan, setPlan] = useState(EMPTY_PLAN);
  const [prescribing, setPrescribing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (changes: Partial<typeof form>) => setForm((f) => ({ ...f, ...changes }));
  const reReview = form.outcome === RE_REVIEW;
  const ready =
    form.reason !== "" &&
    form.findings.trim().length >= 5 &&
    form.physical_cause !== "" &&
    form.outcome !== "" &&
    planReady(plan, form.outcome) &&
    (!reReview || form.re_review_at !== "");

  const submit = async () => {
    if (!accessToken || !ready || saving) return;
    setSaving(true);
    setError(null);
    try {
      await signMedicalReview(accessToken, patientId, {
        ...form,
        client_request_id: requestId,
        re_review_at: reReview ? form.re_review_at : null,
        plan: planPayload(plan, form.outcome),
      });
      onRecorded("Medical review signed.");
    } catch (e) {
      setError(errorText(e, "Couldn't sign this medical review."));
      setSaving(false);
    }
  };

  const choose = (
    field: "reason" | "physical_cause" | "outcome",
    label: string,
    valueset: string,
    value: string,
  ) => (
    <Choices
      label={label}
      name={`${id}-${field}`}
      options={vs.options(valueset)}
      value={value}
      onChange={(code) => set({ [field]: code })}
    />
  );

  // Not a <form>: Enter in a field, or in the medication orders, must never sign.
  return (
    <div
      role="form"
      aria-label="Medical review"
      className="flex flex-col gap-4 border-t border-surface-border pt-4"
    >
      <ErrorNote>{vs.error}</ErrorNote>
      {choose("reason", "Reason for review", "medical-review-reason", form.reason)}
      <Field label="Symptoms and examination" htmlFor={`${id}-findings`}>
        <AutoResizeTextarea
          id={`${id}-findings`}
          rows={3}
          required
          maxLength={4000}
          value={form.findings}
          onChange={(e) => set({ findings: e.target.value })}
        />
      </Field>
      {choose(
        "physical_cause",
        "Physical cause",
        "medical-review-physical-cause",
        form.physical_cause,
      )}
      <Field label="Impression (optional)" htmlFor={`${id}-impression`}>
        <input
          id={`${id}-impression`}
          className={INPUT}
          maxLength={500}
          value={form.impression}
          onChange={(e) => set({ impression: e.target.value })}
        />
      </Field>
      {choose("outcome", "Outcome", "medical-review-outcome", form.outcome)}
      {reReview && (
        <WhenField
          label="Re-review due"
          value={form.re_review_at}
          onChange={(re_review_at) => set({ re_review_at })}
        />
      )}
      <MedicalReviewPlan
        plan={plan}
        staff={staff}
        transfer={form.outcome === "TRANSFER"}
        onChange={setPlan}
      />
      <div>
        <button
          type="button"
          aria-expanded={prescribing}
          onClick={() => setPrescribing(!prescribing)}
          className="text-[13px] font-semibold text-priority-green hover:underline"
        >
          {prescribing ? "Close medication orders" : "Prescribe or change a medicine"}
        </button>
        {prescribing && (
          <div className="mt-3 border border-surface-border p-4">
            <p className="mb-3 text-[12.5px] text-ink-500">
              An order here is placed straight away, before the review is signed.
            </p>
            <PrescribingModule patientId={patientId} />
          </div>
        )}
      </div>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-surface-border pt-3">
        <span className="text-[11.5px] text-ink-500">
          {plan.open
            ? "Save or close the action you are writing before you sign."
            : (CONSEQUENCE.get(form.outcome) ?? billingNote(module))}
        </span>
        <button
          type="button"
          className={`${BTN} ${BTN_SM}`}
          disabled={!ready || saving}
          onClick={() => void submit()}
        >
          {saving ? "Signing…" : "Sign medical review"}
        </button>
      </div>
    </div>
  );
}
