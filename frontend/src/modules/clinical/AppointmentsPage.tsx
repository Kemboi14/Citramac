import { useEffect, useState, type FormEvent } from "react";
import { AppointmentCalendar } from "./AppointmentCalendar";
import { TimePicker } from "../../components/TimePicker";
import { Link, useNavigate } from "react-router-dom";
import { clientRecordPath } from "../care/shared/recordRoutes";
import { useAuth } from "../../auth/useAuth";
import { MetricTile } from "../../components/MetricTile";
import { Pager } from "../../components/Pager";
import { ApiError } from "../../lib/apiClient";
import {
  createAppointment,
  listAppointments,
  updateAppointment,
  type Appointment,
  type AppointmentStatus,
} from "../../lib/appointmentsApi";
import { listPatients, type PatientListRow } from "../../lib/clinicalApi";
import { getMhpTeamRoster, type MhpTeamRosterRow } from "../../lib/mhpExtrasApi";
import { AppointmentMessages } from "../care/shared/AppointmentMessages";
import DateInput from "../../components/DateInput";

// The server pages appointments (REST_FRAMEWORK PAGE_SIZE).
const APPOINTMENTS_PAGE_SIZE = 25;

// Appointment types exactly as the approved mockup lists them
// (docs/15-CLINICAL-WORKSPACE-V3.md §1.13). Stored as Appointment.appointment_type text, as
// before. Administrative, not a clinical code; moves to a served ValueSet with the rest (doc C2).
const APPOINTMENT_TYPES = [
  "Psychiatry review",
  "Individual psychotherapy",
  "Family psychotherapy",
  "Group psychotherapy",
  "Medication review",
  "Outpatient follow-up",
];

const STATUS_LABEL: Record<AppointmentStatus, string> = {
  SCHEDULED: "Confirmed",
  CHECKED_IN: "Checked in",
  COMPLETED: "Completed",
  CANCELLED: "Cancelled",
  NO_SHOW: "No show",
};

const STATUS_TINT: Record<AppointmentStatus, string> = {
  SCHEDULED: "bg-brand-green-tint text-brand-green",
  CHECKED_IN: "bg-brand-green-tint text-brand-green-dark",
  COMPLETED: "bg-surface-bg text-ink-700",
  CANCELLED: "bg-status-red-tint text-status-red",
  NO_SHOW: "bg-status-red-tint text-status-red",
};

const FIELD_CLASS =
  "w-full rounded-lg border border-surface-border bg-surface-bg px-2.5 py-2 text-[13px] text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green focus:bg-surface-card";
const LABEL_CLASS =
  "flex flex-col gap-1 text-[11px] font-semibold uppercase tracking-wide text-ink-500";
const CARD = "rounded-lg border border-surface-border bg-surface-card shadow-sm";
const CARD_HEADER =
  "border-b border-surface-border px-[18px] py-3.5 text-[13px] font-bold text-ink-900";
const GHOST_SM =
  "rounded-[9px] border border-surface-border bg-surface-card px-2.5 py-1 text-[11px] font-semibold transition-colors duration-150 hover:bg-surface-bg";

/** Minutes from one "HH:MM" time to another on the same day. */
function minutesBetween(start: string, end: string) {
  const toMinutes = (value: string) => {
    const [hours, minutes] = value.split(":").map(Number);
    return hours * 60 + minutes;
  };
  return toMinutes(end) - toMinutes(start);
}

function localDateIso(date: Date) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function fullName(row: { first_name: string; last_name: string; email?: string }) {
  return `${row.first_name} ${row.last_name}`.trim() || row.email || "Unnamed";
}

/**
 * Appointments — docs/15-CLINICAL-WORKSPACE-V3.md §1.13. Lists today onward.
 *
 * Two deliberate departures from the mockup, both to keep real data honest:
 * - Client is a registry search, not a drop-down of every client. The registry is paginated
 *   and can hold thousands of records.
 * - Provider is picked from the care-team roster, because Appointment.provider is a user
 *   account, not a typed name.
 *
 * Check in and Cancel stay as row actions. They were live on the previous screen, and
 * removing them would take away a working step.
 */
