import { useState } from "react";
import { useAuth } from "../../../auth/useAuth";
import { errorText } from "../triage/helpers";
import {
  recordEmergencyOverride,
  type OrderClearance,
  type OrderKind,
} from "../../../lib/orderPaymentApi";
import { BTN, BTN_GHOST, BTN_SM, INPUT } from "./styles";
import { ErrorNote, StatusPill } from "./ui";

/**
 * Whether a medication or lab order may be handed over yet (apps/billing/gate.py):
 * a pill for the status and, when it isn't cleared, the line that says what to do.
 * Ordering is never blocked; the pharmacy dispenses and the lab collects once cleared.
 */
export function OrderPaymentStatus({
  clearance,
  compact = false,
}: {
  clearance: OrderClearance;
  /** Pill only (the detail as its tooltip). */
  compact?: boolean;
}) {
  const tone = clearance.cleared
    ? clearance.basis === "EMERGENCY"
      ? "warning"
      : "success"
    : clearance.basis === "AWAITING_PAYMENT"
      ? "warning"
      : "danger";
  return (
    <span className="inline-flex flex-col gap-0.5">
      <StatusPill tone={tone}>
        <span title={compact ? clearance.detail : undefined}>{clearance.label}</span>
      </StatusPill>
      {!compact && clearance.detail && (
        <span className="text-[12px] text-ink-700">{clearance.detail}</span>
      )}
    </span>
  );
}

/** A senior clinician's "emergency — give now, bill later", with the reason. */
export function EmergencyOverride({
  kind,
  orderId,
  onDone,
}: {
  kind: OrderKind;
  orderId: string;
  onDone: () => void;
}) {
  const { accessToken } = useAuth();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open)
    return (
      <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(true)}>
        Emergency — give now, bill later
      </button>
    );

  async function save() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await recordEmergencyOverride(accessToken, kind, orderId, reason.trim());
      setOpen(false);
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't record the override."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-1.5">
      <label className="flex flex-col gap-1 text-[12.5px] text-ink-700">
        Why it can&apos;t wait for payment
        <input
          className={`${INPUT} min-w-56`}
          value={reason}
          maxLength={2000}
          placeholder="e.g. Suspected opioid overdose"
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex gap-1.5">
        <button
          type="button"
          className={`${BTN} ${BTN_SM}`}
          disabled={busy || reason.trim().length < 5}
          onClick={() => void save()}
        >
          Record override
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      <span className="text-[11.5px] text-ink-500">
        Audited. The charge still goes on the client&apos;s bill.
      </span>
    </div>
  );
}
