import { AutoResizeTextarea } from "../../../shared/AutoResizeTextarea";
import {
  ArrowLeft,
  ChevronDown,
  Clock,
  FileText,
  Keyboard,
  Layers,
  Maximize2,
  MoreVertical,
  MessageSquare,
  Mic,
  Minimize2,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  User,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useAuth } from "../../../../../auth/useAuth";
import { useDialogA11y } from "../../../../../components/useDialogA11y";
import { getInstruments, type InstrumentDef } from "../../../../../lib/carePathwayApi";
import {
  amendPsyNote,
  generatePsyNote,
  getPsyConfig,
  getPsyNote,
  listPsyNotes,
  savePsyNote,
  savePsySelfAssessment,
  signPsyNote,
  startPsyNote,
  type ChangeDecision,
  type GoalDecision,
  type PsyConfig,
  type PsyNote,
  type PsyNoteSummary,
  type PsyParticipantOptions,
  type PsyQuestion,
  type SafetyAnswer,
  type SelfAssessmentPayload,
} from "../../../../../lib/psychotherapyNoteApi";
import { BTN, BTN_GHOST, FIELD_LABEL, INPUT } from "../../../shared/styles";
import { ErrorNote, Tag } from "../../../shared/ui";
import { errorText } from "../../../triage/helpers";
import { AssessmentForm } from "../../intake/AssessmentForm";
import { Composer, ModeMenu, type DictationState, type InputChoice } from "./Composer";
import {
  answerText,
  currentStep,
  ddmmyyyy,
  parseDdMmYyyy,
  readPref,
  questionCount,
  reviewStep,
  safetyStep,
  speechLang,
  stepLabel,
  stepStatus,
  toLocalInput,
  withDate,
  writePref,
} from "./helpers";
import { NotePanel } from "./NotePanel";
import { ApproachesDialog, AuditTrail, ClientFile, PastNote, SessionHistory } from "./RailViews";
import { SafetyModal } from "./SafetyModal";
import { SelfAssessmentPage, SelfAssessmentPrompt, SupervisionRequestPage } from "./SelfAssessment";
import { safetyFromSpeech, speak, stopSpeaking, synthesisAvailable, useDictation } from "./speech";
import { ExampleThread, Thread, type Ack } from "./Thread";
import { sessionFacts } from "../../interventions/sessionFacts";

// Psychotherapy session workspace — the chat layout from the client's mockup:
// icon rail | guided conversation | therapy note. Every rule (detection, goal
// suggestions, the sign-off checklist, AI assistance) is the server's
// (care_pathway/psychotherapy.py); this screen asks, shows and sends.
// Clinical content lives on the server draft only (X-09) — never in browser
// storage (guide.md §5). Only UI preferences (answer mode,
// language, read-aloud) are remembered locally.

type View = "chat" | "history" | "past" | "client" | "audit" | "self-assessment" | "supervision";
type PanelState = "open" | "expanded" | "min" | "closed";

const WIDE = "(min-width: 1100px)";

function useMedia(query: string) {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const on = () => setMatch(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return match;
}

const join = (...parts: string[]) =>
  parts
    .map((p) => p.trim())
    .filter(Boolean)
    .join(" ");
const ttsLang = (code: string) => (code.startsWith("en") ? code : "en-GB");

function started(note: PsyNote) {
  return (
    note.status === "SIGNED" ||
    !!note.safety_answer ||
    // Attendees are recorded in Prepare session, before the session begins.
    Object.values(note.answers).some((a) => !a?.participants && a?.text?.trim())
  );
}

/** Start or resume the clinician's draft for a therapy episode, or open a saved
 * note by id — as a full-screen workspace over the page it was opened from, or
 * `inline`, filling the Psychotherapy module drawer (v4 `psyWorkflowMount`). */
export function PsychotherapyWorkspace({
  patientId,
  episodeId,
  noteId,
  sessionType,
  sessionObjective,
  primaryGoal,
  secondaryGoals,
  sessionPhase,
  familyMembers,
  attendance,
  onClose,
  inline = false,
  backLabel = "Interventions",
}: {
  patientId: string;
  episodeId?: string;
  noteId?: string;
  sessionType?: "INDIVIDUAL" | "FAMILY";
  sessionPhase?: string;
  familyMembers?: string;
  /** Family sessions: who is attending, chosen in Prepare session. */
  attendance?: { clinician_ids: string[]; family_ids: string[]; none_present: boolean };
  sessionObjective?: string;
  primaryGoal?: string;
  secondaryGoals?: string;
  onClose: () => void;
  inline?: boolean;
  /** Where the back crumb returns to. Defaults to the client record's
   * Interventions card; the routed Individual Psychotherapy page names itself. */
  backLabel?: string;
}) {
  const { accessToken } = useAuth();
  const [config, setConfig] = useState<PsyConfig | null>(null);
  const [note, setNote] = useState<PsyNote | null>(null);
  const [error, setError] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const familySession =
    note?.session.session_type === "FAMILY" || (!note && sessionType === "FAMILY");
  useEffect(() => {
    if (!accessToken) return;
    getPsyConfig(accessToken)
      .then(setConfig)
      .catch((e) => setError(errorText(e, "Couldn't load the session note settings.")));
    const load = noteId
      ? getPsyNote(accessToken, noteId)
      : startPsyNote(accessToken, patientId, {
          episode: episodeId,
          session_type: sessionType,
          session_phase: sessionPhase,
          family_members: familyMembers,
          session_objective: sessionObjective,
          primary_goal: primaryGoal,
          secondary_goals: secondaryGoals,
          ...(attendance ? { attendance } : {}),
        });
    load.then(setNote).catch((e) => setError(errorText(e, "Couldn't open the session note.")));
  }, [
    accessToken,
    patientId,
    episodeId,
    noteId,
    sessionType,
    sessionPhase,
    familyMembers,
    sessionObjective,
    primaryGoal,
    secondaryGoals,
    // eslint-disable-next-line react-hooks/exhaustive-deps -- compared by value
    JSON.stringify(attendance),
  ]);
  useEffect(() => {
    if (inline) return () => stopSpeaking();
    const opener = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    root.current?.focus();
    return () => {
      document.body.style.overflow = overflow;
      stopSpeaking();
      opener?.focus?.();
    };
  }, [inline]);
  const body = (
    <div
      ref={root}
      tabIndex={-1}
      {...(inline
        ? {
            role: "region",
            "aria-label": familySession
              ? "Guided family psychotherapy session"
              : "Guided individual psychotherapy session",
          }
        : {
            role: "dialog",
            "aria-modal": true,
            "aria-label": familySession ? "Family psychotherapy session" : "Psychotherapy session",
          })}
      className={
        inline
          ? "relative flex min-h-0 flex-1 overflow-hidden bg-surface-bg text-ink-900 outline-none [transform:translateZ(0)]"
          : "fixed inset-0 z-[100] flex bg-surface-bg text-ink-900 outline-none"
      }
    >
      {config && note ? (
        <WorkspaceBody
          key={note.id}
          config={{
            ...config,
            questions: config.questionnaires[note.questionnaire_version] ?? config.questions,
          }}
          initial={note}
          patientId={patientId}
          onClose={onClose}
          onReplace={setNote}
          inline={inline}
          backLabel={backLabel}
          sessionType={sessionType}
        />
      ) : (
        <div className="m-auto flex max-w-md flex-col items-center gap-3 p-6 text-center">
          <ErrorNote>{error}</ErrorNote>
          {!error && <p className="text-[13px] text-ink-500">Loading the session…</p>}
          <button type="button" className={BTN_GHOST} onClick={onClose}>
            Close
          </button>
        </div>
      )}
    </div>
  );
  return inline ? body : createPortal(body, document.body);
}

function RailButton({
  label,
  current,
  onClick,
  children,
}: {
  label: string;
  current?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-current={current ? "page" : undefined}
      onClick={onClick}
      className={`flex h-10 w-10 items-center justify-center rounded-[10px] transition-colors ${current ? "bg-brand-green-tint text-brand-green" : "text-ink-700 hover:bg-surface-bg"}`}
    >
      {children}
    </button>
  );
}

const TAB_VIEWS: { label: string; views: View[]; to: View }[] = [
  { label: "Session", views: ["chat"], to: "chat" },
  { label: "History", views: ["history", "past"], to: "history" },
  { label: "Client file", views: ["client"], to: "client" },
  { label: "Audit trail", views: ["audit"], to: "audit" },
];

/** The inline workspace's views and actions, folded into one menu so the
 * session header stays quiet — the client is already named in the banner. */
function ActionsMenu({
  view,
  setView,
  onApproaches,
}: {
  view: View;
  setView: (v: View) => void;
  onApproaches: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const onClick = (e: MouseEvent) =>
      ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    ref.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);
  const item =
    "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[13px] text-ink-900 hover:bg-surface-bg focus-visible:bg-surface-bg focus-visible:outline-none";
  const choose = (v: View) => {
    setView(v);
    setOpen(false);
  };
  return (
    <div ref={ref} className="relative flex-shrink-0">
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="More: therapy approaches, audit trail"
        title="Therapy approaches · audit trail"
        onClick={() => setOpen((o) => !o)}
        className="grid h-8 w-8 place-items-center rounded-md text-ink-500 hover:bg-surface-bg hover:text-ink-900 aria-expanded:bg-surface-bg"
      >
        <MoreVertical className="h-4 w-4" />
      </button>
      {open && (
        <div
          role="menu"
          aria-label="Session actions"
          className="absolute right-0 top-full z-20 mt-1 w-52 rounded-lg border border-surface-border bg-surface-card p-1 shadow-md"
        >
          {TAB_VIEWS.filter(
            // Sessions, history and the client file are reached from the page
            // (breadcrumb, Sessions list, Full client record); here only the way
            // back to the open session and the audit trail.
            (t) => (t.to === "chat" && view !== "chat") || t.to === "audit",
          ).map((t) => {
            const current = t.views.includes(view);
            const Icon =
              t.to === "chat"
                ? MessageSquare
                : t.to === "history"
                  ? Clock
                  : t.to === "client"
                    ? User
                    : FileText;
            return (
              <button
                key={t.label}
                type="button"
                role="menuitem"
                aria-current={current ? "page" : undefined}
                onClick={() => choose(t.to)}
                className={`${item} ${current ? "bg-surface-bg font-semibold" : ""}`}
              >
                <Icon className="h-4 w-4 text-ink-500" aria-hidden />
                {t.label}
              </button>
            );
          })}
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onApproaches();
            }}
            className={item}
          >
            <Layers className="h-4 w-4 text-ink-500" aria-hidden /> Therapy approaches
          </button>
        </div>
      )}
    </div>
  );
}