export function AppointmentsPage() {
  const { accessToken } = useAuth();
  const navigate = useNavigate();
  const today = localDateIso(new Date());

  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [count, setCount] = useState(0);
  const [roster, setRoster] = useState<MhpTeamRosterRow[]>([]);

  const [clientQuery, setClientQuery] = useState("");
  const [clientResults, setClientResults] = useState<PatientListRow[]>([]);
  const [client, setClient] = useState<PatientListRow | null>(null);
  const [date, setDate] = useState(today);
  const [time, setTime] = useState("");
  const [endTime, setEndTime] = useState("");
  const [location, setLocation] = useState("");
  const [appointmentType, setAppointmentType] = useState("");
  const [provider, setProvider] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // Bumped after every booking or status change, so the calendar re-reads its month.
  const [calendarVersion, setCalendarVersion] = useState(0);

  const refresh = () => {
    if (!accessToken) return;
    listAppointments(accessToken, { from: today, page })
      .then((data) => {
        setAppointments(data.results);
        setCount(data.count);
        setLoadError(null);
      })
      .catch((err) =>
        setLoadError(err instanceof ApiError ? err.message : "Couldn't load appointments."),
      )
      .finally(() => setIsLoading(false));
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps -- `refresh` only depends on accessToken/today/page.
  useEffect(refresh, [accessToken, page]);

  useEffect(() => {
    if (!accessToken) return;
    getMhpTeamRoster(accessToken)
      .then(setRoster)
      .catch(() => setRoster([]));
  }, [accessToken]);

  useEffect(() => {
    const query = clientQuery.trim();
    if (!accessToken || client || query.length < 2) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      listPatients(accessToken, { q: query })
        .then((data) => !cancelled && setClientResults(data.results.slice(0, 6)))
        .catch(() => !cancelled && setClientResults([]));
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [accessToken, clientQuery, client]);

  // Stale results are hidden rather than cleared in the effect above.
  const shownClientResults = client || clientQuery.trim().length < 2 ? [] : clientResults;

  const sorted = [...appointments].sort((a, b) => a.scheduled_for.localeCompare(b.scheduled_for));
  const scheduled = sorted.filter((a) => a.status !== "CANCELLED");
  const todayCount = scheduled.filter(
    (a) => localDateIso(new Date(a.scheduled_for)) === today,
  ).length;
  const clientsScheduled = new Set(scheduled.map((a) => a.patient)).size;

  const query = search.trim().toLowerCase();
  const visible = sorted.filter(
    (a) =>
      !query ||
      [a.patient_name, a.appointment_type, a.provider_name, STATUS_LABEL[a.status]]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );

  const setStatus = async (appointment: Appointment, status: AppointmentStatus) => {
    if (!accessToken) return;
    try {
      await updateAppointment(accessToken, appointment.id, { status });
      refresh();
      setCalendarVersion((v) => v + 1);
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : "Couldn't update the appointment.");
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!accessToken) return;
    if (!client) {
      setFormError("Select a client from the search results.");
      return;
    }
    const durationMinutes = endTime ? minutesBetween(time, endTime) : null;
    if (durationMinutes !== null && durationMinutes <= 0) {
      setFormError("End time must be after the start time.");
      return;
    }
    setIsSaving(true);
    setFormError(null);
    try {
      await createAppointment(accessToken, {
        patient: client.id,
        scheduled_for: new Date(`${date}T${time}`).toISOString(),
        appointment_type: appointmentType,
        provider: provider || null,
        location: location.trim(),
        ...(durationMinutes !== null && { duration_minutes: durationMinutes }),
      });
      setClient(null);
      setClientQuery("");
      setTime("");
      setEndTime("");
      setLocation("");
      setAppointmentType("");
      setProvider("");
      refresh();
      setCalendarVersion((v) => v + 1);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Couldn't add the appointment.");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex animate-fade-in flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-semibold text-ink-900">Appointments</h1>
          <p className="mt-0.5 text-[12.5px] text-ink-500">
            Review upcoming visits and schedule client appointments
          </p>
        </div>
        <button
          type="button"
          onClick={() => navigate("/clinical/caseload")}
          className="rounded-[9px] border border-surface-border bg-surface-card px-4 py-2 text-[13px] font-semibold text-ink-900 transition-colors duration-150 hover:bg-surface-bg"
        >
          My Caseload
        </button>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <MetricTile value={scheduled.length} label="Scheduled Appointments" />
        <MetricTile value={todayCount} label="Today" />
        <MetricTile value={clientsScheduled} label="Clients Scheduled" />
      </div>

      <AppointmentCalendar
        accessToken={accessToken}
        version={calendarVersion}
        statusLabel={(a) => STATUS_LABEL[a.status]}
        onBook={(day) => {
          setDate(day);
          document
            .getElementById("schedule-appointment")
            ?.scrollIntoView({ behavior: "smooth", block: "start" });
        }}
      />

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
        <section className={CARD}>
          <div className={`${CARD_HEADER} flex flex-wrap items-center justify-between gap-2`}>
            <span>Upcoming Schedule</span>
            <Pager
              page={page}
              pageSize={APPOINTMENTS_PAGE_SIZE}
              total={count}
              shown={appointments.length}
              disabled={isLoading}
              onPage={(next) => {
                setIsLoading(true);
                setPage(next);
              }}
            />
          </div>
          <div className="p-[18px]">
            <label className={LABEL_CLASS}>
              Search appointments
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search client, type, provider, or status..."
                className={FIELD_CLASS}
              />
            </label>
          </div>
          {loadError && (
            <p className="mx-[18px] mb-4 rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
              {loadError}
            </p>
          )}
          {isLoading ? (
            <p className="px-[18px] pb-5 text-center text-[13px] text-ink-500">Loading…</p>
          ) : visible.length === 0 ? (
            <p className="px-[18px] pb-6 text-center text-[13px] text-ink-500">
              {sorted.length === 0
                ? "No upcoming appointments."
                : "No appointments match this search."}
            </p>
          ) : (
            <ul className="border-t border-surface-border">
              {visible.map((a) => {
                const when = new Date(a.scheduled_for);
                return (
                  <li
                    key={a.id}
                    className="flex gap-3.5 border-b border-surface-border px-[18px] py-3.5 last:border-b-0 hover:bg-surface-bg"
                  >
                    <div className="flex w-14 flex-shrink-0 flex-col items-center rounded-lg bg-brand-green-tint py-1.5 text-brand-green-dark">
                      <span className="text-[10.5px] font-semibold uppercase">
                        {when.toLocaleDateString(undefined, { month: "short" })}
                      </span>
                      <span className="font-display text-lg font-bold leading-tight">
                        {when.getDate()}
                      </span>
                      <span className="text-[10.5px] font-medium">
                        {when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                      </span>
                    </div>
                    <div className="flex min-w-0 flex-1 flex-col gap-1">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0">
                          <Link
                            to={a.link || clientRecordPath(a.patient, "snapshot")}
                            aria-label={`Open ${a.appointment_type || "the appointment"} for ${a.patient_name}`}
                            className="text-[13.5px] font-semibold text-ink-900 hover:text-brand-green hover:underline"
                          >
                            {a.patient_name}
                          </Link>
                          <div className="text-[12px] text-ink-500">
                            {a.appointment_type || "Appointment"} ·{" "}
                            {a.provider_name || "No clinician assigned"}
                          </div>
                        </div>
                        <span
                          className={`whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-medium ${STATUS_TINT[a.status]}`}
                        >
                          {STATUS_LABEL[a.status]}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <AppointmentMessages messages={a.messages ?? []} />
                        {a.status === "SCHEDULED" && (
                          <div className="ml-auto flex gap-1.5">
                            <button
                              type="button"
                              className={`${GHOST_SM} text-ink-900`}
                              onClick={() => setStatus(a, "CHECKED_IN")}
                            >
                              Check in
                            </button>
                            <button
                              type="button"
                              className={`${GHOST_SM} text-status-red`}
                              onClick={() => {
                                if (
                                  window.confirm(
                                    `Cancel ${a.patient_name}'s appointment on ${when.toLocaleString()}?`,
                                  )
                                )
                                  setStatus(a, "CANCELLED");
                              }}
                            >
                              Cancel
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section id="schedule-appointment" className={`${CARD} scroll-mt-24`}>
          <div className={CARD_HEADER}>Schedule an Appointment</div>
          <form onSubmit={submit} className="flex flex-col gap-3 p-[18px]">
            <div className="relative">
              <label className={LABEL_CLASS}>
                Client
                <input
                  type="search"
                  value={
                    client
                      ? `${fullName(client)} · ${client.citramac_number || client.uhid_number}`
                      : clientQuery
                  }
                  onChange={(e) => {
                    setClient(null);
                    setClientQuery(e.target.value);
                  }}
                  placeholder="Search by name, UHID or CITRAMAC ID"
                  autoComplete="off"
                  required
                  className={FIELD_CLASS}
                />
              </label>
              {shownClientResults.length > 0 && (
                <div className="absolute left-0 right-0 z-10 mt-1 overflow-hidden rounded-lg border border-surface-border bg-surface-card shadow-md">
                  {shownClientResults.map((row) => (
                    <button
                      key={row.id}
                      type="button"
                      onClick={() => {
                        setClient(row);
                        setClientResults([]);
                      }}
                      className="block w-full border-b border-surface-border px-3 py-2 text-left text-[12.5px] text-ink-900 last:border-b-0 hover:bg-surface-bg"
                    >
                      <strong>{fullName(row)}</strong>
                      <span className="ml-2 text-[11px] text-ink-500">
                        {row.citramac_number || row.uhid_number}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className={LABEL_CLASS}>
                Date
                <DateInput
                  min={today}
                  value={date}
                  onChange={(e) => setDate(e.target.value)}
                  required
                  className={FIELD_CLASS}
                />
              </label>
              <div className={LABEL_CLASS}>
                Time
                <TimePicker
                  value={time}
                  onChange={setTime}
                  required
                  aria-label="Time"
                  className={FIELD_CLASS}
                />
              </div>
            </div>
            <label className={LABEL_CLASS}>
              Appointment type
              <select
                value={appointmentType}
                onChange={(e) => setAppointmentType(e.target.value)}
                required
                className={FIELD_CLASS}
              >
                <option value="">Select appointment type</option>
                {APPOINTMENT_TYPES.map((type) => (
                  <option key={type}>{type}</option>
                ))}
              </select>
            </label>
            <label className={LABEL_CLASS}>
              Provider
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className={FIELD_CLASS}
              >
                <option value="">Select clinician or therapist</option>
                {roster.map((member) => (
                  <option key={member.user_id} value={member.user_id}>
                    {fullName(member)}
                  </option>
                ))}
              </select>
            </label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className={LABEL_CLASS}>
                End time
                <TimePicker
                  value={endTime}
                  onChange={setEndTime}
                  aria-label="End time"
                  placeholder="Optional"
                  className={FIELD_CLASS}
                />
              </div>
              <label className={LABEL_CLASS}>
                Location
                <input
                  type="text"
                  value={location}
                  onChange={(e) => setLocation(e.target.value)}
                  placeholder="Room or setting"
                  maxLength={150}
                  className={FIELD_CLASS}
                />
              </label>
            </div>
            {formError && (
              <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
                {formError}
              </p>
            )}
            <div>
              <button
                type="submit"
                disabled={isSaving}
                className="rounded-[9px] bg-brand-green px-4 py-2 text-[13px] font-semibold text-on-primary transition-colors duration-150 hover:bg-brand-green-dark disabled:opacity-60"
              >
                {isSaving ? "Adding…" : "Add Appointment"}
              </button>
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}
