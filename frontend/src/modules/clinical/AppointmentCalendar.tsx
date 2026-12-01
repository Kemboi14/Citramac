import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Link } from "react-router-dom";
import { ApiError } from "../../lib/apiClient";
import { listAppointments, type Appointment } from "../../lib/appointmentsApi";
import { clientRecordPath } from "../care/shared/recordRoutes";

const WEEKDAYS = ["S", "M", "T", "W", "T", "F", "S"];
/** A month's appointments are read a page at a time; this bounds a very busy month. */
const MAX_PAGES = 20;

/** yyyy-mm-dd in the viewer's own timezone (never shifted through UTC). */
export function dayKey(date: Date) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** The 6 × 7 grid of days shown for a month, starting on Sunday. */
function monthGrid(year: number, month: number) {
  const first = new Date(year, month, 1);
  const start = new Date(year, month, 1 - first.getDay());
  return Array.from(
    { length: 42 },
    (_, i) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + i),
  );
}

async function loadRange(accessToken: string, from: string, to: string) {
  const all: Appointment[] = [];
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const data = await listAppointments(accessToken, { from, to, page });
    all.push(...data.results);
    if (!data.next) break;
  }
  return all;
}

/**
 * A month calendar of appointments: the month on the left (today circled, a
 * dot under each day with appointments), and the chosen day on the right
 * with its appointments in time order. Read-only, from the same appointments
 * endpoint (and the same access rules) as the list below it. `onBook` fills
 * the booking form's date; `version` changes after a booking or status change
 * so the month is read again.
 */
