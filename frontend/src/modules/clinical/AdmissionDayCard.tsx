import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  assignShiftNurse,
  getAdmissionDay,
  listShiftNurses,
  scheduleWardActivity,
  setWardActivityStatus,
  type AdmissionDay,
  type WardActivity,
} from "../../lib/handoverApi";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../care/shared/styles";
import { ErrorNote } from "../care/shared/ui";
import { useValueSets } from "../care/shared/useValueSets";
import { errorText } from "../care/triage/helpers";

const CARD = "rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm";
const ACTIVITY_VS = "ward-activity";
const SHIFTS: { code: "DAY" | "NIGHT"; label: string }[] = [
  { code: "DAY", label: "Day" },
  { code: "NIGHT", label: "Night" },
];

function time(value: string) {
  return new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function todayAt(hhmm: string) {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${hhmm}`;
}

/** Today for this inpatient (design: inpatient daily care schedule): the nurse on
 * each shift, the timed day — ward activities, medicines due, booked sessions —
 * and who delivers each care-plan action. Ward activities are marked done or not
 * done here; what was done is documented in the module that delivers it. */
export function AdmissionDayCard({ admissionId }: { admissionId: string }) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [day, setDay] = useState<AdmissionDay | null>(null);
  const [staff, setStaff] = useState<{ id: string; name: string }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => {
    if (!accessToken) return;
    Promise.all([
      getAdmissionDay(accessToken, admissionId),
      listShiftNurses(accessToken, admissionId),
    ])
      .then(([d, n]) => {
        setDay(d);
        setStaff(n.staff);
      })
      .catch((e) => setError(errorText(e, "Couldn't load today's schedule.")));
  }, [accessToken, admissionId]);
  useEffect(load, [load]);

  async function run(work: (token: string) => Promise<unknown>, failure: string) {
    if (!accessToken) return false;
    setError(null);
    try {
      await work(accessToken);
      load();
      return true;
    } catch (e) {
      setError(errorText(e, failure));
      return false;
    }
  }

  if (!day) {
    return (
      <div className={CARD}>
        <h2 className="mb-2 font-display text-base font-semibold text-ink-900">Today</h2>
        {error ? <ErrorNote>{error}</ErrorNote> : <p className="text-sm text-ink-500">Loading…</p>}
      </div>
    );
  }

  type Row =
    | { kind: "activity"; at: string; a: WardActivity }
    | { kind: "other"; id: string; at: string; what: string; detail: string };
  const rows: Row[] = [
    ...day.activities.map((a) => ({ kind: "activity" as const, at: a.scheduled_for, a })),
    ...day.medicines.map((m) => ({
      kind: "other" as const,
      id: `m${m.id}`,
      at: m.at,
      what: m.what,
      detail: m.status.toLowerCase(),
    })),
    ...day.sessions.map((s) => ({
      kind: "other" as const,
      id: `s${s.id}`,
      at: s.at,
      what: s.what,
      detail: s.with,
    })),
  ].sort((x, y) => x.at.localeCompare(y.at));

  return (
    <div className={CARD}>
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 className="font-display text-base font-semibold text-ink-900">Today</h2>
        {!adding && (
          <button
            type="button"
            className={`${BTN_GHOST} ${BTN_SM}`}
            onClick={() => setAdding(true)}
          >
            + Schedule an activity
          </button>
        )}
      </div>
      <ErrorNote>{error}</ErrorNote>

      <div className="mb-4 flex flex-wrap gap-4">
        {SHIFTS.map((s) => {
          const current = day.nurses.find((n) => n.shift === s.code);
          return (
            <label key={s.code} className="flex items-center gap-2 text-[13px]">
              <span className="font-semibold text-ink-900">{s.label} shift nurse</span>
              <select
                className={`${INPUT} !w-auto`}
                value={current?.nurse_id ?? ""}
                onChange={(e) =>
                  e.target.value &&
                  void run(
                    (t) =>
                      assignShiftNurse(t, admissionId, { shift: s.code, nurse: e.target.value }),
                    "Couldn't assign the nurse.",
                  )
                }
              >
                <option value="">— not assigned —</option>
                {staff.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          );
        })}
      </div>

      {adding && (
        <ScheduleForm
          staff={staff}
          actions={day.actions}
          onCancel={() => setAdding(false)}
          onSubmit={async (body) => {
            const ok = await run(
              (t) => scheduleWardActivity(t, admissionId, body),
              "Couldn't schedule the activity.",
            );
            if (ok) setAdding(false);
          }}
        />
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <h3 className={`${FIELD_LABEL} mb-2`}>Schedule</h3>
          {rows.length === 0 ? (
            <p className="text-sm text-ink-500">Nothing timed today.</p>
          ) : (
            <ul className="flex flex-col divide-y divide-surface-border">
              {rows.map((r) =>
                r.kind === "activity" ? (
                  <ActivityRow
                    key={r.a.id}
                    a={r.a}
                    label={r.a.activity_display || vs.label(ACTIVITY_VS, r.a.activity)}
                    onStatus={(status, reason) =>
                      run(
                        (t) => setWardActivityStatus(t, r.a.id, { status, reason }),
                        "Couldn't update the activity.",
                      )
                    }
                  />
                ) : (
                  <li key={r.id} className="flex gap-3 py-1.5 text-[13px]">
                    <span className="w-12 flex-none font-semibold text-ink-900">{time(r.at)}</span>
                    <span className="text-ink-900">
                      {r.what}
                      {r.detail && <span className="text-ink-500"> · {r.detail}</span>}
                    </span>
                  </li>
                ),
              )}
            </ul>
          )}
        </div>
        <div>
          <h3 className={`${FIELD_LABEL} mb-2`}>Care plan · who delivers</h3>
          {day.actions.length === 0 ? (
            <p className="text-sm text-ink-500">No open care-plan actions.</p>
          ) : (
            <ul className="flex flex-col gap-1.5">
              {day.actions.map((a) => (
                <li key={a.key || a.title} className="text-[13px] text-ink-900">
                  {a.title}
                  <span className="text-ink-500"> · {a.responsible || "no one named"}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

function ActivityRow({
  a,
  label,
  onStatus,
}: {
  a: WardActivity;
  label: string;
  onStatus: (status: "DONE" | "NOT_DONE" | "CANCELLED", reason?: string) => Promise<boolean>;
}) {
  const [reasonFor, setReasonFor] = useState<"NOT_DONE" | "CANCELLED" | null>(null);
  const [reason, setReason] = useState("");
  const closed = a.status !== "SCHEDULED";
  return (
    <li className="py-1.5 text-[13px]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="w-12 flex-none font-semibold text-ink-900">{time(a.scheduled_for)}</span>
        <span className={`flex-1 ${closed ? "text-ink-500" : "text-ink-900"}`}>
          {label}
          {a.detail && ` — ${a.detail}`}
          <span className="text-ink-500"> · {a.assignee}</span>
          {a.care_plan_title && <span className="text-ink-500"> · {a.care_plan_title}</span>}
        </span>
        {closed ? (
          <span className="text-[12px] font-semibold text-ink-500">
            {a.status_display}
            {a.status_reason ? ` — ${a.status_reason}` : ""}
          </span>
        ) : (
          !reasonFor && (
            <span className="flex gap-1.5">
              <button
                type="button"
                className={`${BTN} ${BTN_SM}`}
                onClick={() => void onStatus("DONE")}
              >
                Done
              </button>
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() => setReasonFor("NOT_DONE")}
              >
                Not done
              </button>
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() => setReasonFor("CANCELLED")}
              >
                Cancel
              </button>
            </span>
          )
        )}
      </div>
      {reasonFor && (
        <div className="mt-2 flex flex-wrap items-end gap-2 pl-[60px]">
          <label className="flex flex-1 flex-col gap-1">
            <span className={FIELD_LABEL}>Why?</span>
            <input className={INPUT} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button
            type="button"
            className={`${BTN} ${BTN_SM}`}
            disabled={reason.trim().length < 3}
            onClick={() => void onStatus(reasonFor, reason).then((ok) => ok && setReasonFor(null))}
          >
            Save
          </button>
          <button
            type="button"
            className={`${BTN_GHOST} ${BTN_SM}`}
            onClick={() => setReasonFor(null)}
          >
            Back
          </button>
        </div>
      )}
    </li>
  );
}

function ScheduleForm({
  staff,
  actions,
  onSubmit,
  onCancel,
}: {
  staff: { id: string; name: string }[];
  actions: AdmissionDay["actions"];
  onSubmit: (body: {
    activity: string;
    scheduled_for: string;
    assignee: string;
    detail?: string;
    care_plan_action?: string;
  }) => void;
  onCancel: () => void;
}) {
  const vs = useValueSets();
  const [activity, setActivity] = useState("");
  const [at, setAt] = useState("09:00");
  const [assignee, setAssignee] = useState("");
  const [detail, setDetail] = useState("");
  const [action, setAction] = useState("");
  const ready = activity && at && assignee && (activity !== "OTHER" || detail.trim().length >= 3);
  return (
    <form
      className="mb-4 grid grid-cols-1 gap-3 rounded-lg border border-surface-border bg-surface-bg p-4 sm:grid-cols-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready)
          onSubmit({
            activity,
            scheduled_for: todayAt(at),
            assignee,
            detail: detail || undefined,
            care_plan_action: action || undefined,
          });
      }}
    >
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>Time</span>
        <input type="time" className={INPUT} value={at} onChange={(e) => setAt(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>Activity</span>
        <select className={INPUT} value={activity} onChange={(e) => setActivity(e.target.value)}>
          <option value="">— choose —</option>
          {vs.options(ACTIVITY_VS).map((c) => (
            <option key={c.code} value={c.code}>
              {c.display}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>Assigned to</span>
        <select className={INPUT} value={assignee} onChange={(e) => setAssignee(e.target.value)}>
          <option value="">— choose —</option>
          {staff.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5">
        <span className={FIELD_LABEL}>Care-plan action</span>
        <select className={INPUT} value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">— none —</option>
          {actions
            .filter((a) => a.key)
            .map((a) => (
              <option key={a.key} value={a.key}>
                {a.title}
              </option>
            ))}
        </select>
      </label>
      <label className="flex flex-col gap-1.5 sm:col-span-4">
        <span className={FIELD_LABEL}>Detail {activity === "OTHER" && "*"}</span>
        <input
          className={INPUT}
          value={detail}
          maxLength={200}
          onChange={(e) => setDetail(e.target.value)}
        />
      </label>
      <div className="flex gap-2 sm:col-span-4">
        <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={!ready}>
          Schedule
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
