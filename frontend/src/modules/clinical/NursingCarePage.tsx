import { AutoResizeTextarea } from "../care/shared/AutoResizeTextarea";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { usePatientContext } from "../../clinical/usePatientContext";
import {
  addNursingNote,
  administerMarEntry,
  getPsychiatricReviewRequest,
  listAdmissions,
  listMarEntries,
  listNursingNotes,
  requestPsychiatricReview,
  scheduleMarEntry,
  type Admission,
  type MarStatus,
  type MedicationAdministration,
  type NursingNote,
  type PsychiatricReviewRequest,
} from "../../lib/ipdApi";
import { ErrorNote, PageHeader } from "../care/shared/ui";
import { getPlanWorkspace, type PlanWorkspace } from "../../lib/carePathwayApi";
import { NursingCarePlan } from "../care/record/plan/NursingCarePlan";
import { formErrorSummary } from "../../lib/formErrors";
import { ClientPicker } from "../../clinical/ClientPicker";
import { ClientContext } from "../../clinical/ClientContext";
import { Pager } from "../../components/Pager";
import { AdmissionDayCard } from "./AdmissionDayCard";
import { ShiftHandoverPanel } from "./ShiftHandoverPanel";
import { TabBar } from "../care/shared/TabBar";

// The server pages MAR entries and nursing notes (REST_FRAMEWORK PAGE_SIZE).
const NURSING_PAGE_SIZE = 25;

const FIELD_CLASS =
  "rounded-sm border border-surface-border bg-surface-card px-3 py-2 text-sm text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green";
const LABEL_CLASS = "flex flex-col gap-1.5 text-sm font-medium text-ink-700";
const BUTTON_CLASS =
  "rounded-md bg-brand-green px-4 py-2 text-sm font-semibold text-on-primary shadow-sm hover:bg-brand-green-dark active:scale-[0.98] disabled:opacity-60 disabled:active:scale-100 transition-all duration-150";

const MAR_TINT: Record<MarStatus, string> = {
  SCHEDULED: "bg-status-amber-tint text-status-amber",
  ADMINISTERED: "bg-brand-green-tint text-brand-green-dark",
  MISSED: "bg-status-red-tint text-status-red",
  REFUSED: "bg-status-red-tint text-status-red",
};

/**
 * Psychiatric Nursing — electronic MAR + nursing notes for the client's
 * active admission — docs/07-CLINICAL-MODULES-SPEC.md §7.7. Backend
 * (MedicationAdministration/NursingNote) already existed with zero
 * frontend before this.
 */
