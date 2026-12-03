import { useState } from "react";
import {
  ORDER_STATUS_LABEL,
  type OrderStatusAction,
  type PrescribingState,
} from "../../../../lib/carePathwayApi";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { formatDateTime } from "../../shared/format";
import { BTN, BTN_DANGER, BTN_GHOST, BTN_SM, INPUT } from "../../shared/styles";
import { ErrorNote, Tag } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";

type OrderRow = PrescribingState["orders"][number];

const ACTION_LABEL: Record<OrderStatusAction, string> = {
  hold: "Hold",
  resume: "Resume",
  stop: "Stop",
  entered_in_error: "Entered in error",
};

/** An order's status, its history, and what may be done to it next. Hold and
 * stop need a reason from the served `medication-order-status-reason` value set
 * (HL7's medicationrequest-status-reason) and a note; entered in error a note. */
export function OrderStatusCell({
  order,
  onChange,
  onReplace,
  hideActiveTag = false,
}: {
  order: OrderRow;
  onChange: (action: OrderStatusAction, reason: string, note: string) => Promise<void>;
  /** "Change dose" — omitted where no order form is on the page. */
  onReplace?: () => void;
  /** The page already shows an "Active" tag of its own. */
  hideActiveTag?: boolean;
}) {
  const vs = useValueSets();
  const [action, setAction] = useState<OrderStatusAction | null>(null);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = order.status === "active" || order.status === "on-hold";
  const actions: OrderStatusAction[] = [];
  if (order.can_change_status && order.status === "active") actions.push("hold", "stop");
  if (order.can_change_status && order.status === "on-hold") actions.push("resume", "stop");
  if (order.can_mark_error && open) actions.push("entered_in_error");
  const needsReason = action === "hold" || action === "stop";
  const ready =
    action !== null &&
    (!needsReason || reason !== "") &&
    (action === "resume" || note.trim().length >= 5);

  async function submit() {
    if (!action || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onChange(action, reason, note.trim());
      setAction(null);
      setReason("");
      setNote("");
    } catch (e) {
      setError(errorText(e, "Couldn't change the order."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-start gap-1.5">
      {!hideActiveTag || order.status !== "active" ? (
        <Tag tone={order.status === "active" ? "brand" : "risk"}>
          {ORDER_STATUS_LABEL[order.status]}
        </Tag>
      ) : null}
      {order.status !== "active" && order.status_changed_by && (
        <span className="text-[12px] text-ink-500">
          {order.status_changed_by}
          {order.status_changed_at ? ` · ${formatDateTime(order.status_changed_at)}` : ""}
          {order.status_reason ? ` · ${order.status_reason}` : ""}
        </span>
      )}
      {order.history.length > 0 && (
        <details className="text-[12px] text-ink-500">
          <summary className="cursor-pointer">History ({order.history.length})</summary>
          <ul className="ml-3 list-disc">
            {order.history.map((h) => (
              <li key={h.at}>
                {ORDER_STATUS_LABEL[h.to]} by {h.by} · {formatDateTime(h.at)}
                {h.reason ? ` · ${h.reason}` : ""}
                {h.note ? ` — ${h.note}` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
      {action === null ? (
        <div className="flex flex-wrap gap-1">
          {order.status === "active" && order.can_change_status && onReplace && (
            <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onReplace}>
              Change dose
            </button>
          )}
          {actions.map((a) => (
            <button
              key={a}
              type="button"
              className={`${a === "stop" || a === "entered_in_error" ? BTN_DANGER : BTN_GHOST} ${BTN_SM}`}
              onClick={() => setAction(a)}
            >
              {ACTION_LABEL[a]}
            </button>
          ))}
        </div>
      ) : (
        <div className="flex w-56 flex-col gap-1.5">
          <ErrorNote>{error}</ErrorNote>
          {needsReason && (
            <select
              className={INPUT}
              aria-label="Reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            >
              <option value="">— reason —</option>
              {vs.options("medication-order-status-reason").map((c) => (
                <option key={c.code} value={c.code}>
                  {c.display}
                </option>
              ))}
            </select>
          )}
          {action !== "resume" && (
            <AutoResizeTextarea
              rows={2}
              aria-label="What happened"
              placeholder="What happened (required)"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          )}
          <div className="flex gap-1">
            <button
              type="button"
              className={`${action === "resume" ? BTN : BTN_DANGER} ${BTN_SM}`}
              disabled={!ready || busy}
              onClick={() => void submit()}
            >
              {ACTION_LABEL[action]} order
            </button>
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              onClick={() => setAction(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
