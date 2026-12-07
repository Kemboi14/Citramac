const pad = (n: number) => String(n).padStart(2, "0");

/** Today as YYYY-MM-DD in the browser's local time (not UTC). */
export function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** A date as the value of a datetime-local input, in local time. */
export function toLocalInput(d: Date) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** The first day (YYYY-MM-DD) of a YYYY-MM month input's value. */
export function monthStart(month: string) {
  return month ? `${month}-01` : "";
}

/** The last day (YYYY-MM-DD) of a YYYY-MM month input's value. */
export function monthEnd(month: string) {
  if (!month) return "";
  const [y, m] = month.split("-").map(Number);
  return `${month}-${pad(new Date(y, m, 0).getDate())}`;
}
