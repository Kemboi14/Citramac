import { useEffect, useState } from "react";
import { useAuth } from "../auth/useAuth";
import { ApiError } from "../lib/apiClient";
import { StarInput } from "../components/StarRating";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { AutoResizeTextarea } from "./care/shared/AutoResizeTextarea";
import { getMyFeedback, giveFeedback, type MyFeedback } from "../lib/feedbackApi";

const CARD = "rounded-lg border border-surface-border bg-surface-card p-5 shadow-sm";
const LABEL = "flex flex-col gap-1.5 text-[12.5px] font-normal text-ink-900";
const LABEL_TEXT = "font-semibold text-ink-700";
const INPUT =
  "w-full rounded-lg border border-surface-border bg-surface-bg px-3 py-2 text-[13px] font-normal text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green focus:bg-surface-card";
const SECONDARY_BTN =
  "inline-flex items-center justify-center rounded-[9px] border border-surface-border bg-surface-card px-4 py-2 text-[13px] font-semibold text-ink-700 transition-colors duration-150 hover:bg-surface-bg disabled:cursor-not-allowed disabled:opacity-50";
const BTN =
  "inline-flex items-center justify-center rounded-[9px] border border-brand-green bg-brand-green px-4 py-2 text-[13px] font-semibold text-on-primary transition-colors duration-150 hover:border-brand-green-dark hover:bg-brand-green-dark disabled:cursor-not-allowed disabled:opacity-50";

const COLUMNS = [
  {
    key: "works_well",
    label: "What works well",
    hint: "Screens, steps or features that help you in your work.",
  },
  {
    key: "needs_improvement",
    label: "What needs improvement",
    hint: "What is slow, confusing, missing or gets in the way.",
  },
  {
    key: "follow_up",
    label: "Recommendations or issues to follow up",
    hint: "Changes you suggest, or problems the team should come back to you about.",
  },
] as const;

type TextKey = (typeof COLUMNS)[number]["key"];

const EMPTY_TEXT: Record<TextKey, string> = {
  works_well: "",
  needs_improvement: "",
  follow_up: "",
};

/** Any organisation staff member gives feedback on using CITRAMAC. It goes to
 * the platform team (Super Admin), not to the organisation. */
export function FeedbackPage() {
  const { accessToken } = useAuth();
  const [data, setData] = useState<MyFeedback | null>(null);
  const [role, setRole] = useState("");
  const [years, setYears] = useState("");
  const [rating, setRating] = useState<number | null>(null);
  const [text, setText] = useState(EMPTY_TEXT);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    getMyFeedback(accessToken)
      .then((loaded) => {
        setData(loaded);
        setRole((current) => current || loaded.suggested_role);
      })
      .catch((err) =>
        setError(err instanceof ApiError ? err.message : "Your feedback could not be loaded."),
      );
  }, [accessToken]);

  const yearsNumber = years.trim() === "" ? null : Number(years);
  const yearsValid = yearsNumber !== null && Number.isInteger(yearsNumber) && yearsNumber >= 0;
  const ready =
    role.trim() !== "" &&
    yearsValid &&
    rating !== null &&
    COLUMNS.some(({ key }) => text[key].trim() !== "");

  function askToConfirm(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setError(null);
    setConfirming(true);
  }

  async function send() {
    if (!accessToken || !ready) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await giveFeedback(accessToken, {
        role_designation: role.trim(),
        years_of_practice: yearsNumber,
        rating,
        ...text,
      });
      setText(EMPTY_TEXT);
      setRating(null);
      setConfirming(false);
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Your feedback could not be sent.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-5">
      <div>
        <h1 className="font-display text-xl font-bold text-ink-900">Give feedback</h1>
        <p className="mt-1 text-[13px] text-ink-600">
          Tell the CITRAMAC team honestly what it is like to use the system. Your feedback goes to
          the platform team, not your organisation. Please do not name or describe any client.
        </p>
      </div>

      {saved ? (
        <section className={`${CARD} flex flex-col items-start gap-3`} role="status">
          <h2 className="text-[15px] font-semibold text-ink-900">Thank you for your feedback</h2>
          <p className="text-[13px] text-ink-600">It has been sent to the CITRAMAC team.</p>
          <button type="button" className={SECONDARY_BTN} onClick={() => setSaved(false)}>
            Give more feedback
          </button>
        </section>
      ) : (
        <form onSubmit={askToConfirm} className={`${CARD} flex flex-col gap-4`}>
          <div className="grid gap-4 sm:grid-cols-3">
            <label className={LABEL}>
              <span className={LABEL_TEXT}>Name</span>
              <input className={INPUT} value={data?.name ?? ""} readOnly aria-readonly />
            </label>
            <label className={LABEL}>
              <span className={LABEL_TEXT}>Role / designation</span>
              <input
                className={INPUT}
                value={role}
                maxLength={200}
                onChange={(e) => setRole(e.target.value)}
                required
              />
            </label>
            <label className={LABEL}>
              <span className={LABEL_TEXT}>Years of practice</span>
              <input
                className={INPUT}
                type="number"
                min={0}
                max={70}
                step={1}
                inputMode="numeric"
                value={years}
                onChange={(e) => setYears(e.target.value)}
                required
              />
            </label>
          </div>
          <div className={LABEL}>
            <span className={LABEL_TEXT}>Overall rating</span>
            <StarInput value={rating} onChange={setRating} label="Overall rating of the system" />
          </div>
          <div className="flex flex-col gap-4">
            {COLUMNS.map(({ key, label, hint }) => (
              <label key={key} className={LABEL}>
                <span className="flex flex-col gap-0.5">
                  <span className={LABEL_TEXT}>{label}</span>
                  <span className="text-[12px] text-ink-500">{hint}</span>
                </span>
                <AutoResizeTextarea
                  className="font-normal leading-relaxed"
                  rows={4}
                  value={text[key]}
                  onChange={(e) => setText({ ...text, [key]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <p className="text-[12px] text-ink-500">
            Give a rating and fill in at least one of the three boxes. Feedback cannot be changed
            once sent; send another if you have more to say.
          </p>
          {error && !confirming && <p className="text-[13px] text-status-red">{error}</p>}
          <div>
            <button type="submit" className={BTN} disabled={!ready}>
              Send feedback
            </button>
          </div>
        </form>
      )}

      <ConfirmDialog
        open={confirming}
        title="Send your feedback?"
        confirmLabel="Send"
        busyLabel="Sending…"
        cancelLabel="Edit"
        busy={busy}
        error={error}
        onConfirm={send}
        onCancel={() => {
          setConfirming(false);
          setError(null);
        }}
      >
        <p>
          Please check what you have written. Choose <strong>Edit</strong> to make changes, or{" "}
          <strong>Send</strong> to send it to the CITRAMAC team. Feedback cannot be changed once
          sent.
        </p>
      </ConfirmDialog>
    </div>
  );
}