function StepMenu({
  config,
  note,
  step,
  signed,
  onJump,
}: {
  config: PsyConfig;
  note: PsyNote;
  step: number;
  signed: boolean;
  onJump: (i: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLLIElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const count = questionCount(config);
  const safety = safetyStep(config);
  const review = reviewStep(config);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const onClick = (e: MouseEvent) =>
      ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    ref.current?.querySelector<HTMLElement>("[role=menuitem]:not(:disabled)")?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);
  const label = signed
    ? "Signed"
    : step < count
      ? `Question ${step + 1} of ${count}`
      : stepLabel(config, step);
  const short = signed
    ? "Signed"
    : step < count
      ? `Q${step + 1} of ${count}`
      : stepLabel(config, step);
  return (
    <li ref={ref} className="relative flex items-center">
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-current="step"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 font-semibold text-ink-900 hover:bg-surface-bg"
      >
        <span className="hidden sm:inline">{label}</span>
        <span className="sm:hidden">{short}</span>
        <ChevronDown className="h-3.5 w-3.5" />
      </button>
      {open && (
        <div
          role="menu"
          aria-label="Jump to step"
          className="absolute left-0 top-full z-30 mt-1 w-[min(320px,calc(100vw-32px))] rounded-lg border border-surface-border bg-surface-card p-1 shadow-md"
        >
          {Array.from({ length: review + 1 }, (_, i) => {
            const status =
              signed && i === review ? "Done" : stepStatus(note, config, i, signed ? -1 : step);
            const tone =
              status === "Done"
                ? "text-brand-green"
                : status === "Needs review"
                  ? "text-priority-red"
                  : status === "Current"
                    ? "text-ink-900"
                    : "text-ink-500";
            return (
              <button
                key={i}
                type="button"
                role="menuitem"
                disabled={status === "Not yet"}
                onClick={() => {
                  setOpen(false);
                  onJump(i);
                }}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[12.5px] hover:bg-surface-bg disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span className="w-6 font-mono text-[11px] text-ink-500">
                  {i < count ? `Q${i + 1}` : i === safety ? "S" : "✓"}
                </span>
                {/* eslint-disable-next-line security/detect-object-injection -- index within the served question list. */}
                <span className="min-w-0 flex-1 truncate">
                  {i < count ? config.questions[i]?.title : stepLabel(config, i)}
                </span>
                <span className={`text-[11px] font-semibold ${tone}`}>{status}</span>
              </button>
            );
          })}
        </div>
      )}
    </li>
  );
}

/** Measurement-based care score and restricted process notes for this session. */
function SessionExtras({
  note,
  patientId,
  save,
}: {
  note: PsyNote;
  patientId: string;
  save: (b: Record<string, unknown>) => Promise<boolean>;
}) {
  const { accessToken } = useAuth();
  const [defs, setDefs] = useState<InstrumentDef[]>([]);
  const [instrument, setInstrument] = useState("");
  const [process, setProcess] = useState(note.session.process_notes ?? "");
  useEffect(() => {
    if (accessToken)
      getInstruments(accessToken)
        .then((r) => setDefs(r.results.filter((d) => !d.withdrawal)))
        .catch(() => undefined);
  }, [accessToken]);
  const def = defs.find((d) => d.code === instrument);
  return (
    <div className="mt-3 flex flex-col gap-2 rounded-lg border border-surface-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className={`${INPUT} max-w-xs`}
          aria-label="Measurement-based care instrument"
          value={instrument}
          onChange={(e) => setInstrument(e.target.value)}
        >
          <option value="">Measurement-based care — none this session</option>
          {defs.map((d) => (
            <option key={d.code} value={d.code}>
              {d.name}
            </option>
          ))}
        </select>
        {note.session.measure && (
          <Tag tone="brand">
            {note.session.measure.name} {note.session.measure.total} — in the outcome store
          </Tag>
        )}
      </div>
      {def && (
        <AssessmentForm
          patientId={patientId}
          def={def}
          context="THERAPY"
          hasPrevious
          onSaved={(s) => {
            setInstrument("");
            void save({ score_id: s.id });
          }}
          onCancel={() => setInstrument("")}
        />
      )}
      {note.session.process_notes !== null && (
        <label className="flex flex-col gap-1">
          <span className={FIELD_LABEL}>
            Process notes — restricted (never shared with billing or payers)
          </span>
          <AutoResizeTextarea
            rows={2}
            value={process}
            onChange={(e) => setProcess(e.target.value)}
            onBlur={() =>
              process !== (note.session.process_notes ?? "") &&
              void save({ process_notes: process })
            }
          />
        </label>
      )}
    </div>
  );
}

function ParticipantComposer({
  question,
  options,
  answer,
  disabled,
  busy,
  editing,
  onSave,
  onCancelEdit,
}: {
  question: PsyQuestion;
  options: PsyParticipantOptions;
  answer: PsyNote["answers"][string] | undefined;
  disabled: boolean;
  busy: boolean;
  editing: boolean;
  onSave: (ids: string[], nonePresent: boolean) => void;
  onCancelEdit: () => void;
}) {
  const clinicians = question.participant_kind === "clinician";
  const kind = clinicians ? "clinicians" : "family";
  const people = clinicians ? options.clinicians : options.family;
  const initialIds = answer?.participants?.map((person) => person.id) ?? [];
  const [selected, setSelected] = useState<string[]>(initialIds);
  const [nonePresent, setNonePresent] = useState(
    kind === "family" && answer?.text === "No family members were present.",
  );
  const chooseNone = (checked: boolean) => {
    setNonePresent(checked);
    if (checked) setSelected([]);
  };
  const toggle = (id: string, checked: boolean) => {
    setSelected((current) =>
      checked ? [...current, id] : current.filter((value) => value !== id),
    );
    if (checked) setNonePresent(false);
  };
  const canSave = kind === "clinicians" ? selected.length > 0 : selected.length > 0 || nonePresent;

  return (
    <div className="px-4 pb-[18px] sm:px-5">
      <div className="mx-auto w-full max-w-[740px] rounded-[18px] border border-surface-border bg-surface-card p-4 shadow-md">
        <fieldset disabled={disabled || busy} className="flex flex-col gap-3">
          <legend className={`${FIELD_LABEL} px-1`}>
            {kind === "clinicians" ? "Select clinicians" : "Select family members"}
          </legend>
          {people.length === 0 && kind === "family" && !options.family_consent_required && (
            <p className="text-[12.5px] text-ink-500">
              No eligible family contacts are on this client record.
            </p>
          )}
          <div className="grid gap-2 sm:grid-cols-2">
            {people.map((person) => (
              <label
                key={person.id}
                className="flex items-start gap-2.5 rounded-lg border border-surface-border px-3 py-2.5 text-[13px] hover:border-brand-green"
              >
                <input
                  type="checkbox"
                  checked={selected.includes(person.id)}
                  onChange={(event) => toggle(person.id, event.target.checked)}
                  className="mt-0.5 h-4 w-4 accent-brand-green"
                />
                <span>{person.name}</span>
              </label>
            ))}
          </div>
          {kind === "family" && (
            <label className="flex items-start gap-2.5 rounded-lg border border-surface-border px-3 py-2.5 text-[13px]">
              <input
                type="checkbox"
                checked={nonePresent}
                onChange={(event) => chooseNone(event.target.checked)}
                className="mt-0.5 h-4 w-4 accent-brand-green"
              />
              <span>No family members were present</span>
            </label>
          )}
          <div className="flex justify-end gap-2">
            {editing && (
              <button
                type="button"
                className={BTN_GHOST}
                disabled={disabled || busy}
                onClick={onCancelEdit}
              >
                Cancel
              </button>
            )}
            <button
              type="button"
              className={BTN}
              disabled={!canSave || disabled || busy}
              onClick={() => onSave(selected, nonePresent)}
            >
              {busy ? "Saving…" : editing ? "Save changes" : "Save and continue"}
            </button>
          </div>
        </fieldset>
      </div>
    </div>
  );
}

function WorkspaceBody({
  config,
  initial,
  patientId,
  onClose,
  onReplace,
  inline,
  backLabel,
  sessionType,
}: {
  config: PsyConfig;
  initial: PsyNote;
  patientId: string;
  onClose: () => void;
  onReplace: (n: PsyNote) => void;
  /** In the client record's Interventions card: the record already supplies
   * the app frame, so the workspace drops its own icon rail and shows its
   * views as tabs under one header, like the other clinical modules. */
  inline: boolean;
  backLabel: string;
  sessionType?: "INDIVIDUAL" | "FAMILY";
}) {
  const { accessToken } = useAuth();
  const wide = useMedia(WIDE);
  const count = questionCount(config);
  const safety = safetyStep(config);
  const review = reviewStep(config);
  const stepCount = review + 1;
  const [note, setNote] = useState(initial);
  const signed = note.status === "SIGNED";
  const locked = signed || !note.is_author;
  const [begun, setBegun] = useState(() => started(initial));
  const [step, setStep] = useState(() =>
    initial.status === "SIGNED" ? review : started(initial) ? currentStep(initial, config) : 0,
  );
  const [awaitingReason, setAwaitingReason] = useState(
    () => initial.safety_answer === "NOT_ASSESSED" && !initial.not_assessed_reason,
  );
  const [acks, setAcks] = useState<Ack[]>([]);
  const [editKey, setEditKey] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [focusSignal, setFocusSignal] = useState(1);
  const [example, setExample] = useState(false);
  const [view, setView] = useState<View>("chat");
  // The reflection and supervision pages take the whole centre pane; restore
  // the note panel as it was when the clinician leaves them.
  const panelBeforeReflection = useRef<PanelState | null>(null);
  const [pastId, setPastId] = useState<string | null>(null);
  const [notes, setNotes] = useState<PsyNoteSummary[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState("");
  const [safetyOpen, setSafetyOpen] = useState(false);
  const [assessmentPrompt, setAssessmentPrompt] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [panel, setPanel] = useState<PanelState>("open");
  const [notesOpen, setNotesOpen] = useState(false);
  const [full, setFull] = useState(false);

  // The reflection and supervision pages take the whole centre pane; close the
  // note (and the mobile slide-over) and restore the panel when leaving.
  const openReflectionView = (next: "self-assessment" | "supervision") => {
    if (view !== "self-assessment" && view !== "supervision") {
      panelBeforeReflection.current = panel;
    }
    setView(next);
    if (wide) setPanel("closed");
    else setNotesOpen(false);
  };
  const closeReflectionView = () => {
    setView("chat");
    if (wide) setPanel(panelBeforeReflection.current ?? "open");
    panelBeforeReflection.current = null;
  };
  const openSelfAssessment = () => openReflectionView("self-assessment");
  const openSupervision = () => openReflectionView("supervision");

  // Leaving the reflection pages by any route — breadcrumb, rail, back link —
  // puts the note panel back the way the clinician had it.
  useEffect(() => {
    if (view !== "self-assessment" && view !== "supervision") {
      if (panelBeforeReflection.current) {
        if (wide) setPanel(panelBeforeReflection.current);
        panelBeforeReflection.current = null;
      }
    }
  }, [view, wide]);

  const [mode, setModeState] = useState<InputChoice>(() =>
    config.dictation_enabled && readPref("mode") === "dictate" ? "dictate" : "type",
  );
  const [language, setLanguageState] = useState(() => {
    const saved = readPref("language");
    return config.languages.some((l) => l.code === saved) ? (saved as string) : "en-GB";
  });
  // Read-aloud (on-device speech synthesis) is always offered; unless the
  // clinician has chosen, it is on when dictating and off when typing.
  const [voice, setVoiceState] = useState(() => {
    const saved = readPref("voice");
    return saved ? saved === "on" : config.dictation_enabled && readPref("mode") === "dictate";
  });
  const [speaking, setSpeaking] = useState(false);
  const [dateText, setDateText] = useState(() => ddmmyyyy(initial.session.session_date));
  const [startAtText, setStartAtText] = useState(() => toLocalInput(initial.session.session_date));
  const [dateError, setDateError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const afterSafetyModal = useRef(false);
  const organisedOnce = useRef(false);

  const flash = useCallback((text: string) => {
    setToast(text);
    window.setTimeout(() => setToast((t) => (t === text ? "" : t)), 2600);
  }, []);
  const addAck = (anchor: string, text: string) => setAcks((a) => [...a, { anchor, text }]);
  const scrollDown = () =>
    window.requestAnimationFrame(() => {
      const s = scroller.current;
      if (s) s.scrollTop = s.scrollHeight;
    });

  const save = useCallback(
    async (body: Record<string, unknown>) => {
      if (!accessToken) return false;
      setBusy(true);
      setError(null);
      try {
        setNote(await savePsyNote(accessToken, note.id, body));
        return true;
      } catch (e) {
        setError(
          errorText(
            e,
            "Couldn't save — your words are still in the box. Check the connection and try again.",
          ),
        );
        return false;
      } finally {
        setBusy(false);
      }
    },
    [accessToken, note.id],
  );

  async function run(work: (t: string) => Promise<PsyNote>, fallback: string) {
    if (!accessToken) return false;
    setBusy(true);
    setError(null);
    try {
      setNote(await work(accessToken));
      return true;
    } catch (e) {
      setError(errorText(e, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  }
  const organise = () => run((t) => generatePsyNote(t, note.id), "Couldn't organise the note.");
  const sign = async () => {
    const familySession = note.session.session_type === "FAMILY";
    const ok = await run(
      (t) => signPsyNote(t, note.id),
      familySession ? "Couldn't submit the family report." : "Couldn't sign the note.",
    );
    if (ok) {
      flash(familySession ? "Family report submitted" : "Note signed");
      if (!familySession) setAssessmentPrompt(true);
    }
    return ok;
  };
  const amend = async (body: { section: string; text: string; reason: string }) => {
    if (!accessToken) return false;
    try {
      await amendPsyNote(accessToken, note.id, body);
      setNote(await getPsyNote(accessToken, note.id));
      flash("Amendment added");
      return true;
    } catch (e) {
      setError(errorText(e, "Couldn't add the amendment."));
      return false;
    }
  };

  const saveSelfAssessment = async (payload: SelfAssessmentPayload) => {
    if (!accessToken) return false;
    setBusy(true);
    setError(null);
    try {
      setNote(await savePsySelfAssessment(accessToken, note.id, payload));
      return true;
    } catch (e) {
      setError(errorText(e, "Couldn't save the self-assessment."));
      return false;
    } finally {
      setBusy(false);
    }
  };

  // Translation / rewording run in the background on the server: refresh while pending.
  const pending =
    note.processing.status === "pending" ||
    note.transcript.some((t) => t.translation?.status === "pending");
  useEffect(() => {
    if (!pending || !accessToken) return;
    const timer = window.setTimeout(() => {
      getPsyNote(accessToken, note.id)
        .then(setNote)
        .catch(() => undefined);
    }, 4000);
    return () => window.clearTimeout(timer);
  }, [pending, note, accessToken]);

  // The note builds as the clinician goes: rule-based organising is immediate,
  // so it reruns whenever the answers change. With AI assistance on (each
  // organise queues a rewording) it runs once on reaching the review step, and
  // later changes show "Update note". A failed organise is not retried here.
  const autoFailed = useRef(false);
  useEffect(() => {
    if (
      example ||
      busy ||
      !begun ||
      note.status !== "DRAFT" ||
      !note.is_author ||
      note.generated_at ||
      autoFailed.current
    )
      return;
    const live = !config.ai_enabled && Object.values(note.answers).some((a) => a?.text?.trim());
    const atReview = step >= review && !organisedOnce.current;
    if (!live && !atReview) return;
    if (atReview) organisedOnce.current = true;
    void organise().then((ok) => {
      if (!ok) autoFailed.current = true;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reruns on the note's organise state, not on every render.
  }, [note.generated_at, note.status, busy, step, example, begun]);

  useEffect(() => {
    if (!accessToken || (view !== "history" && view !== "client")) return;
    listPsyNotes(accessToken, patientId)
      .then((r) => setNotes(r.results))
      .catch(() => setNotes([]));
  }, [accessToken, patientId, view]);

  // ── speech ──
  const safetyListening = step === safety && !awaitingReason && !editKey;
  const dict = useDictation(speechLang(language), safetyListening, {
    onCommit: (text) => void submit(join(draft, text), "DICTATED"),
    onRepeat: () => repeatQuestion(),
    onSafety: (answer) => void chooseSafety(answer),
  });
  const dictRef = useRef(dict);
  useEffect(() => {
    dictRef.current = dict;
  });

  function speakThen(text: string, listen: boolean, force = false) {
    const go = () => {
      setSpeaking(false);
      if (listen) window.setTimeout(() => dictRef.current.start(), 250);
    };
    if ((voice || force) && synthesisAvailable()) {
      setSpeaking(true);
      speak(text, ttsLang(language), go);
    } else go();
  }

  function announce(i: number, opts: { prefix?: string; force?: boolean } = {}) {
    const listen =
      mode === "dictate" &&
      config.dictation_enabled &&
      i <= safety &&
      config.questions[i]?.kind !== "PARTICIPANTS";
    // eslint-disable-next-line security/detect-object-injection -- index within the served question list.
    const text =
      i < count
        ? (config.questions[i]?.title ?? "")
        : i === safety
          ? `Safety question. ${config.safety_question} Please answer yes, no, or not assessed.`
          : "Thank you. Your draft note is ready for review.";
    setFocusSignal((n) => n + 1);
    if (!listen && !voice && !opts.force) return;
    speakThen(join(opts.prefix ?? "", text), listen, opts.force);
  }

  function quiet() {
    dictRef.current.stop();
    dictRef.current.reset();
    stopSpeaking();
    setSpeaking(false);
  }

  /** Read the current question again, keeping what was dictated so far. */
  function repeatQuestion() {
    setDraft((d) => join(d, dictRef.current.finalText));
    quiet();
    announce(step, { force: true });
  }

  function setMode(m: InputChoice) {
    quiet();
    setModeState(m);
    writePref("mode", m);
    if (!readPref("voice")) setVoiceState(m === "dictate");
  }
  function setLanguage(code: string) {
    quiet();
    setLanguageState(code);
    writePref("language", code);
  }
  function setVoice(on: boolean) {
    if (!on) stopSpeaking();
    setVoiceState(on);
    writePref("voice", on ? "on" : "off");
  }

  // ── conversation ──
  function goReview() {
    setStep(review);
    if (wide && panel !== "expanded") setPanel("open");
    announce(review);
    scrollDown();
  }

  function begin() {
    const parsed = parseDdMmYyyy(dateText);
    if ("error" in parsed) {
      setDateError("Enter the session date as dd/mm/yyyy before you begin.");
      return false;
    }
    setBegun(true);
    setStep(0);
    announce(0);
    return true;
  }

  async function beginSession() {
    if (note.session.session_type !== "FAMILY") {
      // The session's length is taken from here to the safety question.
      if (begin()) void save({ begin_session: true });
      return;
    }
    const start = new Date(startAtText);
    if (!startAtText || Number.isNaN(start.getTime())) {
      setDateError("Enter the session date and start time.");
      return;
    }
    if (start.getTime() > Date.now() + 12 * 60 * 60 * 1000) {
      setDateError("The session start time cannot be in the future.");
      return;
    }
    setDateError("");
    if (!(await save({ session_date: startAtText, begin_session: true }))) return;
    setDateText(ddmmyyyy(start.toISOString()));
    setBegun(true);
    // Attendees chosen in Prepare session are already answered: start after them.
    const first = currentStep(note, config);
    setStep(first);
    announce(first);
  }

  async function commitDate() {
    const parsed = parseDdMmYyyy(dateText);
    if ("error" in parsed) {
      setDateError(parsed.error);
      return;
    }
    setDateError("");
    const when = withDate(note.session.session_date, parsed.date);
    setDateText(ddmmyyyy(when));
    if (ddmmyyyy(when) !== ddmmyyyy(note.session.session_date)) await save({ session_date: when });
  }

  async function submitParticipants(ids: string[], nonePresent: boolean) {
    const editing = !!editKey;
    const question = editing
      ? config.questions.find((item) => item.key === editKey)
      : config.questions.at(step);
    if (!question || question.kind !== "PARTICIPANTS") return;
    const at = config.questions.findIndex((item) => item.key === question.key);
    if (
      !(await save({
        answers: { [question.key]: { participant_ids: ids, none_present: nonePresent } },
      }))
    ) {
      return;
    }
    setEditKey(null);
    setDraft("");
    if (!editing) {
      const next = at + 1;
      setStep(next);
      announce(next);
    }
    scrollDown();
  }

  async function submit(raw: string, via: "TYPED" | "DICTATED") {
    const text = raw.trim();
    if (!text || locked) return false;
    quiet();
    let at = step;
    if (!begun) {
      if (!begin()) return false;
      at = 0;
    }
    if (awaitingReason) {
      if (!(await save({ not_assessed_reason: text }))) return false;
      setDraft("");
      setAwaitingReason(false);
      addAck("safety", "Noted. This stays flagged for your review before signing.");
      goReview();
      return true;
    }
    if (editKey) {
      const key = editKey;
      if (!(await save({ answers: { [key]: { text, mode: via, language } } }))) return false;
      setDraft("");
      setEditKey(null);
      flash(`Answer to Q${config.questions.findIndex((q) => q.key === key) + 1} updated`);
      return true;
    }
    if (at < count) {
      // eslint-disable-next-line security/detect-object-injection -- index within the served question list.
      const key = config.questions[at].key;
      if (!accessToken) return false;
      setBusy(true);
      setError(null);
      let saved: PsyNote;
      try {
        saved = await savePsyNote(accessToken, note.id, {
          answers: { [key]: { text, mode: via, language } },
        });
      } catch (e) {
        setError(
          errorText(
            e,
            "Couldn't save — your words are still in the box. Check the connection and try again.",
          ),
        );
        return false;
      } finally {
        setBusy(false);
      }
      setNote(saved);
      setDraft("");
      const flagged = saved.detections.some((d) => d.question === key && !d.resolution);
      const next = at + 1;
      setStep(next);
      announce(next, { prefix: flagged ? `Thank you. ${config.detection_prompt}` : "Thank you." });
      scrollDown();
      return true;
    }
    if (at === safety) {
      const answer = safetyFromSpeech(text);
      setDraft("");
      if (answer) return chooseSafety(answer);
      addAck("safety", "Please choose Yes, No or Not assessed for the safety question.");
      scrollDown();
      return false;
    }
    setDraft("");
    addAck(
      "review",
      "The questions are complete. To change an answer, use Edit under it, or edit the note directly.",
    );
    scrollDown();
    return false;
  }

  async function chooseSafety(answer: Exclude<SafetyAnswer, "">) {
    quiet();
    const first = !note.safety_answer;
    if (answer !== note.safety_answer && !(await save({ safety_answer: answer }))) return false;
    const atSafety = step === safety && first;
    if (answer === "YES") {
      if (atSafety)
        addAck("safety", "Concern flagged. Please record what you assessed in the risk workflow.");
      afterSafetyModal.current = atSafety;
      if (!note.safety_detail.risk_link || atSafety) setSafetyOpen(true);
      if (mode === "dictate" && atSafety)
        speakThen("Concern flagged. Please complete the risk details on screen.", false);
    } else if (answer === "NOT_ASSESSED") {
      setAwaitingReason(true);
      const ask = "Understood. Briefly, why was safety not assessed today?";
      addAck("safety", ask);
      setFocusSignal((n) => n + 1);
      if (mode === "dictate" && config.dictation_enabled) speakThen(ask, true);
    } else {
      setAwaitingReason(false);
      if (atSafety && note.detections.some((d) => !d.resolution)) {
        addAck(
          "safety",
          "Recorded as no new or changed concern. Earlier answers include flagged language; please confirm it during review.",
        );
      }
      if (atSafety) goReview();
    }
    scrollDown();
    return true;
  }

  function closeSafety() {
    setSafetyOpen(false);
    if (afterSafetyModal.current) {
      afterSafetyModal.current = false;
      goReview();
    }
  }

  function editAnswer(key: string) {
    quiet();
    setNotesOpen(false);
    setView("chat");
    setEditKey(key);
    setDraft(answerText(note, key));
    setFocusSignal((n) => n + 1);
  }

  function jump(i: number) {
    setView("chat");
    if (i === review) {
      openNotes();
      return;
    }
    // Answered questions now live in the right-hand transcript.
    if (i < count && i !== step) {
      openNotes();
      return;
    }
    window.requestAnimationFrame(() => {
      const el = document.getElementById(i < count ? `psy-m-q${i}` : "psy-m-safety");
      el?.scrollIntoView({
        block: "start",
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      });
    });
  }

  function openNotes() {
    if (wide) {
      if (panel !== "expanded") setPanel("open");
    } else setNotesOpen(true);
  }

  async function newSession() {
    quiet();
    setView("chat");
    if (!signed) {
      flash(
        begun
          ? "Sign this draft first — only one open draft of this type is allowed per therapy episode."
          : `Session ${note.session_number ?? ""} is ready to begin`,
      );
      return;
    }
    if (!accessToken) return;
    try {
      onReplace(
        await startPsyNote(accessToken, patientId, {
          episode: note.therapy_episode || undefined,
          session_type: sessionType ?? note.session.session_type,
        }),
      );
    } catch (e) {
      setError(errorText(e, "Couldn't start a new session."));
    }
  }

  const slideOver = useDialogA11y<HTMLElement>(!wide && notesOpen, () => setNotesOpen(false));

  // ── layout pieces ──
  const flags = note.detections.filter((d) => !d.resolution);
  const segments = Array.from({ length: stepCount }, (_, i) => {
    const status = signed ? "Done" : stepStatus(note, config, i, begun ? step : -1);
    // eslint-disable-next-line security/detect-object-injection -- index within the served question list.
    const alert = i < count && flags.some((d) => d.question === config.questions[i]?.key);
    const tone = alert
      ? "bg-priority-red"
      : status === "Current"
        ? "bg-brand-green"
        : status === "Done"
          ? "bg-[color-mix(in_srgb,var(--green)_45%,var(--border))]"
          : "bg-surface-border";
    return (
      <button
        key={i}
        type="button"
        disabled={!begun || status === "Not yet"}
        onClick={() => jump(i)}
        aria-label={`${stepLabel(config, i)} (${alert ? "needs review" : status.toLowerCase()})`}
        title={stepLabel(config, i)}
        aria-current={status === "Current" ? "step" : undefined}
        className="flex h-5 w-[22px] items-center disabled:cursor-default"
      >
        <span className={`block h-1 w-full rounded-sm ${tone}`} />
      </button>
    );
  });
  const noteToggle = (wide ? panel === "closed" : true) && (
    <button
      type="button"
      onClick={() => (wide ? setPanel("open") : setNotesOpen(true))}
      aria-label={
        note.session.session_type === "FAMILY"
          ? "Open family psychotherapy note"
          : "Open therapy note"
      }
      title={
        note.session.session_type === "FAMILY"
          ? "Open family psychotherapy note"
          : "Open therapy note"
      }
      className="grid h-9 w-9 flex-shrink-0 place-items-center rounded-[9px] text-ink-500 hover:bg-surface-bg hover:text-ink-900"
    >
      <FileText className="h-[19px] w-[19px]" />
    </button>
  );
  const sessionCrumb = (
    <span className="font-semibold text-ink-900">Session {note.session_number ?? ""}</span>
  );
  const sep = (
    <li
      aria-hidden
      className="mx-1 h-1.5 w-1.5 rotate-45 border-r-[1.5px] border-t-[1.5px] border-ink-500 opacity-60"
    />
  );
  const crumb =
    "inline-flex items-center gap-1.5 rounded-[7px] px-1.5 py-1 hover:bg-surface-bg hover:text-ink-900";
  const header = (
    <header className="flex min-h-[56px] flex-wrap items-center gap-x-3.5 gap-y-1.5 px-4 py-2.5 sm:flex-nowrap sm:px-5">
      {/* On its own page the page's breadcrumbs and the side rail (history, new
          session, back) do this; only the overlay needs its own trail. */}
      {inline ? (
        // What is open, said plainly: the session and where it stands.
        <p className="min-w-0 flex-1 truncate text-[13.5px] text-ink-500">
          <span className="font-semibold text-ink-900">
            {view === "history"
              ? "Session history"
              : view === "past"
                ? "Earlier session"
                : note?.session_number
                  ? `Session ${note.session_number}`
                  : "New session"}
          </span>
          {view === "chat" && (
            <>
              {" · "}
              {signed
                ? "Signed"
                : !begun
                  ? "Not started"
                  : step < count
                    ? `Question ${step + 1} of ${count}`
                    : stepLabel(config, step)}
            </>
          )}
        </p>
      ) : (
        <nav
          aria-label="Breadcrumb"
          className="min-w-0 flex-1 basis-full overflow-x-auto sm:basis-auto"
        >
          <ol className="flex items-center whitespace-nowrap text-[13.5px] text-ink-500">
            {/* On its own page the page's breadcrumbs lead back; only the overlay needs this. */}
            {!inline && (
              <>
                <li>
                  <button
                    type="button"
                    onClick={onClose}
                    className={crumb}
                    title={`Back to ${backLabel}`}
                  >
                    <ArrowLeft className="h-[15px] w-[15px]" />
                    <span className="hidden sm:inline">{backLabel}</span>
                  </button>
                </li>
                {sep}
              </>
            )}
            <li>
              <button
                type="button"
                onClick={() => setView("history")}
                aria-current={view === "history" ? "page" : undefined}
                className={`${crumb} ${view === "history" ? "font-semibold text-ink-900" : ""}`}
              >
                Psychotherapy
              </button>
            </li>
            {view !== "history" && sep}
            {view === "past" && (
              <li>
                <span aria-current="page" className="px-1.5 font-semibold text-ink-900">
                  Earlier session
                </span>
              </li>
            )}
            {view !== "history" && view !== "past" && (
              <li>
                <button
                  type="button"
                  onClick={() => setView("chat")}
                  aria-current={view === "chat" && !begun ? "page" : undefined}
                  className={crumb}
                >
                  {sessionCrumb}
                </button>
              </li>
            )}
            {view === "chat" && begun && !example && (
              <>
                {sep}
                <StepMenu config={config} note={note} step={step} signed={signed} onJump={jump} />
              </>
            )}
            {view === "chat" && example && (
              <>
                {sep}
                <li>
                  <span aria-current="page" className="px-1.5 font-semibold text-priority-orange">
                    Example
                  </span>
                </li>
              </>
            )}
            {view === "client" && (
              <>
                {sep}
                <li>
                  <span aria-current="page" className="px-1.5 font-semibold text-ink-900">
                    Client file
                  </span>
                </li>
              </>
            )}
            {view === "audit" && (
              <>
                {sep}
                <li>
                  <span aria-current="page" className="px-1.5 font-semibold text-ink-900">
                    Audit trail
                  </span>
                </li>
              </>
            )}
            {view === "self-assessment" && (
              <>
                {sep}
                <li>
                  <span aria-current="page" className="px-1.5 font-semibold text-ink-900">
                    Self-assessment
                  </span>
                </li>
              </>
            )}
            {view === "supervision" && (
              <>
                {sep}
                <li>
                  <button
                    type="button"
                    onClick={() => setView("self-assessment")}
                    className={crumb}
                  >
                    Self-assessment
                  </button>
                </li>
                {sep}
                <li>
                  <span aria-current="page" className="px-1.5 font-semibold text-ink-900">
                    Supervision
                  </span>
                </li>
              </>
            )}
          </ol>
        </nav>
      )}
      {view === "chat" && !example && (
        <div
          className="flex gap-[3px]"
          aria-label={`Session progress — ${signed ? "signed" : !begun ? "not started" : step < count ? `question ${step + 1} of ${count}` : stepLabel(config, step)}`}
          role="group"
        >
          {segments}
        </div>
      )}
      {inline && (
        <ActionsMenu view={view} setView={setView} onApproaches={() => setLibraryOpen(true)} />
      )}
      {noteToggle}
    </header>
  );

  const dictationOn = mode === "dictate" && config.dictation_enabled;
  const dictState: DictationState = dict.error
    ? "error"
    : speaking
      ? "speaking"
      : dict.countdown !== null
        ? "countdown"
        : dict.listening
          ? "listening"
          : dict.paused
            ? "paused"
            : "idle";
  const composed = join(draft, dict.finalText, dict.interim);
  const activeQuestion = editKey
    ? config.questions.find((item) => item.key === editKey)
    : config.questions.at(step);
  const questionsDone = step >= review && !editKey && !awaitingReason;
  const placeholder = awaitingReason
    ? "Reason safety was not assessed…"
    : editKey
      ? "Edit your answer…"
      : step === safety
        ? "Type yes, no or not assessed, or use the buttons above…"
        : dictationOn
          ? "Your dictated answer appears here…"
          : "Answer in your own words…";
  const modeMenu = (
    <ModeMenu
      config={config}
      mode={dictationOn ? "dictate" : "type"}
      setMode={setMode}
      language={language}
      setLanguage={setLanguage}
      voice={voice}
      setVoice={setVoice}
    />
  );
  const finishDictation = () => {
    const text = composed;
    quiet();
    if (text.trim()) void submit(text, "DICTATED");
  };
  // With every question answered the box has nothing to take: answers are
  // changed with Edit under each one, and the note is reviewed on the right.
  const composer = questionsDone ? null : activeQuestion?.kind === "PARTICIPANTS" ? (
    <ParticipantComposer
      key={activeQuestion.key}
      question={activeQuestion}
      options={note.participant_options}
      answer={note.answers[activeQuestion.key]}
      disabled={locked}
      busy={busy}
      editing={!!editKey}
      onCancelEdit={() => {
        setEditKey(null);
        setDraft("");
      }}
      onSave={(ids, nonePresent) => void submitParticipants(ids, nonePresent)}
    />
  ) : (
    <Composer
      value={composed}
      onChange={(v) => {
        dict.reset();
        setDraft(v);
      }}
      onSend={() => void submit(composed, dictationOn ? "DICTATED" : "TYPED")}
      placeholder={placeholder}
      disabled={locked || busy || questionsDone}
      mode={dictationOn ? "dictate" : "type"}
      modeMenu={modeMenu}
      editing={editKey ? (activeQuestion?.title ?? "previous answer") : null}
      onCancelEdit={() => {
        setEditKey(null);
        setDraft("");
      }}
      focusSignal={focusSignal}
      hint={
        dictationOn
          ? "Questions are read aloud. Say “next question” when you finish, or pause and it moves on."
          : ""
      }
      dictation={
        dictationOn
          ? {
              state: dictState,
              countdown: dict.countdown,
              error: dict.error,
              safety: safetyListening,
              done: questionsDone,
              onRepeat: repeatQuestion,
              onPause: () => {
                stopSpeaking();
                setSpeaking(false);
                dict.pause();
              },
              onDone: finishDictation,
              onStop: finishDictation,
              onSkip: () => {
                stopSpeaking();
                setSpeaking(false);
                if (step <= safety && config.questions.at(step)?.kind !== "PARTICIPANTS")
                  dict.start();
              },
              onSwitch: () => {
                dict.setError(null);
                setMode("type");
              },
              onMic: () => {
                stopSpeaking();
                setSpeaking(false);
                dict.start();
              },
            }
          : null
      }
    />
  );

  const focus = sessionFacts(note.session).slice(3);
  const focusList = (
    <dl className="grid gap-x-4 gap-y-2 text-[13px] sm:grid-cols-[auto_1fr]">
      {focus.map((fact) => (
        <div key={fact.label} className="contents">
          <dt className="text-ink-500">{fact.label}</dt>
          <dd
            className={`whitespace-pre-line ${fact.value === "Not recorded" ? "text-ink-400" : "text-ink-900"}`}
          >
            {fact.value}
          </dd>
        </div>
      ))}
    </dl>
  );

  const welcome = (
    <div className="flex flex-1 flex-col overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[560px] flex-col gap-4 px-5 py-8">
        <section className="rounded-2xl border border-surface-border bg-surface-card shadow-sm">
          <header className="border-b border-surface-border px-6 py-5">
            <h2 className="text-[19px] font-semibold text-ink-900">Ready to begin</h2>
          </header>
          <div className="flex flex-col gap-5 px-6 py-5">
            <div className="rounded-xl bg-surface-bg px-4 py-3">
              <p className={`${FIELD_LABEL} mb-2`}>Session focus</p>
              {focusList}
            </div>
            {note.session.session_type === "FAMILY" ? (
              <label className="flex flex-col gap-1.5">
                <span className={FIELD_LABEL}>Session date and start time</span>
                <input
                  type="datetime-local"
                  value={startAtText}
                  aria-describedby="psy-date-error"
                  aria-invalid={!!dateError}
                  disabled={locked}
                  onChange={(e) => {
                    setStartAtText(e.target.value);
                    setDateError("");
                  }}
                  className={`${INPUT} ${dateError ? "border-priority-red" : ""}`}
                />
              </label>
            ) : (
              <label className="flex flex-col gap-1.5">
                <span className={FIELD_LABEL}>Session date</span>
                <input
                  type="text"
                  inputMode="numeric"
                  placeholder="dd/mm/yyyy"
                  maxLength={10}
                  value={dateText}
                  aria-describedby="psy-date-error"
                  aria-invalid={!!dateError}
                  disabled={locked}
                  onChange={(e) => {
                    let v = e.target.value.replace(/[^\d/]/g, "").replace(/\/{2,}/g, "/");
                    const typing = v.length > dateText.length;
                    if (typing && (/^\d{2}$/.test(v) || /^\d{1,2}\/\d{2}$/.test(v))) v += "/";
                    setDateText(v.slice(0, 10));
                    setDateError("");
                  }}
                  onBlur={() => void commitDate()}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void commitDate();
                    }
                  }}
                  className={`${INPUT} max-w-[180px] tabular-nums ${dateError ? "border-priority-red" : ""}`}
                />
              </label>
            )}
            {dateError && (
              <span
                id="psy-date-error"
                role="status"
                className="-mt-3 text-[12.5px] text-priority-red"
              >
                {dateError}
              </span>
            )}
            <div className="flex items-stretch gap-2">
              <button
                type="button"
                disabled={locked}
                onClick={() => void beginSession()}
                className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-brand-green px-4 py-3 text-[15px] font-semibold text-on-primary hover:opacity-95 disabled:opacity-50"
              >
                {dictationOn ? (
                  <Mic className="h-4 w-4" aria-hidden />
                ) : (
                  <Keyboard className="h-4 w-4" aria-hidden />
                )}
                Begin session
              </button>
              {modeMenu}
            </div>
            <p className="-mt-2 text-[12.5px] text-ink-500">
              {dictationOn
                ? "Questions are read aloud and answered by voice."
                : "Questions appear one at a time and are answered by typing."}
              {!config.dictation_enabled && " Dictation is off for this organisation."}
            </p>
          </div>
          <footer className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-surface-border px-6 py-3.5">
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-[13px] font-medium text-ink-700 hover:text-brand-green-dark"
              onClick={() => setView("client")}
            >
              <User className="h-4 w-4" aria-hidden /> Open client file
            </button>
            <button
              type="button"
              className="text-[13px] font-medium text-ink-700 hover:text-brand-green-dark"
              onClick={() => {
                quiet();
                setExample(true);
                if (wide) setPanel("open");
              }}
            >
              Try an example session
            </button>
          </footer>
        </section>
      </div>
    </div>
  );

  // Inline, the Session tab leads back; full-screen, each view has its own link.
  const backToSession = inline ? undefined : () => setView("chat");
  let centre: ReactNode;
  if (view === "history") {
    centre = (
      <SessionHistory
        note={note}
        notes={notes}
        questionCount={config.questions.length}
        onBack={backToSession}
        onOpenCurrent={() => setView("chat")}
        onOpenPast={(id) => {
          setPastId(id);
          setView("past");
        }}
        onNew={() => void newSession()}
      />
    );
  } else if (view === "past" && pastId) {
    centre = <PastNote config={config} id={pastId} onBack={() => setView("history")} />;
  } else if (view === "client") {
    centre = <ClientFile note={note} notes={notes} onBack={backToSession} />;
  } else if (view === "audit") {
    centre = <AuditTrail note={note} onBack={backToSession} />;
  } else if (view === "self-assessment") {
    centre = (
      <SelfAssessmentPage
        config={config}
        note={note}
        save={saveSelfAssessment}
        onClose={closeReflectionView}
        onRequestSupervision={openSupervision}
      />
    );
  } else if (view === "supervision") {
    centre = (
      <SupervisionRequestPage
        config={config}
        note={note}
        save={saveSelfAssessment}
        onBack={() => setView("self-assessment")}
        onClose={closeReflectionView}
      />
    );
  }

  const thread = example ? (
    <ExampleThread config={config} onLeave={() => setExample(false)} />
  ) : (
    <Thread
      config={config}
      note={note}
      step={step}
      editing={editKey}
      acks={acks}
      busy={busy}
      reviewExtras={
        note.status === "DRAFT" && note.is_author ? (
          <SessionExtras note={note} patientId={patientId} save={save} />
        ) : null
      }
      h={{
        onReview: (key) => void save({ resolve_detection: { key } }),
        onModel: (code, include) =>
          void save({ model_decision: { code, decision: include ? "INCLUDE" : "EXCLUDE" } }),
        onGoal: (index: number, decision: GoalDecision) =>
          void save({ goal_link: { goal_index: index, decision } }),
        onChange: (key: string, decision: ChangeDecision) =>
          void save({ change_link: { key, decision } }),
        onSafety: (answer) => void chooseSafety(answer),
        onOpenRisk: () => setSafetyOpen(true),
        onOpenNotes: openNotes,
      }}
    />
  );

  const ICON =
    "grid h-8 w-8 place-items-center rounded-[9px] text-ink-500 hover:bg-surface-bg hover:text-ink-900";
  const panelControls = wide ? (
    <>
      {panel === "expanded" ? (
        <button
          type="button"
          className={ICON}
          aria-label="Exit full width"
          title="Exit full width"
          onClick={() => setPanel("open")}
        >
          <Minimize2 className="h-4 w-4" />
        </button>
      ) : (
        <button
          type="button"
          className={ICON}
          aria-label="Expand"
          title="Expand"
          onClick={() => setPanel("expanded")}
        >
          <Maximize2 className="h-4 w-4" />
        </button>
      )}
      <button
        type="button"
        className={ICON}
        aria-label="Hide note"
        title="Hide note"
        onClick={() => setPanel("closed")}
      >
        <PanelRightClose className="h-4 w-4" />
      </button>
    </>
  ) : (
    <>
      <button
        type="button"
        className={ICON}
        aria-label={full ? "Exit full width" : "Expand"}
        title={full ? "Exit full width" : "Expand"}
        onClick={() => setFull((f) => !f)}
      >
        {full ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
      </button>
      <button
        type="button"
        className={ICON}
        aria-label="Hide note"
        title="Hide note"
        onClick={() => setNotesOpen(false)}
      >
        <PanelRightClose className="h-4 w-4" />
      </button>
    </>
  );
  const notePanel = (
    <NotePanel
      config={config}
      note={note}
      save={save}
      organise={organise}
      sign={sign}
      amend={amend}
      controls={panelControls}
      example={example}
      busy={busy}
      onEditAnswer={editAnswer}
      onSelfAssessment={note.session.session_type === "FAMILY" ? undefined : openSelfAssessment}
      patientId={patientId}
    />
  );

  return (
    <>
      {!inline && (
        <nav
          aria-label="Workspace"
          className="flex w-14 flex-shrink-0 flex-col items-center gap-1.5 border-r border-surface-border bg-surface-card py-3 sm:w-16"
        >
          <RailButton label={`Back to ${backLabel}`} onClick={onClose}>
            <ArrowLeft className="h-5 w-5" />
          </RailButton>
          <div
            aria-hidden
            className="mb-3 grid h-[34px] w-[34px] place-items-center rounded-[9px] bg-brand-green font-display text-[19px] font-semibold text-on-primary"
          >
            C
          </div>
          <RailButton label="New session" onClick={() => void newSession()}>
            <Plus className="h-5 w-5" />
          </RailButton>
          <RailButton
            label="Chat · session history"
            current={view === "history" || view === "past"}
            onClick={() => setView("history")}
          >
            <MessageSquare className="h-5 w-5" />
          </RailButton>
          <RailButton
            label="Client file"
            current={view === "client"}
            onClick={() => setView("client")}
          >
            <User className="h-5 w-5" />
          </RailButton>
          <RailButton label="Therapy approaches" onClick={() => setLibraryOpen(true)}>
            <Layers className="h-5 w-5" />
          </RailButton>
          <RailButton
            label="Audit trail"
            current={view === "audit"}
            onClick={() => setView("audit")}
          >
            <Clock className="h-5 w-5" />
          </RailButton>
        </nav>
      )}

      {!(wide && panel === "expanded") && (
        <section className="flex min-w-0 flex-1 flex-col" aria-label="Session">
          {header}
          {view === "chat" && (begun || example) && (
            // While questions run the focus folds to one line, open on demand.
            <details className="group border-b border-surface-border px-4 py-1.5 text-[12.5px] sm:px-5">
              <summary className="flex cursor-pointer list-none items-center gap-2 text-ink-500 [&::-webkit-details-marker]:hidden">
                <span className="font-semibold uppercase tracking-[.08em] text-[11px]">
                  Session focus
                </span>
                <span className="min-w-0 flex-1 truncate text-ink-700 group-open:hidden">
                  {focus.map((f) => f.value).join(" · ")}
                </span>
                <span aria-hidden className="text-ink-400 group-open:rotate-180">
                  ▾
                </span>
              </summary>
              <div className="pb-1 pt-2">{focusList}</div>
            </details>
          )}
          {error && (
            <div className="px-4 pt-2">
              <ErrorNote>{error}</ErrorNote>
            </div>
          )}
          {centre ? (
            <div className="min-h-0 flex-1 overflow-y-auto">{centre}</div>
          ) : !begun && !example ? (
            welcome
          ) : (
            <>
              <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
                <div className="mx-auto flex w-full max-w-[760px] flex-col pt-4 sm:pt-5">
                  <div className="px-4 pb-4 sm:px-6">{thread}</div>
                  {!example && !signed && note.is_author && (
                    <div className="sticky bottom-0 bg-surface-bg">{composer}</div>
                  )}
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {wide && (panel === "open" || panel === "expanded") && (
        <aside
          aria-label={
            note.session.session_type === "FAMILY" ? "Family psychotherapy note" : "Therapy note"
          }
          className={`min-h-0 min-w-0 border-l border-surface-border ${panel === "expanded" ? "flex-1" : "w-3/5 flex-shrink-0"}`}
        >
          {notePanel}
        </aside>
      )}
      {wide && panel === "min" && (
        <aside
          aria-label={
            note.session.session_type === "FAMILY"
              ? "Family psychotherapy note (minimised)"
              : "Therapy note (minimised)"
          }
          className="flex w-[52px] flex-shrink-0 flex-col items-center gap-2.5 border-l border-surface-border bg-surface-card py-3"
        >
          <button
            type="button"
            className={ICON}
            onClick={() => setPanel("open")}
            aria-label="Restore note"
            title="Restore"
          >
            <PanelRightOpen className="h-4 w-4" />
          </button>
          <button
            type="button"
            className={ICON}
            onClick={() => setPanel("expanded")}
            aria-label="Expand note"
            title="Expand"
          >
            <Maximize2 className="h-4 w-4" />
          </button>
          <span
            aria-hidden
            className={`h-[7px] w-[7px] rounded-full ${signed ? "bg-brand-green" : "bg-priority-orange"}`}
          />
          <span className="rotate-180 text-[12.5px] font-semibold tracking-[.04em] text-ink-500 [writing-mode:vertical-rl]">
            {note.session.session_type === "FAMILY" ? "Family note" : "Therapy note"} ·{" "}
            {signed ? "Signed" : "Draft"}
          </span>
        </aside>
      )}
      {!wide && notesOpen && (
        <>
          <div
            className="fixed inset-0 z-[104] bg-surface-scrim"
            onClick={() => setNotesOpen(false)}
          />
          <aside
            ref={slideOver}
            role="dialog"
            aria-modal="true"
            aria-label={
              note.session.session_type === "FAMILY" ? "Family psychotherapy note" : "Therapy note"
            }
            className={`fixed inset-y-0 right-0 z-[105] w-full shadow-md ${full ? "" : "max-w-[520px]"}`}
          >
            {notePanel}
          </aside>
        </>
      )}

      {safetyOpen && (
        <SafetyModal config={config} note={note} onClose={closeSafety} onSave={save} />
      )}
      {assessmentPrompt && note.session.session_type !== "FAMILY" && (
        <SelfAssessmentPrompt
          intro={config.self_assessment.intro}
          onStart={() => {
            setAssessmentPrompt(false);
            openSelfAssessment();
          }}
          onSkip={() => setAssessmentPrompt(false)}
        />
      )}
      {libraryOpen && (
        <ApproachesDialog
          onClose={() => setLibraryOpen(false)}
          onChanged={() => {
            if (accessToken)
              getPsyNote(accessToken, note.id)
                .then(setNote)
                .catch(() => undefined);
          }}
        />
      )}
      {toast && (
        <div
          role="status"
          className="fixed bottom-24 left-1/2 z-[130] -translate-x-1/2 rounded-md bg-ink-900 px-3 py-1.5 text-[12.5px] text-surface-card shadow-md"
        >
          {toast}
        </div>
      )}
    </>
  );
}
