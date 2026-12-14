import { formatDate, formatEndTime, formatTime } from "../../shared/format";

const NOT_RECORDED = "Not recorded";

/** A psychotherapy session's own when and focus, as every session view shows
 * them: date, start, end (start + duration), objective and goals. */
export function sessionFacts(session: {
  session_date: string;
  duration_minutes?: number | null;
  session_objective?: string;
  primary_goal?: string;
}) {
  return [
    { label: "Session date", value: formatDate(session.session_date) },
    { label: "Start time", value: formatTime(session.session_date) },
    { label: "End time", value: formatEndTime(session.session_date, session.duration_minutes) },
    { label: "Session objective", value: session.session_objective?.trim() || NOT_RECORDED },
    { label: "Goals", value: session.primary_goal?.trim() || NOT_RECORDED },
  ];
}
