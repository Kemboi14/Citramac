import { useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import { completeCareTask, getMedicalReviewPlan } from "../../../../lib/carePathwayApi";
import { formatDateTime } from "../../shared/format";
import { ErrorNote } from "../../shared/ui";
import { errorText } from "../../triage/helpers";
import { useRecordData } from "../useRecordData";

/** A signed review's plan as it stands now: each action, its status, and
 * "Mark done" on the tasks that are finished here. */
export function ReviewPlanProgress({
  patientId,
  recordId,
  fallback,
}: {
  patientId: string;
  recordId: string;
  /** The plan in words, for a review signed before its actions were tracked. */
  fallback: string;
}) {
  const { accessToken } = useAuth();
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const { data, error } = useRecordData(
    patientId,
    version,
    (token) => getMedicalReviewPlan(token, recordId),
    "Couldn't load how the plan stands.",
  );

  const markDone = async (task: string) => {
    if (!accessToken || busy) return;
    setBusy(task);
    setFailed(null);
    try {
      await completeCareTask(accessToken, task);
      setVersion((v) => v + 1);
    } catch (e) {
      setFailed(errorText(e, "Couldn't mark this done."));
    } finally {
      setBusy(null);
    }
  };

  const words = data && !data.actions.length ? data.note || fallback : data?.note;
  if (data && !data.actions.length && !words) return null;
  return (
    <section>
      <h3 className="text-[13px] font-bold text-ink-900">Plan</h3>
      <ErrorNote>{error ?? failed}</ErrorNote>
      {(error || !data) && fallback && (
        <p className="mt-1 whitespace-pre-wrap text-[13.5px] leading-6">{fallback}</p>
      )}
      {data && data.actions.length > 0 && (
        <ul className="mt-2 divide-y divide-surface-border border border-surface-border">
          {data.actions.map((action) => (
            <li
              key={action.id}
              className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-3 text-[13.5px]"
            >
              <span className="min-w-0 flex-1 break-words text-ink-900">{action.text}</span>
              <span
                className={`text-[12.5px] font-semibold ${action.done ? "text-priority-green" : "text-ink-500"}`}
              >
                {action.status}
                {action.due_at && ` · due ${formatDateTime(action.due_at)}`}
              </span>
              {action.task && (
                <button
                  type="button"
                  disabled={busy !== null}
                  aria-label={`Mark done: ${action.text}`}
                  onClick={() => action.task && void markDone(action.task)}
                  className="text-[12.5px] font-semibold text-brand-green hover:underline disabled:opacity-60"
                >
                  {busy === action.task ? "Saving…" : "Mark done"}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {words && (
        <p className="mt-2 whitespace-pre-wrap break-words text-[13.5px] leading-6 text-ink-900">
          {words}
        </p>
      )}
    </section>
  );
}
