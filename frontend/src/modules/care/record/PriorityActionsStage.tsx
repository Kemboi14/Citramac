import { Link } from "react-router-dom";
import { getPriorityActions, type PriorityAction } from "../../../lib/carePathwayApi";
import { formatDateTime } from "../shared/format";
import { clientRecordPath } from "../shared/recordRoutes";
import { BTN, BTN_GHOST, BTN_SM } from "../shared/styles";
import { Callout, ErrorNote, PageHeader, Tag } from "../shared/ui";
import type { RecordViewProps } from "./types";
import { useRecordData } from "./useRecordData";

const PRIORITY_TEXT: Record<PriorityAction["priority"], string> = {
  asap: "ASAP",
  urgent: "Urgent",
  routine: "Routine",
  "": "",
};

/**
 * Priority Clinical Actions (meeting 2026-12-18): the assessments triage
 * recommended — suicide risk and safety plan, withdrawal scales, urgent medical
 * review and the like — in one place between Triage and Intake, each opening on
 * the screen it is done on. They are the client's open tasks raised by triage;
 * when the last is done the journey moves on to intake.
 */
export function PriorityActionsStage({ patientId, banner }: RecordViewProps) {
  const { data, error } = useRecordData(
    patientId,
    banner.priority_actions_open ?? 0,
    (token) => getPriorityActions(token, patientId),
    "Couldn't load the priority clinical actions.",
  );
  const items = data?.results ?? null;
  const next = items?.[0];

  return (
    <div>
      <PageHeader
        eyebrow="Journey"
        title="Priority Clinical Actions"
        subtitle="What triage flagged for now — complete these before the full intake."
      />
      <ErrorNote>{error}</ErrorNote>
      {!banner.latest_signed_triage_encounter_id ? (
        <Callout tone="info">
          Priority clinical actions are raised when triage is signed.{" "}
          <Link className="underline" to={clientRecordPath(patientId, "triage")}>
            Go to triage
          </Link>
        </Callout>
      ) : items === null ? (
        <p className="text-[13px] text-ink-500">Loading…</p>
      ) : items.length === 0 ? (
        <Callout tone="success">
          No priority clinical actions are open.{" "}
          <Link className="underline" to={clientRecordPath(patientId, "intake")}>
            Continue to intake
          </Link>
        </Callout>
      ) : (
        <>
          {next && (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border-2 border-brand-green/60 bg-surface-card p-4">
              <div>
                <p className="text-[12px] font-semibold uppercase tracking-wide text-ink-500">
                  Next
                </p>
                <p className="text-[15px] font-bold text-ink-900">{next.label}</p>
                <p className="text-[12.5px] text-ink-500">Assigned to {next.assignee}</p>
              </div>
              <Link className={BTN} to={next.link}>
                Start {next.label}
              </Link>
            </div>
          )}
          <ul className="divide-y divide-surface-border rounded-lg border border-surface-border bg-surface-card">
            {items.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 text-[14px] font-semibold text-ink-900">
                    {item.label}
                    {item.priority && (
                      <Tag tone={item.priority === "routine" ? "neutral" : "risk"}>
                        {PRIORITY_TEXT[item.priority]}
                      </Tag>
                    )}
                    {item.status === "PENDING" && <Tag tone="warn">In progress</Tag>}
                  </p>
                  <p className="text-[12.5px] text-ink-500">
                    {item.assignee}
                    {item.due_at ? ` · due ${formatDateTime(item.due_at)}` : ""}
                    {item.detail ? ` · ${item.detail}` : ""}
                  </p>
                </div>
                <Link className={`${BTN_GHOST} ${BTN_SM}`} to={item.link}>
                  Open
                </Link>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[12px] text-ink-500">
            Each action is marked done by the person it is assigned to, on its own screen; it then
            leaves this list.
          </p>
        </>
      )}
    </div>
  );
}
