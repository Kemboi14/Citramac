import { useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import type { PlanWorkspace } from "../../../../lib/carePathwayApi";
import { recordPlanReview, setReviewDate } from "../../../../lib/carePlanDeliveryApi";
import { formatDate } from "../../shared/format";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";

const DECISION = "care-plan-review-decision";
const SECTION_TITLE = "text-[11px] font-bold uppercase tracking-[.5px] text-ink-500";

function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** When the plan is next reviewed, and the reviews so far. A review records the
 * team's decision; changing the plan is done above and signed as a new version. */
export function ReviewSection({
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
  const [recording, setRecording] = useState(false);
  const [decision, setDecision] = useState("");
  const [summary, setSummary] = useState("");
  const [nextDate, setNextDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const today = todayIso();
  const due = ws.review_date && ws.review_date <= today;
  const ready =
    decision && summary.trim().length >= 10 && (decision === "CLOSE" || nextDate > today);

  async function run(work: (token: string) => Promise<PlanWorkspace>, failure: string) {
    if (!accessToken) return false;
    setBusy(true);
    setError(null);
    try {
      onChange(await work(accessToken));
      return true;
    } catch (e) {
      setError(errorText(e, failure));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function submit() {
    const ok = await run(
      (t) =>
        recordPlanReview(t, patientId, {
          decision,
          summary,
          next_review_date: nextDate || null,
        }),
      "Couldn't record the review.",
    );
    if (ok) {
      setRecording(false);
      setDecision("");
      setSummary("");
      setNextDate("");
    }
  }

  return (
    <section aria-labelledby="plan-review">
      <div className="mb-2 flex max-w-[880px] items-baseline justify-between gap-3">
        <h3 id="plan-review" className={SECTION_TITLE}>
          Review
        </h3>
        {!disabled && ws.version > 0 && !recording && (
          <button
            type="button"
            className="text-[12.5px] font-semibold text-ink-500 hover:text-ink-900"
            onClick={() => setRecording(true)}
          >
            + Record a review
          </button>
        )}
      </div>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex max-w-[880px] flex-col gap-3 rounded-xl border border-surface-border bg-surface-card px-4 py-3">
        <label className="flex flex-wrap items-center gap-3 text-[13px] text-ink-900">
          <span className="font-semibold">
            Next review <span className="text-priority-red">*</span>
          </span>
          {disabled ? (
            <span>{ws.review_date ? formatDate(ws.review_date) : "—"}</span>
          ) : (
            <input
              type="date"
              className={`${INPUT} !w-auto`}
              min={today}
              value={ws.review_date ?? ""}
              onChange={(e) =>
                void run(
                  (t) => setReviewDate(t, patientId, e.target.value),
                  "Couldn't set the review date.",
                )
              }
            />
          )}
          {due && <span className="font-semibold text-priority-orange">Review due</span>}
        </label>

        {recording && (
          <form
            className="grid grid-cols-1 gap-3 border-t border-surface-border pt-3 sm:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (ready) void submit();
            }}
          >
            <label className="flex flex-col gap-1.5 sm:col-span-2">
              <span className={FIELD_LABEL}>
                Decision <span className="text-priority-red">*</span>
              </span>
              <select
                className={INPUT}
                value={decision}
                onChange={(e) => setDecision(e.target.value)}
              >
                <option value="">— choose —</option>
                {vs.options(DECISION).map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.display}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1.5">
              <span className={FIELD_LABEL}>
                Next review {decision !== "CLOSE" && <span className="text-priority-red">*</span>}
              </span>
              <input
                type="date"
                className={INPUT}
                min={today}
                value={nextDate}
                onChange={(e) => setNextDate(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1.5 sm:col-span-3">
              <span className={FIELD_LABEL}>
                Summary of the review <span className="text-priority-red">*</span>
              </span>
              <textarea
                className={INPUT}
                rows={3}
                placeholder="Progress against the goals, what the team agreed and why"
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
              />
            </label>
            {decision === "CHANGE" && (
              <p className="text-[12.5px] text-ink-700 sm:col-span-3">
                Make the changes to the goals and actions above, then sign the new version.
              </p>
            )}
            <div className="flex gap-2 sm:col-span-3">
              <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={busy || !ready}>
                Record review
              </button>
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() => setRecording(false)}
              >
                Cancel
              </button>
            </div>
          </form>
        )}

        {ws.reviews.length > 0 && (
          <ul className="flex flex-col gap-2 border-t border-surface-border pt-3">
            {ws.reviews.map((r) => (
              <li key={r.id} className="text-[12.5px] text-ink-700">
                <span className="font-semibold text-ink-900">{vs.label(DECISION, r.decision)}</span>
                <span className="text-ink-500">
                  {" "}
                  · v{r.plan_version} · {r.reviewed_by}, {formatDate(r.reviewed_at)}
                  {r.next_review_date ? ` · next ${formatDate(r.next_review_date)}` : ""}
                </span>
                <span className="block whitespace-pre-wrap">{r.summary}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
