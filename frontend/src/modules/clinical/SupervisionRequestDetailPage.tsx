import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { ApiError } from "../../lib/apiClient";
import {
  completeSupervisionRequest,
  getSupervisionRequest,
  scheduleSupervisionRequest,
  type SupervisionRequest,
} from "../../lib/mhpExtrasApi";
import { Breadcrumbs } from "../care/shared/Breadcrumbs";
import { formatDate, formatDateTime } from "../care/shared/format";
import { PageHeader } from "../care/shared/ui";
import DateInput from "../../components/DateInput";
import {
  getPsyConfig,
  getPsyNote,
  type PsyConfig,
  type PsyNote,
} from "../../lib/psychotherapyNoteApi";
import { noteSections } from "../care/record/modules/psychotherapy/helpers";
import { NoteText } from "../care/record/modules/psychotherapy/NotePanel";

const FIELD_CLASS =
  "rounded-sm border border-surface-border bg-surface-card px-3 py-2 text-sm text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green";
const LABEL_CLASS = "flex flex-col gap-1.5 text-sm font-medium text-ink-700";
const BUTTON_CLASS =
  "rounded-md bg-brand-green px-4 py-2 text-sm font-semibold text-on-primary shadow-sm hover:bg-brand-green-dark active:scale-[0.98] disabled:opacity-60 disabled:active:scale-100 transition-all duration-150";

const STATUS_TINT: Record<SupervisionRequest["status"], string> = {
  OPEN: "bg-status-amber-tint text-status-amber",
  SCHEDULED: "bg-brand-green-tint text-brand-green-dark",
  COMPLETED: "bg-surface-border text-ink-500",
};
const STATUS_LABEL: Record<SupervisionRequest["status"], string> = {
  OPEN: "Open",
  SCHEDULED: "Scheduled",
  COMPLETED: "Completed",
};

function isSelfAssessmentTopic(topic: string) {
  return topic.startsWith("Therapist self-assessment");
}

function pad(value: number) {
  return String(value).padStart(2, "0");
}

function dateInputValue(date: Date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function timeInputValue(date: Date) {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function nextFreeSlot() {
  const slot = new Date();
  slot.setHours(slot.getHours() + 1, 0, 0, 0);
  return slot;
}

type SupervisionRequestLoad = {
  key: string;
  request?: SupervisionRequest;
  error?: string;
};

function StatusPill({ status }: { status: SupervisionRequest["status"] }) {
  return (
    <span
      className={`inline-flex rounded-sm px-2 py-0.5 text-[11px] font-semibold ${STATUS_TINT[status]}`}
    >
      {STATUS_LABEL[status]}
    </span>
  );
}

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-ink-500">{label}</dt>
      <dd className="mt-0.5 text-sm text-ink-900">{children}</dd>
    </div>
  );
}