export function NursingCarePage() {
  const [planWs, setPlanWs] = useState<{ patientId: string; ws: PlanWorkspace } | null>(null);
  const { accessToken } = useAuth();
  const { selected } = usePatientContext();

  const [admission, setAdmission] = useState<Admission | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [marEntries, setMarEntries] = useState<MedicationAdministration[]>([]);
  // The MAR entry whose dose is being recorded: one request per entry, so a
  // double-tap can't send Administered twice, or Administered then Refused.
  const [recordingEntryId, setRecordingEntryId] = useState<string | null>(null);
  const [notes, setNotes] = useState<NursingNote[]>([]);
  const [marCount, setMarCount] = useState(0);
  const [notesCount, setNotesCount] = useState(0);
  // Each list's page belongs to the admission it was chosen on, so another client starts at 1.
  const [marPaging, setMarPaging] = useState({ admissionId: "", page: 1 });
  const [notesPaging, setNotesPaging] = useState({ admissionId: "", page: 1 });
  const [reviewRequest, setReviewRequest] = useState<PsychiatricReviewRequest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pageFor = (paging: { admissionId: string; page: number }, admissionId: string) =>
    paging.admissionId === admissionId ? paging.page : 1;
  const marPage = admission ? pageFor(marPaging, admission.id) : 1;
  const notesPage = admission ? pageFor(notesPaging, admission.id) : 1;

  useEffect(() => {
    if (!accessToken || !selected) return;
    let cancelled = false;
    getPlanWorkspace(accessToken, selected.patientId)
      .then((w) => !cancelled && setPlanWs({ patientId: selected.patientId, ws: w }))
      .catch(() => !cancelled && setError("Couldn't load the nursing care plan."));
    return () => {
      cancelled = true;
    };
  }, [accessToken, selected]);

  const [scheduledTime, setScheduledTime] = useState("");
  const [tab, setTab] = useState<"today" | "medicines" | "notes" | "plan">("today");
  const [shift, setShift] = useState<"DAY" | "NIGHT">("DAY");
  const [noteText, setNoteText] = useState("");

  const refresh = async () => {
    if (!accessToken || !selected) return;
    const admissions = await listAdmissions(accessToken, { patient: selected.patientId });
    const active = admissions.results.find(
      (a) => a.patient === selected.patientId && ["ADMITTED", "TRANSFERRED"].includes(a.status),
    );
    setAdmission(active ?? null);
    if (active) {
      const [mar, noteRes, review] = await Promise.all([
        listMarEntries(accessToken, active.id, pageFor(marPaging, active.id)),
        listNursingNotes(accessToken, active.id, pageFor(notesPaging, active.id)),
        getPsychiatricReviewRequest(accessToken, active.id),
      ]);
      setMarEntries(mar.results);
      setMarCount(mar.count);
      setNotes(noteRes.results);
      setNotesCount(noteRes.count);
      setReviewRequest(review);
    } else {
      setMarEntries([]);
      setNotes([]);
      setReviewRequest(null);
    }
  };

  useEffect(() => {
    if (!accessToken || !selected) return;
    // A slower answer for a client no longer selected must never land on screen.
    let stale = false;
    listAdmissions(accessToken, { patient: selected.patientId })
      .then(async (admissions) => {
        if (stale) return;
        const active = admissions.results.find(
          (a) => a.patient === selected.patientId && ["ADMITTED", "TRANSFERRED"].includes(a.status),
        );
        if (!active) {
          setAdmission(null);
          setMarEntries([]);
          setNotes([]);
          setReviewRequest(null);
          setLoadedFor(selected.patientId);
          return;
        }
        const [mar, noteRes, review] = await Promise.all([
          listMarEntries(accessToken, active.id, pageFor(marPaging, active.id)),
          listNursingNotes(accessToken, active.id, pageFor(notesPaging, active.id)),
          getPsychiatricReviewRequest(accessToken, active.id),
        ]);
        if (stale) return;
        setAdmission(active);
        setMarEntries(mar.results);
        setMarCount(mar.count);
        setNotes(noteRes.results);
        setNotesCount(noteRes.count);
        setReviewRequest(review);
        setLoadedFor(selected.patientId);
      })
      .catch(() => {
        if (stale) return;
        setError("Couldn't load nursing records.");
        setLoadedFor(null);
      });
    return () => {
      stale = true;
    };
  }, [accessToken, selected, marPaging, notesPaging]);

  if (!selected) {
    return <ClientPicker action="record medication administration for" />;
  }

  if (loadedFor !== selected.patientId) {
    return error ? <ErrorNote>{error}</ErrorNote> : <p className="text-ink-500">Loading…</p>;
  }

  if (!admission) {
    return (
      <p className="text-ink-500">
        {selected.patientName} has no active admission. Start one from{" "}
        <Link to="/clinical/inpatient" className="font-semibold text-brand-green hover:underline">
          Inpatient Admissions
        </Link>
        .
      </p>
    );
  }

  const schedule = async () => {
    if (!accessToken || !scheduledTime) return;
    setBusy(true);
    setError(null);
    try {
      await scheduleMarEntry(accessToken, {
        admission: admission.id,
        scheduled_time: new Date(scheduledTime).toISOString(),
      });
      setScheduledTime("");
      refresh();
    } catch {
      setError("Couldn't schedule the MAR entry.");
    } finally {
      setBusy(false);
    }
  };

  const administer = async (entryId: string, status: MarStatus) => {
    if (!accessToken || recordingEntryId) return;
    setError(null);
    setRecordingEntryId(entryId);
    try {
      await administerMarEntry(accessToken, entryId, status);
      refresh();
    } catch (err) {
      // e.g. a controlled drug needs a witness, a PRN dose an indication, a
      // declined dose a reason: record those on the client record's MAR.
      setError(
        formErrorSummary(err, "Couldn't record the dose.") +
          " Doses that need a witness, indication or reason are recorded on the client record's MAR.",
      );
    } finally {
      setRecordingEntryId(null);
    }
  };

  const addNote = async () => {
    if (!accessToken || !noteText.trim()) return;
    setBusy(true);
    try {
      await addNursingNote(accessToken, { admission: admission.id, shift, note: noteText });
      setNoteText("");
      refresh();
    } catch {
      setError("Couldn't save the nursing note.");
    } finally {
      setBusy(false);
    }
  };

  const requestReview = async () => {
    if (!accessToken || !admission) return;
    setBusy(true);
    setError(null);
    try {
      setReviewRequest(await requestPsychiatricReview(accessToken, admission.id));
    } catch (err) {
      setError(formErrorSummary(err, "Couldn't request the psychiatrist review."));
    } finally {
      setBusy(false);
    }
  };

  const reviewInProgress =
    reviewRequest?.status === "INITIATED" || reviewRequest?.status === "PENDING";

  return (
    <div className="flex flex-col gap-6 animate-fade-in">
      <ClientContext />
      <PageHeader
        eyebrow="Psychiatric Nursing"
        title="Nursing care"
        subtitle={selected.patientName}
      />

      <TabBar
        label="Nursing care"
        value={tab}
        onChange={setTab}
        tabs={[
          { key: "today", label: "Today" },
          { key: "medicines", label: "Medicines" },
          { key: "notes", label: "Notes & handover" },
          { key: "plan", label: "Nursing care plan" },
        ]}
      />

      {tab === "today" && (
        <>
          <AdmissionDayCard key={`day-${admission.id}`} admissionId={admission.id} />
          <div className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
            <h2 className="mb-2 font-display text-base font-semibold text-ink-900">
              Psychiatrist review
            </h2>
            <p className="mb-4 text-sm text-ink-500">
              Request a review from Psychiatry. The SBAR handover is generated from the client
              record and sent to the psychiatrist’s “Needs my decision” inbox.
            </p>
            {reviewRequest && (
              <p className="mb-3 text-sm text-ink-700">
                {reviewRequest.status === "INITIATED"
                  ? "Review requested"
                  : reviewRequest.status === "PENDING"
                    ? `Review in progress${reviewRequest.assignee_name ? ` with ${reviewRequest.assignee_name}` : ""}`
                    : `Review completed${reviewRequest.outcome_label ? ` — ${reviewRequest.outcome_label}` : ""}`}
              </p>
            )}
            <button
              type="button"
              disabled={busy || Boolean(reviewInProgress)}
              className={BUTTON_CLASS}
              onClick={() => void requestReview()}
            >
              {reviewRequest?.status === "INITIATED"
                ? "Review requested"
                : reviewRequest?.status === "PENDING"
                  ? "Review in progress"
                  : reviewRequest?.status === "COMPLETED"
                    ? "Request another review (SBAR)"
                    : "Request psychiatrist review (SBAR)"}
            </button>
          </div>
        </>
      )}

      {tab === "medicines" && (
        <>
          <div className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
            <h2 className="mb-4 font-display text-base font-semibold text-ink-900">
              Medication Administration Record
            </h2>
            <div className="mb-4 flex flex-wrap items-end gap-3">
              <label className={LABEL_CLASS}>
                Schedule time
                <input
                  type="datetime-local"
                  className={FIELD_CLASS}
                  value={scheduledTime}
                  onChange={(e) => setScheduledTime(e.target.value)}
                />
              </label>
              <button
                type="button"
                disabled={busy || !scheduledTime}
                className={BUTTON_CLASS}
                onClick={schedule}
              >
                Schedule
              </button>
            </div>
            {marCount > 0 && (
              <div className="flex justify-end">
                <Pager
                  page={marPage}
                  pageSize={NURSING_PAGE_SIZE}
                  total={marCount}
                  shown={marEntries.length}
                  onPage={(page) => setMarPaging({ admissionId: admission.id, page })}
                />
              </div>
            )}
            {marEntries.length === 0 && <p className="text-sm text-ink-500">No MAR entries yet.</p>}
            {marEntries.map((entry) => (
              <div
                key={entry.id}
                className="flex flex-wrap items-center gap-3 border-t border-surface-bg py-2.5 transition-colors duration-150 first:border-t-0 hover:bg-brand-green-tint-2"
              >
                <span className="flex-1 text-sm text-ink-700">
                  {new Date(entry.scheduled_time).toLocaleString([], {
                    dateStyle: "medium",
                    timeStyle: "short",
                  })}
                </span>
                <span
                  className={`rounded-full px-2.5 py-1 text-[10px] font-semibold ${MAR_TINT[entry.status]}`}
                >
                  {entry.status}
                </span>
                {entry.status === "SCHEDULED" && (
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      className="rounded-sm border border-surface-border px-2 py-1 text-[11px] font-semibold text-ink-700 hover:bg-brand-green-tint-2"
                      disabled={recordingEntryId !== null}
                      onClick={() => administer(entry.id, "ADMINISTERED")}
                    >
                      Administered
                    </button>
                    <button
                      type="button"
                      className="rounded-sm border border-surface-border px-2 py-1 text-[11px] font-semibold text-status-red hover:bg-status-red-tint"
                      disabled={recordingEntryId !== null}
                      onClick={() => administer(entry.id, "REFUSED")}
                    >
                      Refused
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </>
      )}

      {tab === "notes" && (
        <>
          <ShiftHandoverPanel key={`handover-${admission.id}`} admissionId={admission.id} />
          <div className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
            <h2 className="mb-4 font-display text-base font-semibold text-ink-900">
              Nursing Notes
            </h2>
            <div className="mb-4 flex flex-wrap items-end gap-3">
              <label className={LABEL_CLASS}>
                Shift
                <select
                  className={FIELD_CLASS}
                  value={shift}
                  onChange={(e) => setShift(e.target.value as "DAY" | "NIGHT")}
                >
                  <option value="DAY">Day</option>
                  <option value="NIGHT">Night</option>
                </select>
              </label>
              <label className={`${LABEL_CLASS} w-full sm:w-auto sm:flex-1`}>
                Note
                <AutoResizeTextarea
                  rows={2}
                  value={noteText}
                  onChange={(e) => setNoteText(e.target.value)}
                />
              </label>
              <button
                type="button"
                disabled={busy || !noteText.trim()}
                className={BUTTON_CLASS}
                onClick={addNote}
              >
                Add note
              </button>
            </div>
            {notesCount > 0 && (
              <div className="flex justify-end">
                <Pager
                  page={notesPage}
                  pageSize={NURSING_PAGE_SIZE}
                  total={notesCount}
                  shown={notes.length}
                  onPage={(page) => setNotesPaging({ admissionId: admission.id, page })}
                />
              </div>
            )}
            {notes.length === 0 && <p className="text-sm text-ink-500">No nursing notes yet.</p>}
            {notes.map((note) => (
              <div
                key={note.id}
                className="border-t border-surface-bg py-2.5 transition-colors duration-150 first:border-t-0 hover:bg-brand-green-tint-2"
              >
                <p className="text-sm text-ink-700">{note.note}</p>
                <p className="mt-1 text-xs text-ink-500">
                  {note.shift} shift · {new Date(note.recorded_at).toLocaleString()}
                </p>
              </div>
            ))}
          </div>
        </>
      )}

      {tab === "plan" && planWs?.patientId === selected.patientId && (
        <NursingCarePlan patientId={selected.patientId} ws={planWs.ws} />
      )}

      {error && (
        <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">{error}</p>
      )}
    </div>
  );
}