export function AppointmentCalendar({
  accessToken,
  version,
  onBook,
  statusLabel,
}: {
  accessToken: string | null;
  version: number;
  onBook: (date: string) => void;
  statusLabel: (a: Appointment) => string;
}) {
  const now = new Date();
  const [cursor, setCursor] = useState({ year: now.getFullYear(), month: now.getMonth() });
  const [selected, setSelected] = useState(dayKey(now));
  const [byDay, setByDay] = useState<Map<string, Appointment[]> | null>(null);
  const [error, setError] = useState<string | null>(null);

  const days = monthGrid(cursor.year, cursor.month);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    const grid = monthGrid(cursor.year, cursor.month);
    loadRange(accessToken, dayKey(grid[0]), dayKey(grid[grid.length - 1]))
      .then((rows) => {
        if (cancelled) return;
        const map = new Map<string, Appointment[]>();
        for (const a of rows) {
          if (a.status === "CANCELLED") continue;
          const key = dayKey(new Date(a.scheduled_for));
          map.set(key, [...(map.get(key) ?? []), a]);
        }
        for (const list of map.values())
          list.sort((x, y) => x.scheduled_for.localeCompare(y.scheduled_for));
        setByDay(map);
        setError(null);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof ApiError ? e.message : "Couldn't load the calendar.");
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, cursor.year, cursor.month, version]);

  const move = (delta: number) => {
    setByDay(null);
    setCursor((c) => {
      const d = new Date(c.year, c.month + delta, 1);
      return { year: d.getFullYear(), month: d.getMonth() };
    });
  };

  const todayKey = dayKey(now);
  const selectedDate = new Date(`${selected}T00:00:00`);
  const dayAppointments = byDay?.get(selected) ?? [];
  const monthLabel = new Date(cursor.year, cursor.month, 1).toLocaleDateString(undefined, {
    month: "long",
    year: "numeric",
  });

  return (
    <section
      aria-label="Appointment calendar"
      className="grid grid-cols-1 overflow-hidden rounded-lg border border-surface-border bg-surface-card shadow-sm md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
    >
      <div className="border-b border-surface-border p-[18px] md:border-b-0 md:border-r">
        <div className="mb-3 flex items-center justify-between">
          <button
            type="button"
            onClick={() => move(-1)}
            aria-label="Previous month"
            className="rounded-md p-1.5 text-ink-700 hover:bg-surface-bg"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h2 className="text-[14px] font-semibold text-ink-900" aria-live="polite">
            {monthLabel}
          </h2>
          <button
            type="button"
            onClick={() => move(1)}
            aria-label="Next month"
            className="rounded-md p-1.5 text-ink-700 hover:bg-surface-bg"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
        <div className="grid grid-cols-7 gap-y-1 text-center" role="grid" aria-label={monthLabel}>
          {WEEKDAYS.map((d, i) => (
            <div key={i} className="pb-1 text-[11px] font-semibold text-ink-500" aria-hidden>
              {d}
            </div>
          ))}
          {days.map((d) => {
            const key = dayKey(d);
            const inMonth = d.getMonth() === cursor.month;
            const count = byDay?.get(key)?.length ?? 0;
            const isToday = key === todayKey;
            const isSelected = key === selected;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setSelected(key)}
                aria-pressed={isSelected}
                aria-label={`${d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}${isToday ? ", today" : ""}: ${count} appointment${count === 1 ? "" : "s"}`}
                className="flex flex-col items-center gap-0.5 py-0.5"
              >
                <span
                  className={`flex h-9 w-9 items-center justify-center rounded-full text-[13px] transition-colors ${
                    isSelected
                      ? "bg-brand-green font-semibold text-on-primary"
                      : isToday
                        ? "font-semibold text-brand-green ring-2 ring-brand-green"
                        : inMonth
                          ? "text-ink-900 hover:bg-surface-bg"
                          : "text-ink-400 hover:bg-surface-bg"
                  }`}
                >
                  {String(d.getDate()).padStart(2, "0")}
                </span>
                <span
                  aria-hidden
                  className={`h-1.5 w-1.5 rounded-full ${count > 0 ? "bg-brand-green" : "bg-transparent"}`}
                />
              </button>
            );
          })}
        </div>
        {error && (
          <p role="alert" className="mt-2 text-[12px] text-status-red">
            {error}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-3 p-[18px]">
        <div>
          <div className="text-[12.5px] font-medium text-ink-500">
            {selectedDate.toLocaleDateString(undefined, { weekday: "long" })}
            {selected === todayKey ? " · Today" : ""}
          </div>
          <div className="font-display text-xl font-semibold text-ink-900">
            {selectedDate.toLocaleDateString(undefined, {
              day: "numeric",
              month: "long",
              year: "numeric",
            })}
          </div>
        </div>

        <div className="flex-1 rounded-lg bg-surface-bg p-3">
          <div className="mb-2 text-[12px] font-semibold text-ink-700">
            {byDay === null
              ? "Loading…"
              : `${dayAppointments.length} appointment${dayAppointments.length === 1 ? "" : "s"}`}
          </div>
          {byDay !== null && dayAppointments.length === 0 ? (
            <p className="text-[13px] italic text-ink-500">No appointments</p>
          ) : (
            <ul className="flex max-h-72 flex-col gap-1.5 overflow-y-auto">
              {dayAppointments.map((a) => (
                <li
                  key={a.id}
                  className="flex items-start gap-3 rounded-md bg-surface-card px-3 py-2 text-[13px]"
                >
                  <span className="w-12 flex-shrink-0 font-semibold text-ink-900">
                    {new Date(a.scheduled_for).toLocaleTimeString(undefined, {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <Link
                      to={a.link || clientRecordPath(a.patient, "snapshot")}
                      aria-label={`Open ${a.appointment_type || "the appointment"} for ${a.patient_name}`}
                      className="truncate font-semibold text-ink-900 hover:text-brand-green hover:underline"
                    >
                      {a.patient_name}
                    </Link>
                    <span className="truncate text-[11.5px] text-ink-500">
                      {[a.appointment_type, a.provider_name].filter(Boolean).join(" · ")}
                    </span>
                  </span>
                  <span className="flex-shrink-0 text-[11.5px] text-ink-500">{statusLabel(a)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <button
          type="button"
          onClick={() => onBook(selected)}
          disabled={selected < todayKey}
          className="rounded-lg bg-brand-green px-4 py-2 text-[13px] font-semibold text-on-primary transition-colors hover:bg-brand-green-dark disabled:cursor-not-allowed disabled:opacity-50"
        >
          Book on this day
        </button>
      </div>
    </section>
  );
}