export function SupervisionRequestDetailPage() {
  const { accessToken } = useAuth();
  const { id } = useParams<{ id: string }>();

  const [requestLoad, setRequestLoad] = useState<SupervisionRequestLoad | null>(null);
  const [actionError, setActionError] = useState<{ key: string; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [scheduleDate, setScheduleDate] = useState("");
  const [scheduleTime, setScheduleTime] = useState("");
  const [completionNotes, setCompletionNotes] = useState("");

  const requestKey = JSON.stringify([id ?? null, accessToken ?? null]);
  const currentLoad = requestLoad?.key === requestKey ? requestLoad : null;
  const request = currentLoad?.request ?? null;
  const loading = Boolean(id) && !currentLoad;
  const error =
    currentLoad?.error ?? (actionError?.key === requestKey ? actionError.message : null);
  const setError = (message: string | null) =>
    setActionError(message ? { key: requestKey, message } : null);

  useEffect(() => {
    if (!accessToken || !id) return;
    let active = true;
    getSupervisionRequest(accessToken, id)
      .then((data) => {
        if (!active) return;
        setRequestLoad({ key: requestKey, request: data });
        setActionError(null);
        const slot = data.scheduled_for ? new Date(data.scheduled_for) : nextFreeSlot();
        setScheduleDate(dateInputValue(slot));
        setScheduleTime(timeInputValue(slot));
      })
      .catch((err: unknown) => {
        if (!active) return;
        setRequestLoad({
          key: requestKey,
          error: err instanceof ApiError ? err.message : "Couldn't load this supervision request.",
        });
      });
    return () => {
      active = false;
    };
  }, [accessToken, id, requestKey]);

  const schedule = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!accessToken || !request || !scheduleDate || !scheduleTime) return;
    const slot = new Date(`${scheduleDate}T${scheduleTime}`);
    if (Number.isNaN(slot.getTime())) {
      setError("Choose a valid date and time for the session.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const updated = await scheduleSupervisionRequest(accessToken, request.id, slot.toISOString());
      setRequestLoad({ key: requestKey, request: updated });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't schedule the session.");
    } finally {
      setBusy(false);
    }
  };

  const complete = async () => {
    if (!accessToken || !request) return;
    setError(null);
    setBusy(true);
    try {
      const updated = await completeSupervisionRequest(accessToken, request.id, completionNotes);
      setRequestLoad({ key: requestKey, request: updated });
      setCompletionNotes("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't complete the request.");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col gap-6">
        <Breadcrumbs
          items={[
            { label: "Clinical" },
            { label: "Supervision requests", to: "/clinical/mhp/supervision" },
            { label: "Loading…" },
          ]}
        />
        <p className="text-sm text-ink-500">Loading supervision request…</p>
      </div>
    );
  }

  if (error || !request) {
    return (
      <div className="flex flex-col gap-6">
        <Breadcrumbs
          items={[
            { label: "Clinical" },
            { label: "Supervision requests", to: "/clinical/mhp/supervision" },
            { label: "Not found" },
          ]}
        />
        <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
          {error || "This supervision request could not be found."}
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <Breadcrumbs
        items={[
          { label: "Clinical" },
          { label: "Supervision requests", to: "/clinical/mhp/supervision" },
          { label: request.patient_name || "Supervision request" },
        ]}
      />

      <PageHeader
        title={request.patient_name || "Supervision request"}
        subtitle={`Requested by ${request.requested_by_name || "Unknown clinician"} · ${formatDateTime(request.requested_at)}`}
        actions={<StatusPill status={request.status} />}
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2 flex flex-col gap-6">
          <section className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
            <h2 className="mb-4 font-display text-base font-semibold text-ink-900">Details</h2>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
              <DetailRow label="Client">{request.patient_name || "Unknown client"}</DetailRow>
              <DetailRow label="Requested by">
                {request.requested_by_name || "Unknown clinician"}
              </DetailRow>
              <DetailRow label="Supervisor">{request.supervisor_name || "Not yet taken"}</DetailRow>
              <DetailRow label="Status">{STATUS_LABEL[request.status]}</DetailRow>
              <DetailRow label="Requested">{formatDateTime(request.requested_at)}</DetailRow>
              {request.scheduled_for && (
                <DetailRow label="Scheduled for">{formatDateTime(request.scheduled_for)}</DetailRow>
              )}
              {request.completed_at && (
                <DetailRow label="Completed">{formatDateTime(request.completed_at)}</DetailRow>
              )}
            </dl>
          </section>

          {request.topic.trim() && !isSelfAssessmentTopic(request.topic) && (
            <section className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
              <h2 className="mb-3 font-display text-base font-semibold text-ink-900">Topic</h2>
              <p className="text-sm text-ink-900">{request.topic}</p>
            </section>
          )}

          {request.psychotherapy_note && (
            <SessionNoteCard noteId={request.psychotherapy_note} canRead={request.can_read_note} />
          )}

          {request.notes.trim() && (
            <section className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
              <h2 className="mb-3 font-display text-base font-semibold text-ink-900">
                Self-assessment and reflection
              </h2>
              <p className="whitespace-pre-wrap text-sm leading-6 text-ink-700">{request.notes}</p>
            </section>
          )}
        </div>

        <aside className="flex flex-col gap-4">
          {error && (
            <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
              {error}
            </p>
          )}

          {request.status === "OPEN" && (
            <section className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
              <h2 className="mb-3 font-display text-base font-semibold text-ink-900">
                Schedule the session
              </h2>
              <p className="mb-4 text-xs text-ink-500">
                You will be recorded as the supervisor for this request.
              </p>
              <form onSubmit={schedule} className="flex flex-col gap-3">
                <label className={LABEL_CLASS}>
                  Date
                  <DateInput
                    className={FIELD_CLASS}
                    value={scheduleDate}
                    onChange={(event) => setScheduleDate(event.target.value)}
                    required
                  />
                </label>
                <label className={LABEL_CLASS}>
                  Time
                  <input
                    type="time"
                    className={FIELD_CLASS}
                    value={scheduleTime}
                    onChange={(event) => setScheduleTime(event.target.value)}
                    required
                  />
                </label>
                <button
                  type="submit"
                  disabled={busy || !scheduleDate || !scheduleTime}
                  className={BUTTON_CLASS}
                >
                  Schedule session
                </button>
              </form>
            </section>
          )}

          {request.status === "SCHEDULED" && (
            <section className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
              <h2 className="mb-3 font-display text-base font-semibold text-ink-900">
                Complete the request
              </h2>
              <label className={LABEL_CLASS}>
                Completion notes (optional)
                <textarea
                  spellCheck
                  autoCorrect="on"
                  rows={4}
                  className={FIELD_CLASS}
                  value={completionNotes}
                  onChange={(event) => setCompletionNotes(event.target.value)}
                  placeholder="What was agreed, and what happens next?"
                />
              </label>
              <button
                type="button"
                onClick={complete}
                disabled={busy}
                className={`${BUTTON_CLASS} mt-3 w-full`}
              >
                Mark complete
              </button>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

/**
 * The session note the request came from, read through the note's own
 * endpoint: it checks that the reader is the note's author or on the client's
 * care team, and audits the read. Anyone else sees that it is withheld.
 */
function SessionNoteCard({ noteId, canRead }: { noteId: string; canRead?: boolean }) {
  const { accessToken } = useAuth();
  const [loaded, setLoaded] = useState<{ id: string; note: PsyNote; config: PsyConfig } | null>(
    null,
  );
  const [failed, setFailed] = useState<{ id: string; message: string } | null>(null);

  useEffect(() => {
    if (!accessToken || !canRead) return;
    let active = true;
    Promise.all([getPsyNote(accessToken, noteId), getPsyConfig(accessToken)])
      .then(([note, config]) => {
        if (active) setLoaded({ id: noteId, note, config });
      })
      .catch((err: unknown) => {
        if (active)
          setFailed({
            id: noteId,
            message: err instanceof ApiError ? err.message : "Couldn't load the session note.",
          });
      });
    return () => {
      active = false;
    };
  }, [accessToken, noteId, canRead]);

  const note = loaded?.id === noteId ? loaded.note : null;
  const config = loaded?.id === noteId ? loaded.config : null;
  const error = failed?.id === noteId ? failed.message : null;
  const sessionType = note?.session.session_type ?? "INDIVIDUAL";

  return (
    <section className="rounded-lg border border-surface-border bg-surface-card shadow-sm">
      <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-surface-border px-6 py-4">
        <h2 className="font-display text-base font-semibold text-ink-900">Session note</h2>
        {note && (
          <span className="text-xs text-ink-500">
            {sessionType === "FAMILY" ? "Family" : "Individual"} psychotherapy ·{" "}
            {formatDate(note.session.session_date)} ·{" "}
            {note.status === "SIGNED" ? "Signed" : "Draft"}
          </span>
        )}
      </header>
      <div className="px-6 py-4 text-[13px] leading-[1.5]">
        {!canRead ? (
          <p className="text-ink-500">
            Withheld. Psychotherapy notes are open to the treating clinician and the client’s care
            team.
          </p>
        ) : error ? (
          <p role="alert" className="text-status-red">
            {error}
          </p>
        ) : !note || !config ? (
          <p role="status" className="text-ink-500">
            Loading the session note…
          </p>
        ) : (
          <div className="flex flex-col">
            {noteSections(config, sessionType).map((section, index) => {
              const text = note.sections[section.key]?.trim() ?? "";
              return (
                <section
                  key={section.key}
                  className={`flex flex-col gap-1 py-3 ${index ? "border-t border-surface-border" : "pt-0"}`}
                >
                  <h3 className="text-[11px] font-semibold uppercase tracking-[.06em] text-ink-500">
                    {section.title}
                  </h3>
                  {text ? (
                    <NoteText text={text} />
                  ) : (
                    <p className="text-ink-400">Not documented this session.</p>
                  )}
                </section>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
