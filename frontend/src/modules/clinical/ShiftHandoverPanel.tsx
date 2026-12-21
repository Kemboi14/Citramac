import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  acknowledgeHandover,
  listHandovers,
  signHandover,
  type HandoverList,
  type ShiftHandover,
} from "../../lib/handoverApi";
import { formatDate, formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT } from "../care/shared/styles";
import { ErrorNote } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";

const CARD = "rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm";
const PARTS: {
  key: "situation" | "background" | "assessment" | "recommendation";
  label: string;
  hint: string;
  required: boolean;
}[] = [
  { key: "situation", label: "Situation", hint: "How the client is now", required: true },
  {
    key: "background",
    label: "Background",
    hint: "What led here; relevant history",
    required: false,
  },
  {
    key: "assessment",
    label: "Assessment",
    hint: "Observations, scores, risk, mental state",
    required: true,
  },
  {
    key: "recommendation",
    label: "Recommendation",
    hint: "What the next shift must do, and when",
    required: true,
  },
];

/** Shift handover for this client: SBAR, signed by the outgoing nurse and
 * acknowledged by the incoming nurse. Signed handovers are never edited — a
 * correction supersedes, with a reason. */
export function ShiftHandoverPanel({ admissionId }: { admissionId: string }) {
  const { accessToken } = useAuth();
  const [data, setData] = useState<HandoverList | null>(null);
  const [writing, setWriting] = useState(false);
  const [correcting, setCorrecting] = useState<ShiftHandover | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    if (!accessToken) return;
    listHandovers(accessToken, admissionId)
      .then(setData)
      .catch((e) => setError(errorText(e, "Couldn't load the handovers.")));
  }, [accessToken, admissionId]);

  useEffect(load, [load]);

  const current = (data?.results ?? []).filter((h) => !h.superseded);
  const replaced = (data?.results ?? []).filter((h) => h.superseded);

  return (
    <div className={CARD}>
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 className="font-display text-base font-semibold text-ink-900">Shift handover</h2>
        {!writing && (
          <button
            type="button"
            className={`${BTN} ${BTN_SM}`}
            onClick={() => {
              setCorrecting(null);
              setWriting(true);
            }}
          >
            Write handover
          </button>
        )}
      </div>
      <ErrorNote>{error}</ErrorNote>
      {writing && data && (
        <HandoverForm
          admissionId={admissionId}
          data={data}
          correcting={correcting}
          onCancel={() => setWriting(false)}
          onSigned={() => {
            setWriting(false);
            setCorrecting(null);
            load();
          }}
        />
      )}
      {current.length === 0 && !writing && (
        <p className="text-sm text-ink-500">No handovers yet for this admission.</p>
      )}
      <ul className="flex flex-col divide-y divide-surface-border">
        {current.map((h) => (
          <HandoverRow
            key={h.id}
            h={h}
            onAcknowledged={load}
            onCorrect={() => {
              setCorrecting(h);
              setWriting(true);
            }}
          />
        ))}
      </ul>
      {replaced.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[12.5px] font-semibold text-ink-500 hover:text-ink-900">
            Corrected handovers ({replaced.length})
          </summary>
          <ul className="mt-2 flex flex-col gap-2">
            {replaced.map((h) => (
              <li key={h.id} className="text-[12.5px] text-ink-500">
                {formatDate(h.shift_date)} · {h.shift_display} · {h.outgoing} → {h.incoming} ·
                replaced
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function HandoverRow({
  h,
  onAcknowledged,
  onCorrect,
}: {
  h: ShiftHandover;
  onAcknowledged: () => void;
  onCorrect: () => void;
}) {
  const { accessToken } = useAuth();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function acknowledge() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await acknowledgeHandover(accessToken, h.id, note);
      onAcknowledged();
    } catch (e) {
      setError(errorText(e, "Couldn't acknowledge the handover."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="py-3">
      <p className="flex flex-wrap items-center gap-x-2 text-[13px]">
        <span className="font-semibold text-ink-900">
          {formatDate(h.shift_date)} · {h.shift_display} shift
        </span>
        <span className="text-ink-500">
          {h.outgoing} → {h.incoming} · signed {formatDateTime(h.signed_at)}
        </span>
        {h.acknowledged_at ? (
          <span className="rounded-full bg-brand-green-tint px-2 py-0.5 text-[11px] font-semibold text-brand-green">
            Acknowledged {formatDateTime(h.acknowledged_at)}
          </span>
        ) : (
          <span className="rounded-full bg-priority-orange-tint px-2 py-0.5 text-[11px] font-semibold text-priority-orange">
            Awaiting acknowledgement
          </span>
        )}
      </p>
      {h.correction_reason && (
        <p className="mt-0.5 text-[12px] text-ink-500">Correction: {h.correction_reason}</p>
      )}
      <dl className="mt-2 grid gap-x-4 gap-y-1 text-[13px] sm:grid-cols-[130px_minmax(0,1fr)]">
        {PARTS.filter((p) => h[p.key]).map((p) => (
          <div key={p.key} className="contents">
            <dt className="font-semibold text-ink-500">{p.label}</dt>
            <dd className="whitespace-pre-wrap text-ink-900">{h[p.key]}</dd>
          </div>
        ))}
      </dl>
      {h.acknowledgement_note && (
        <p className="mt-2 text-[12.5px] text-ink-700">
          <span className="text-ink-500">{h.incoming}: </span>
          {h.acknowledgement_note}
        </p>
      )}
      <ErrorNote>{error}</ErrorNote>
      {h.can_acknowledge && (
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <label className="flex flex-1 flex-col gap-1.5">
            <span className={FIELD_LABEL}>Questions or read-back (optional)</span>
            <input className={INPUT} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <button
            type="button"
            className={`${BTN} ${BTN_SM}`}
            disabled={busy}
            onClick={() => void acknowledge()}
          >
            Acknowledge
          </button>
        </div>
      )}
      {!h.acknowledged_at && !h.can_acknowledge && (
        <button type="button" className={`${BTN_GHOST} ${BTN_SM} mt-2`} onClick={onCorrect}>
          Correct
        </button>
      )}
    </li>
  );
}

function HandoverForm({
  admissionId,
  data,
  correcting,
  onCancel,
  onSigned,
}: {
  admissionId: string;
  data: HandoverList;
  correcting: ShiftHandover | null;
  onCancel: () => void;
  onSigned: () => void;
}) {
  const { accessToken } = useAuth();
  const [shift, setShift] = useState<"DAY" | "NIGHT">(correcting?.shift ?? "DAY");
  const [parts, setParts] = useState({
    situation: correcting?.situation ?? "",
    background: correcting?.background ?? "",
    assessment: correcting?.assessment ?? "",
    recommendation: correcting?.recommendation ?? "",
  });
  const [incoming, setIncoming] = useState(
    correcting?.incoming_id ?? data.default_incoming?.[correcting?.shift ?? "DAY"] ?? "",
  );
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const ready =
    incoming &&
    PARTS.every((p) => !p.required || parts[p.key].trim().length >= 3) &&
    (!correcting || reason.trim().length >= 5);

  async function submit() {
    if (!accessToken || !ready) return;
    setBusy(true);
    setError(null);
    try {
      await signHandover(accessToken, admissionId, {
        shift,
        shift_date: correcting?.shift_date,
        ...parts,
        incoming,
        correction_reason: correcting ? reason : undefined,
      });
      onSigned();
    } catch (e) {
      setError(errorText(e, "Couldn't sign the handover."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="mb-4 flex flex-col gap-3 rounded-lg border border-surface-border bg-surface-bg p-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <ErrorNote>{error}</ErrorNote>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>Shift</span>
          <select
            className={INPUT}
            value={shift}
            disabled={Boolean(correcting)}
            onChange={(e) => {
              const next = e.target.value as "DAY" | "NIGHT";
              setShift(next);
              if (!incoming && data.default_incoming?.[next])
                setIncoming(data.default_incoming[next]);
            }}
          >
            {data.shifts.map((s) => (
              <option key={s.code} value={s.code}>
                {s.display}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            Handing over to <span className="text-priority-red">*</span>
          </span>
          <select className={INPUT} value={incoming} onChange={(e) => setIncoming(e.target.value)}>
            <option value="">— choose —</option>
            {data.receivers.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {PARTS.map((p) => (
        <label key={p.key} className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            {p.label} {p.required && <span className="text-priority-red">*</span>}
          </span>
          <textarea
            spellCheck
            autoCorrect="on"
            className={INPUT}
            rows={2}
            placeholder={p.hint}
            value={parts[p.key]}
            onChange={(e) => setParts((v) => ({ ...v, [p.key]: e.target.value }))}
          />
        </label>
      ))}
      {correcting && (
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            Why are you correcting it? <span className="text-priority-red">*</span>
          </span>
          <input className={INPUT} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
      )}
      <div className="flex gap-2">
        <button type="submit" className={`${BTN} ${BTN_SM}`} disabled={busy || !ready}>
          {busy ? "Signing…" : "Sign handover"}
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
