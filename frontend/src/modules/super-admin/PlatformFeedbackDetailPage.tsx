import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { StarDisplay } from "../../components/StarRating";
import { ApiError } from "../../lib/apiClient";
import { getPlatformFeedback, sentOn, type FeedbackEntry } from "../../lib/feedbackApi";

const SECTIONS = [
  { key: "works_well", label: "What works well" },
  { key: "needs_improvement", label: "What needs improvement" },
  { key: "follow_up", label: "Recommendations or issues to follow up" },
] as const;

/** Super Admin: one piece of feedback, on a page of its own. */
export function PlatformFeedbackDetailPage() {
  const { id = "" } = useParams();
  const { accessToken } = useAuth();
  const [entry, setEntry] = useState<FeedbackEntry | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    getPlatformFeedback(accessToken, id)
      .then(setEntry)
      .catch((err) =>
        setError(err instanceof ApiError ? err.message : "This feedback could not be loaded."),
      );
  }, [accessToken, id]);

  return (
    <div className="flex w-full flex-col gap-5">
      {error && <p className="text-[13px] text-status-red">{error}</p>}
      {!entry && !error && <p className="text-[13px] text-ink-500">Loading…</p>}

      {entry && (
        <article className="rounded-lg border border-surface-border bg-surface-card shadow-sm">
          <header className="flex flex-wrap items-start justify-between gap-4 border-b border-surface-border px-8 py-6">
            <div>
              <h1 className="font-display text-xl font-bold text-ink-900">{entry.name}</h1>
              <p className="mt-1 text-[13px] text-ink-600">
                {entry.role_designation} · {entry.years_of_practice}{" "}
                {entry.years_of_practice === 1 ? "year" : "years"} of practice
              </p>
              <p className="mt-0.5 text-[13px] text-ink-600">
                {entry.organization_name}
                {entry.branch_name ? ` · ${entry.branch_name}` : ""}
              </p>
            </div>
            <div className="flex flex-col items-end gap-1.5">
              <StarDisplay value={entry.rating} size={20} />
              <span className="text-[12px] text-ink-500">Sent {sentOn(entry.created_at)}</span>
            </div>
          </header>
          <div className="flex flex-col gap-8 px-8 py-7">
            {SECTIONS.map(({ key, label }) => (
              <section key={key}>
                <h2 className="text-[12px] font-semibold uppercase tracking-wide text-ink-500">
                  {label}
                </h2>
                {entry[key] ? (
                  <p className="mt-2 whitespace-pre-wrap break-words max-w-[110ch] text-[14px] leading-7 text-ink-900">
                    {entry[key]}
                  </p>
                ) : (
                  <p className="mt-2 text-[13px] italic text-ink-500">Nothing written.</p>
                )}
              </section>
            ))}
          </div>
        </article>
      )}
    </div>
  );
}
