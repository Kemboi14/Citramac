import { Check, CircleDot } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../../../auth/useAuth";
import {
  agreeConfidentiality,
  getTherapy,
  setPlannedSessions,
  startTherapy,
  type TherapyState,
} from "../../../../lib/carePathwayApi";
import {
  listPsyNotes,
  savePsyNote,
  type PsyNoteSummary,
} from "../../../../lib/psychotherapyNoteApi";
import { PsySessionSummary } from "./PsySessionSummary";
import { FamilyAttendancePicker, attendanceReady } from "./FamilyAttendance";
import type { FamilyAttendance } from "../../../../lib/psychotherapyNoteApi";
import { psychotherapyNotePath } from "../../shared/recordRoutes";
import { errorText } from "../../triage/helpers";
import { BTN, BTN_GHOST, BTN_SM, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { PsychotherapyWorkspace } from "../modules/psychotherapy/Workspace";
import { PsychotherapyPlanCard } from "../modules/psychotherapy/NotePanel";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { useModule } from "../modules/useModule";
import { formatDateTime } from "../../shared/format";
import type { PsychotherapyKind } from "../../shared/recordRoutes";

const COPY: Record<
  PsychotherapyKind,
  { type: "INDIVIDUAL" | "FAMILY"; label: string; prepare: string; start: string }
> = {
  individual: {
    type: "INDIVIDUAL",
    label: "Individual psychotherapy",
    prepare: "Set the focus for the session before opening the clinical note.",
    start: "Start session",
  },
  family: {
    type: "FAMILY",
    label: "Family psychotherapy",
    prepare:
      "Set the focus for this session. The clinical note will be recorded only in this client’s record.",
    start: "Start family session",
  },
};

/** The session page body for one client (routed, client banner above it):
 * episode → prepare → the guided session note.
 *
 * A session note belongs to a therapy episode whose limits of confidentiality
 * are agreed, so until one exists the episode is set up here first. The session
 * type is fixed by the menu the page was opened from (`kind`) — an individual
 * session can't turn into a family one on the way. Signing the note records the
 * delivery; nothing is entered twice. */
export function PsychotherapyRecord({
  patientId,
  kind,
  initialEpisodeId,
  onClose,
}: {
  patientId: string;
  kind: PsychotherapyKind;
  initialEpisodeId?: string;
  onClose: () => void;
}) {
  const copy = kind === "family" ? COPY.family : COPY.individual;
  const { accessToken } = useAuth();
  const navigate = useNavigate();
  // Where the page was opened from (client record or list) travels with every
  // move between Prepare session and an open note; `panel` says where to land.
  const location = useLocation();
  const routeState = (location.state ?? null) as {
    from?: string;
    panel?: "start" | "sessions";
  } | null;
  const carry = routeState?.from ? { from: routeState.from } : undefined;
  const { data, error, act } = useModule<TherapyState>(patientId, getTherapy);
  // Only courses of this kind: a family session never counts against an
  // individual course, nor the reverse.
  const courseType = kind === "family" ? "FAMILY" : "INDIVIDUAL";
  const courses = (data?.results ?? []).filter((e) => e.modality === courseType);
  const ready = courses.filter((e) => !e.ended && e.confidentiality_agreed);
  const [chosen, setChosen] = useState<string | null>(initialEpisodeId ?? null);
  const [launched, setLaunched] = useState(false);
  // Family sessions: who is attending, settled here before the session begins.
  const [attendance, setAttendance] = useState<FamilyAttendance>({
    clinician_ids: [],
    family_ids: [],
    none_present: false,
  });
  const [scheduleMode, setScheduleMode] = useState(false);
  const [panel, setPanel] = useState<"start" | "sessions">(routeState?.panel ?? "start");
  const [notes, setNotes] = useState<PsyNoteSummary[] | null>(null);
  const [notesError, setNotesError] = useState<string | null>(null);
  const [notesVersion, setNotesVersion] = useState(0);
  const [openNoteId, setOpenNoteId] = useState<string | null>(null);
  // A signed session opens as its summary (number, note id).
  const [summary, setSummary] = useState<{ id: string; number: number } | null>(null);
  // Opens on the session list once the client has sessions; otherwise on New session.
  const [panelChosen, setPanelChosen] = useState(Boolean(routeState?.panel));
  const [sessionObjective, setSessionObjective] = useState("");
  const [primaryGoal, setPrimaryGoal] = useState("");
  const [continuing, setContinuing] = useState(false);
  const [continueError, setContinueError] = useState<string | null>(null);
  // The unsigned session, if any: its focus fills Prepare session once per
  // draft (and again after returning from the note), never over typing.
  const openDraft =
    (notes ?? [])
      .filter((n) => n.session_type === copy.type && n.status !== "SIGNED")
      .sort((a, b) => a.session_date.localeCompare(b.session_date))[0] ?? null;
  const seededFor = useRef<string | null>(null);
  useEffect(() => {
    if (!openDraft || seededFor.current === openDraft.id) return;
    seededFor.current = openDraft.id;
    setSessionObjective(openDraft.session_objective ?? "");
    setPrimaryGoal(openDraft.primary_goal ?? "");
  }, [openDraft]);
  const episodeId = chosen ?? (ready.length === 1 ? ready[0].id : null);
  // First session only: the course of therapy is set up here, in two answers.
  // The course type comes from where therapy is delivered (individual or
  // family), never chosen; no note may be written until the limits of
  // confidentiality are agreed.
  const pending = courses.find((e) => !e.ended && !e.confidentiality_agreed);
  const needsSetup = !episodeId && ready.length === 0;
  const [agreed, setAgreed] = useState(false);
  const [planned, setPlanned] = useState("");
  // The care-plan action this course delivers; its session count is the one number.
  const planActions = (data?.link_options ?? []).filter(
    (o) => o.action_key === (kind === "family" ? "family" : "therapy") && o.status !== "COMPLETED",
  );
  const planAction = planActions.length === 1 ? planActions[0] : null;
  const planPlanned = planAction?.planned_sessions ?? null;
  const [plannedTouched, setPlannedTouched] = useState(false);
  const plannedValue = plannedTouched ? planned : planPlanned ? String(planPlanned) : planned;
  const [setupBusy, setSetupBusy] = useState(false);
  const [setupError, setSetupError] = useState<string | null>(null);
  const canBegin = !needsSetup || agreed;
  const begin = async () => {
    if (!needsSetup) return setLaunched(true);
    if (!accessToken || !canBegin) return;
    setSetupBusy(true);
    setSetupError(null);
    try {
      const id =
        pending?.id ??
        (
          (await startTherapy(accessToken, patientId, {
            modality: kind === "family" ? "FAMILY" : "INDIVIDUAL",
            planned_sessions: plannedValue ? Number(plannedValue) : null,
            ...(planAction ? { activity: planAction.id } : {}),
          })) as { id: string }
        ).id;
      await agreeConfidentiality(accessToken, id);
      setChosen(id);
      setLaunched(true);
    } catch (e) {
      setSetupError(errorText(e, "Couldn't start the course of therapy."));
    } finally {
      setSetupBusy(false);
    }
  };
  const episode = ready.find((e) => e.id === episodeId);
  // The care-plan action this course delivers (else the client's one therapy
  // action): its open goals are where a new session's goals start.
  const courseAction =
    (episode?.activity && data?.link_options.find((o) => o.id === episode.activity)) || planAction;
  const planGoals = courseAction?.goals ?? [];
  const planGoalsText = planGoals.join("\n");
  const goalsSeeded = useRef(false);
  useEffect(() => {
    // A new session only (a draft keeps its own goals), and never over typing.
    if (goalsSeeded.current || notes === null || openDraft || !planGoalsText) return;
    goalsSeeded.current = true;
    setPrimaryGoal((current) => current || planGoalsText);
  }, [notes, openDraft, planGoalsText]);
  const sessions = (notes ?? []).filter((note) => note.session_type === copy.type);

  useEffect(() => {
    if (!accessToken) return;
    let active = true;
    listPsyNotes(accessToken, patientId)
      .then((response) => {
        if (!active) return;
        setNotes(response.results);
        if (!panelChosen) {
          setPanelChosen(true);
          if (response.results.some((note) => note.session_type === copy.type)) {
            setPanel("sessions");
          }
        }
      })
      .catch((e) => {
        if (active) setNotesError(errorText(e, "Couldn't load the sessions."));
      });
    return () => {
      active = false;
    };
    // panelChosen / copy.type are read once, when the list first loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, patientId, notesVersion]);

  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (!data) return <p className="p-6 text-[13px] text-ink-500">Loading…</p>;

  if (summary) {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
        <PsySessionSummary
          noteId={summary.id}
          sessionNumber={summary.number}
          onBack={() => setSummary(null)}
          onOpenNote={() => {
            setOpenNoteId(summary.id);
            setSummary(null);
          }}
        />
      </div>
    );
  }
  if (openNoteId) {
    return (
      <PsychotherapyWorkspace
        inline
        patientId={patientId}
        noteId={openNoteId}
        backLabel="Sessions"
        onClose={() => {
          setOpenNoteId(null);
          setNotes(null);
          setNotesVersion((v) => v + 1);
        }}
      />
    );
  }
  if (episodeId && launched) {
    return (
      <PsychotherapyWorkspace
        inline
        patientId={patientId}
        episodeId={episodeId}
        sessionType={copy.type}
        sessionObjective={sessionObjective}
        primaryGoal={primaryGoal}
        attendance={kind === "family" ? attendance : undefined}
        // Back returns to Prepare session, refilled from the saved draft.
        onClose={() => {
          setLaunched(false);
          setPanel("start");
          // Refilled from the draft if it is still unsigned, else from the care plan.
          setSessionObjective("");
          setPrimaryGoal("");
          seededFor.current = null;
          goalsSeeded.current = false;
          setNotesVersion((v) => v + 1);
        }}
        backLabel="Prepare session"
      />
    );
  }

  const tab = (value: "start" | "sessions", label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={panel === value}
      className={`rounded-md px-3 py-2 text-[13px] font-semibold transition-colors ${
        panel === value
          ? "bg-surface-card text-ink-900 shadow-sm"
          : "text-ink-500 hover:text-ink-900"
      }`}
      onClick={() => {
        if (value === "sessions") {
          setNotesError(null);
          setNotesVersion((v) => v + 1);
        }
        setPanel(value);
      }}
    >
      {label}
    </button>
  );

  // Sessions 1…n in order, then the next planned ones not yet held.
  const ordered = [...sessions].sort((a, b) => a.session_date.localeCompare(b.session_date));
  const plannedCount = episode?.planned_sessions ?? 0;
  const upcoming = Math.max(plannedCount - ordered.length, ordered.length === 0 ? 1 : 0);
  const draftIndex = ordered.findIndex((note) => note.status !== "SIGNED");
  const draft = draftIndex >= 0 ? ordered[draftIndex] : null;
  const hasDraft = draft !== null;
  const canEditFocus = !draft || draft.is_author === true;
  const openNote = (note: PsyNoteSummary) =>
    navigate(psychotherapyNotePath(kind, patientId, note.therapy_episode, note.id), {
      state: carry,
    });
  // Continue the unsigned session, keeping any change to its focus first.
  const continueDraft = async () => {
    if (!draft || !accessToken) return;
    const focus = { session_objective: sessionObjective.trim(), primary_goal: primaryGoal.trim() };
    const changed =
      focus.session_objective !== (draft.session_objective ?? "").trim() ||
      focus.primary_goal !== (draft.primary_goal ?? "").trim();
    if (draft.is_author && changed) {
      setContinuing(true);
      setContinueError(null);
      try {
        await savePsyNote(accessToken, draft.id, focus);
      } catch (e) {
        setContinueError(errorText(e, "Couldn't save the session focus."));
        setContinuing(false);
        return;
      }
    }
    openNote(draft);
  };
  const sessionList = (
    <div className="flex flex-col gap-3">
      <ErrorNote>{notesError}</ErrorNote>
      {!notes && !notesError && <p className="text-xs text-ink-500">Loading sessions…</p>}
      {notes && (
        <ol className="divide-y divide-surface-border overflow-hidden rounded-xl border border-surface-border bg-surface-card">
          {ordered.map((note, index) => {
            const signed = note.status === "SIGNED";
            return (
              <li key={note.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                {signed ? (
                  <span className="grid h-6 w-6 flex-none place-items-center rounded-full bg-priority-green-solid text-white">
                    <Check aria-hidden className="h-3.5 w-3.5" />
                  </span>
                ) : (
                  <span className="grid h-6 w-6 flex-none place-items-center rounded-full bg-priority-orange-tint text-priority-orange">
                    <CircleDot aria-hidden className="h-3.5 w-3.5" />
                  </span>
                )}
                <div className="mr-auto min-w-0">
                  <p className="text-[14px] font-semibold text-ink-900">
                    Session {index + 1}
                    {planned ? (
                      <span className="font-normal text-ink-500"> of {plannedCount}</span>
                    ) : null}
                  </p>
                  <p className="text-[12.5px] text-ink-500">
                    {formatDateTime(note.session_date)} ·{" "}
                    {signed ? "Signed" : "Draft — not signed yet"}
                    {note.restricted ? " · care team only" : note.author ? ` · ${note.author}` : ""}
                  </p>
                </div>
                <button
                  type="button"
                  className={`${signed ? BTN_GHOST : BTN} ${BTN_SM}`}
                  disabled={note.restricted}
                  // Its own address, so the breadcrumb leads back to these sessions.
                  onClick={() => openNote(note)}
                >
                  {signed ? "View" : "Continue"}
                </button>
              </li>
            );
          })}
          {Array.from({ length: upcoming }, (_, k) => {
            const number = ordered.length + k + 1;
            const next = k === 0 && !hasDraft;
            return (
              <li key={`next-${number}`} className="flex flex-wrap items-center gap-3 px-4 py-3">
                <span className="h-6 w-6 flex-none rounded-full border-2 border-surface-border" />
                <div className="mr-auto min-w-0">
                  <p
                    className={`text-[14px] font-semibold ${next ? "text-ink-900" : "text-ink-500"}`}
                  >
                    Session {number}
                    {planned ? (
                      <span className="font-normal text-ink-500"> of {plannedCount}</span>
                    ) : null}
                  </p>
                  <p className="text-[12.5px] text-ink-500">Not done yet</p>
                </div>
                {next && (
                  <button
                    type="button"
                    className={`${BTN} ${BTN_SM}`}
                    onClick={() => setPanel("start")}
                  >
                    Start session {number}
                  </button>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );

  const startPanel =
    episodeId || needsSetup ? (
      <div className="flex flex-col gap-5">
        <header>
          <h3 className="text-lg font-bold text-ink-900">Prepare session</h3>
          <p className="mt-1 text-[13px] leading-5 text-ink-500">{copy.prepare}</p>
        </header>
        {episode && (
          <SessionsPlanned
            key={`${episode.id}-${episode.planned_sessions ?? ""}`}
            recorded={episode.sessions.length}
            planned={episode.planned_sessions}
            onSave={(value) => void act((t) => setPlannedSessions(t, episode.id, value))}
          />
        )}
        {needsSetup && (
          <section className="rounded-lg border border-surface-border bg-surface-bg p-4">
            <h4 className="text-[13px] font-semibold text-ink-900">
              First session with this client
            </h4>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              {!pending && (
                <label className="block text-[13px] font-medium text-ink-700">
                  Number of sessions
                  <input
                    className={`${INPUT} mt-1.5`}
                    type="number"
                    min={1}
                    max={100}
                    placeholder="e.g. 8 (optional)"
                    value={plannedValue}
                    onChange={(e) => {
                      setPlannedTouched(true);
                      setPlanned(e.target.value);
                    }}
                  />
                  {planPlanned ? (
                    <span className="mt-1 block text-[12px] font-normal text-ink-500">
                      From the care plan ({planPlanned}). A change here updates the care plan too.
                    </span>
                  ) : null}
                </label>
              )}
              <label className="flex items-start gap-2 self-end text-[13px] text-ink-900 sm:col-span-2">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={agreed}
                  onChange={(e) => setAgreed(e.target.checked)}
                />
                <span>
                  I have explained the limits of confidentiality and the client agrees: what stays
                  private, what is shared with the care team, and when safety would mean sharing
                  more.
                </span>
              </label>
            </div>
            <ErrorNote>{setupError}</ErrorNote>
          </section>
        )}
        {kind === "family" && !draft && (
          <FamilyAttendancePicker
            patientId={patientId}
            value={attendance}
            onChange={setAttendance}
          />
        )}
        <div className="grid gap-4 lg:grid-cols-2">
          <label className="block text-[13px] font-medium text-ink-700">
            Session objective
            <AutoResizeTextarea
              className={`${INPUT} mt-1.5 min-h-[112px]`}
              rows={3}
              value={sessionObjective}
              readOnly={!canEditFocus}
              onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) =>
                setSessionObjective(e.target.value)
              }
              placeholder="What would you like this session to focus on?"
            />
          </label>
          <label className="block text-[13px] font-medium text-ink-700">
            Goals
            <AutoResizeTextarea
              className={`${INPUT} mt-1.5 min-h-[112px]`}
              rows={3}
              value={primaryGoal}
              readOnly={!canEditFocus}
              onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) =>
                setPrimaryGoal(e.target.value)
              }
              placeholder="What goals are you working toward?"
            />
            {!draft && planGoals.length > 0 && (
              <span className="mt-1 block text-[12px] font-normal text-ink-500">
                Started from the care plan goals — adjust them for this session.
              </span>
            )}
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-surface-border pt-4">
          {draft ? (
            // One session at a time: the unsigned one is finished first.
            <>
              <button
                type="button"
                className={`${BTN} ${BTN_SM}`}
                disabled={draft.restricted || continuing}
                onClick={() => void continueDraft()}
              >
                {continuing ? "Saving…" : `Continue session ${draftIndex + 1}`}
              </button>
              <span className="text-[12.5px] text-ink-700">
                Session {draftIndex + 1} is not signed yet — finish it before starting another.
                {!canEditFocus && draft.author && ` Only ${draft.author} can change its focus.`}
              </span>
              {continueError && <ErrorNote>{continueError}</ErrorNote>}
            </>
          ) : (
            <button
              type="button"
              className={`${BTN} ${BTN_SM}`}
              disabled={
                !canBegin || setupBusy || (kind === "family" && !attendanceReady(attendance))
              }
              title={
                kind === "family" && !attendanceReady(attendance)
                  ? "Choose who is attending first."
                  : undefined
              }
              onClick={() => void begin()}
            >
              {setupBusy ? "Starting…" : copy.start}
            </button>
          )}
          <button
            type="button"
            className={`${BTN_GHOST} ${BTN_SM}`}
            onClick={() => setScheduleMode((v) => !v)}
          >
            {scheduleMode ? "Hide scheduling" : "Schedule instead"}
          </button>
          {ready.length > 1 && (
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={() => setChosen(null)}
            >
              Change therapy episode
            </button>
          )}
          <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onClose}>
            Cancel
          </button>
        </div>
        {scheduleMode && (
          <PsychotherapyPlanCard
            patientId={patientId}
            fixedAppointmentType={kind === "family" ? "Family psychotherapy" : undefined}
          />
        )}
      </div>
    ) : (
      // More than one course of therapy is open: choose which this session belongs to.
      <div className="flex flex-col gap-2">
        <p className="text-[13px] text-ink-700">
          Choose the therapy episode this session belongs to.
        </p>
        <div className="flex flex-wrap gap-2">
          {ready.map((e) => (
            <button
              key={e.id}
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={() => setChosen(e.id)}
            >
              {e.activity_title || `Course · ${e.sessions.length} sessions recorded`}
            </button>
          ))}
        </div>
      </div>
    );

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="flex w-full flex-col gap-5 p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[11px] font-bold uppercase tracking-[.1em] text-brand-green-dark">
            {copy.label}
          </p>
          <div
            role="tablist"
            aria-label={copy.label}
            className="inline-flex w-fit gap-1 rounded-lg bg-surface-bg p-1"
          >
            {tab("start", "New session")}
            {tab("sessions", "Sessions")}
          </div>
        </div>
        {panel === "sessions" ? sessionList : startPanel}
        <p className="text-xs text-ink-500">
          Group sessions are documented once in{" "}
          <Link
            to="/clinical/psychotherapy/group"
            className="font-semibold text-brand-green hover:underline"
          >
            Group psychotherapy
          </Link>
          ; each attendee’s entry is listed on their record.
        </p>
      </div>
    </div>
  );
}

/** How many sessions this course of therapy plans, and how far along it is. */
function SessionsPlanned({
  recorded,
  planned,
  onSave,
}: {
  recorded: number;
  planned: number | null;
  onSave: (value: number | null) => void;
}) {
  const [value, setValue] = useState(planned ? String(planned) : "");
  const next = value ? Number(value) : null;
  const valid = next === null || (Number.isInteger(next) && next >= 1 && next <= 100);
  const changed = next !== planned;
  return (
    <div className="flex flex-wrap items-end gap-3 rounded-lg border border-surface-border px-4 py-3">
      <label className="block text-[13px] font-medium text-ink-700">
        Number of sessions
        <input
          className={`${INPUT} mt-1.5 w-28`}
          type="number"
          min={1}
          max={100}
          placeholder="Not set"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      <button
        type="button"
        className={`${BTN_GHOST} ${BTN_SM}`}
        disabled={!changed || !valid}
        onClick={() => onSave(next)}
      >
        Save
      </button>
      <p className="pb-1.5 text-xs text-ink-500">
        {recorded} recorded{planned ? ` of ${planned} planned` : ""} · this session is{" "}
        {recorded + 1}
        {planned ? ` of ${planned}` : ""}
      </p>
    </div>
  );
}
