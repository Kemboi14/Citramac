import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../../../auth/useAuth";
import {
  getClientCareTeam,
  getPlanWorkspace,
  deferSafetyPlan,
  giveSafetyPlanCopy,
  openSafetyPlan,
  peekSafetyPlan,
  saveSafetyPlan,
  signSafetyPlan,
  updatePlanDetails,
  type ClientCareTeam,
  type PlanWorkspace,
  type SafetyPlanDoc,
  type SignatureInput,
} from "../../../../lib/carePathwayApi";
import { SignaturePad } from "../../shared/SignaturePad";
import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { formatDateTime } from "../../shared/format";
import { BTN, BTN_GHOST, FIELD_LABEL, INPUT } from "../../shared/styles";
import { Callout, ErrorNote, Tag } from "../../shared/ui";
import { errorText } from "../../triage/helpers";
import { SAFETY_KEYS, SAFETY_LABELS, SAFETY_PROMPTS } from "../plan/safetyLabels";
import { clientRecordPath } from "../../shared/recordRoutes";
import { toLocalInput } from "../../../../lib/dates";

const SECTION =
  "flex flex-col gap-3 border-t border-surface-border pt-4 first:border-t-0 first:pt-0";
const HEADING = "font-display text-sm font-semibold text-ink-900";

/**
 * Safety planning — delivers the care plan's "Safety plan / enhanced observation"
 * action (Interventions → Observation & safety). The client-held safety plan
 * (versioned; a signed plan is never edited), the crisis & relapse plan,
 * lethal-means counselling and the 72-hour contact, which is booked as a
 * follow-up appointment as soon as it is agreed. The follow-up clinician is the
 * episode's care coordinator (EpisodeOfCare.careManager), never a typed name.
 */
export function SafetyPlanModule({ patientId }: { patientId: string }) {
  const { accessToken } = useAuth();
  const [ws, setWs] = useState<PlanWorkspace | null>(null);
  const [team, setTeam] = useState<ClientCareTeam | null>(null);
  const [plan, setPlan] = useState<SafetyPlanDoc | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState("");
  // Signing: the client signs the version with you (or why they cannot), and
  // you sign as witness (2026-11-26). Held in memory only.
  const [signing, setSigning] = useState(false);
  const [clientSig, setClientSig] = useState<SignatureInput | null>(null);
  const [witnessSig, setWitnessSig] = useState<SignatureInput | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    let live = true;
    Promise.all([
      getPlanWorkspace(accessToken, patientId),
      getClientCareTeam(accessToken, patientId),
      peekSafetyPlan(accessToken, patientId),
    ])
      .then(([w, t, p]) => {
        if (!live) return;
        setWs(w);
        setTeam(t);
        setPlan(p);
      })
      .catch((e) => live && setError(errorText(e, "Couldn't open safety planning.")));
    return () => {
      live = false;
    };
  }, [accessToken, patientId]);

  async function saveDetails(patch: Parameters<typeof updatePlanDetails>[2], message: string) {
    if (!accessToken) return;
    setError(null);
    try {
      setWs(await updatePlanDetails(accessToken, patientId, patch));
      setSaved(message);
    } catch (e) {
      setError(errorText(e, "Couldn't save."));
    }
  }

  // Saves run one after another, so an older one can never overwrite a newer
  // one; signing waits for the last (fields save when they lose focus).
  // A save that fails is never dropped: its fields stay in `unsaved`, go with
  // the next save, and signing tries them once more before it proceeds. The
  // chain itself always settles, so one failure cannot block later saves.
  const saving = useRef<Promise<void>>(Promise.resolve());
  const unsaved = useRef<Partial<SafetyPlanDoc>>({});
  function queueSave(patch: Partial<SafetyPlanDoc>) {
    if (!accessToken) return saving.current;
    saving.current = saving.current.then(async () => {
      const body = { ...unsaved.current, ...patch };
      unsaved.current = {};
      try {
        setPlan(await saveSafetyPlan(accessToken, patientId, body));
        setError(null);
        setSaved("Safety plan draft saved.");
      } catch (e) {
        unsaved.current = { ...body, ...unsaved.current };
        setError(
          errorText(
            e,
            "Couldn't save the safety plan. Your changes are kept and will be saved again.",
          ),
        );
      }
    });
    return saving.current;
  }
  function savePlan(patch: Partial<SafetyPlanDoc>) {
    if (!accessToken || !plan) return saving.current;
    setPlan((current) => (current ? { ...current, ...patch } : current));
    return queueSave(patch);
  }

  /** Saves what is being typed, then waits for every save to finish. False
   * while any change is still unsaved, so signing never goes ahead without it. */
  async function flushSaves() {
    const active = document.activeElement;
    if (active instanceof HTMLElement) active.blur();
    await saving.current;
    if (Object.keys(unsaved.current).length) {
      setError(null);
      await queueSave({});
    }
    return Object.keys(unsaved.current).length === 0;
  }

  const [deferring, setDeferring] = useState(false);
  /** The revisit window — now to 7 days ahead — fixed when the form is opened. */
  const [deferWindow, setDeferWindow] = useState({ min: "", max: "" });
  const [deferReason, setDeferReason] = useState("");
  const [revisitBy, setRevisitBy] = useState(() =>
    toLocalInput(new Date(Date.now() + 24 * 60 * 60 * 1000)),
  );

  async function run(
    call: () => Promise<SafetyPlanDoc>,
    fallback: string,
    message: string,
  ): Promise<boolean> {
    setError(null);
    try {
      setPlan(await call());
      setSaved(message);
      return true;
    } catch (e) {
      setError(errorText(e, fallback));
      return false;
    }
  }

  if (!ws) {
    return error ? (
      <ErrorNote>{error}</ErrorNote>
    ) : (
      <p className="text-[13px] text-ink-500">Loading…</p>
    );
  }

  const details = ws.details;
  const labels = SAFETY_LABELS[plan?.language ?? "en"];
  const locked = Boolean(plan?.signed_at);
  const coordinator = team?.coordinator?.name;

  return (
    <div className="flex flex-col gap-4">
      <ErrorNote>{error}</ErrorNote>
      <p role="status" aria-live="polite" className="text-xs text-ink-500 empty:hidden">
        {saved}
      </p>
      {ws.needs_safety_plan && !locked && (
        <Callout tone="warning">
          A suicide-risk finding or the care plan&apos;s safety action calls for a signed safety
          plan.
        </Callout>
      )}

      {!plan ? (
        <section className={SECTION} aria-label="Safety plan">
          <h3 className={HEADING}>Safety plan (client-held)</h3>
          <p className="text-[13px] text-ink-500">
            No safety plan has been written for this client.
          </p>
          <div>
            <button
              type="button"
              className={BTN}
              onClick={() =>
                accessToken &&
                void run(
                  () => openSafetyPlan(accessToken, patientId),
                  "Couldn't start the safety plan.",
                  "Safety plan started.",
                )
              }
            >
              Start the safety plan
            </button>
          </div>
        </section>
      ) : (
        <section className={SECTION} aria-label="Safety plan">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className={HEADING}>Safety plan (client-held)</h3>
            <Tag tone={locked ? "brand" : "warn"}>
              {locked
                ? `Version ${plan.version} signed${plan.signed_by ? ` by ${plan.signed_by}` : ""}`
                : `Version ${plan.version} draft`}
            </Tag>
          </div>
          <p className="text-xs text-ink-500">
            Written with the client, in their own words. A signed plan is never edited; a revision
            is a new version.
          </p>
          <label className="flex max-w-[200px] flex-col gap-1">
            <span className={FIELD_LABEL}>Language of the copy</span>
            <select
              className={INPUT}
              disabled={locked}
              value={plan.language}
              onChange={(e) => void savePlan({ language: e.target.value as "en" | "sw" })}
            >
              <option value="en">English</option>
              <option value="sw">Kiswahili</option>
            </select>
          </label>
          {plan.language === "sw" && (
            <Callout tone="warning">
              Kiswahili labels are a draft — verify with a qualified translator before clinical use.
            </Callout>
          )}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {SAFETY_KEYS.map((k) => (
              <label key={`${plan.id}-${k}`} className="flex flex-col gap-1">
                <span className={FIELD_LABEL}>{labels[k]}</span>
                {!locked && <span className="text-[11.5px] text-ink-500">{SAFETY_PROMPTS[k]}</span>}
                <AutoResizeTextarea
                  rows={2}
                  disabled={locked}
                  defaultValue={plan[k]}
                  onBlur={(e) =>
                    e.target.value !== plan[k] && void savePlan({ [k]: e.target.value })
                  }
                />
              </label>
            ))}
          </div>
          <p className="text-[11px] text-ink-500">
            VERIFY: confirm the facility crisis line number locally before giving this to the
            client.
          </p>
          {!locked && plan.deferred_at && (
            <Callout tone="warning">
              Unable to establish a safety plan with the client yet — {plan.deferred_reason} (
              {plan.deferred_by}, {formatDateTime(plan.deferred_at)}). Revisit by{" "}
              {plan.revisit_by ? formatDateTime(plan.revisit_by) : "—"}.
            </Callout>
          )}
        </section>
      )}

      <section className={SECTION} aria-label="Crisis and relapse plan">
        <h3 className={HEADING}>Crisis &amp; relapse plan</h3>
        <label className="flex flex-col gap-1">
          <span className={FIELD_LABEL}>
            What the client wants to happen in a crisis or early relapse (warning signs and contacts
            go in the safety plan above)
          </span>
          <AutoResizeTextarea
            rows={3}
            defaultValue={details.crisis_plan}
            onBlur={(e) =>
              e.target.value !== details.crisis_plan &&
              void saveDetails({ crisis_plan: e.target.value }, "Crisis & relapse plan saved.")
            }
          />
        </label>
        <label className="flex items-center gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={details.means_counselling_done}
            onChange={(e) =>
              void saveDetails(
                { means_counselling_done: e.target.checked },
                "Lethal-means counselling saved.",
              )
            }
          />
          Lethal-means counselling done
        </label>
      </section>

      <section className={SECTION} aria-label="72-hour contact">
        <h3 className={HEADING}>Contact within 72 hours</h3>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className={FIELD_LABEL}>Date and time agreed</span>
            <input
              type="datetime-local"
              className={INPUT}
              defaultValue={
                details.contact_72h_at ? toLocalInput(new Date(details.contact_72h_at)) : ""
              }
              onBlur={(e) => {
                const next = e.target.value ? new Date(e.target.value).toISOString() : null;
                const stored = details.contact_72h_at
                  ? new Date(details.contact_72h_at).getTime()
                  : null;
                if (stored === (next ? new Date(next).getTime() : null)) return;
                void saveDetails(
                  { contact_72h_at: next },
                  next ? "72-hour contact booked as a follow-up appointment." : "Cleared.",
                );
              }}
            />
            <span className="text-[11px] text-ink-500">
              Booked as a follow-up appointment as soon as it is saved.
            </span>
          </label>
          <div className="flex flex-col gap-1">
            <span className={FIELD_LABEL}>Follow-up clinician (care coordinator)</span>
            <span className="py-1.5 text-[13px] text-ink-900">
              {coordinator ?? "Not set — choose the care coordinator on the client's Snapshot"}
            </span>
          </div>
        </div>
      </section>

      {plan && (
        // Signing comes last (meeting 2026-12-18): the plan, the crisis plan and
        // the 72-hour contact are completed first.
        <section className={SECTION} aria-label="Sign the safety plan">
          <h3 className={HEADING}>Sign the safety plan</h3>
          {locked && (plan.signatures ?? []).length > 0 && (
            <ul className="flex flex-col gap-0.5 text-[12.5px] text-ink-700">
              {plan.signatures.map((sig) => (
                <li key={sig.id}>
                  {sig.role_label}: {sig.signer_name}
                  {sig.method === "UNABLE" ? ` — unable to sign: ${sig.unable_reason}` : ""} ·{" "}
                  {formatDateTime(sig.captured_at)}
                </li>
              ))}
            </ul>
          )}
          {!locked && signing && (
            <div className="flex flex-col gap-2 rounded-lg border border-surface-border p-3">
              <p className="text-[12.5px] text-ink-700">
                The client signs version {plan.version} as it reads now, or you record why they
                cannot; you sign as witness. Changing the plan afterwards needs a new version.
              </p>
              <div className="flex flex-wrap gap-2">
                <SignaturePad label="Client's signature" allowUnable onChange={setClientSig} />
                <SignaturePad label="Your signature as witness" onChange={setWitnessSig} />
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {!locked && !signing && (
              <button
                type="button"
                className={BTN}
                onClick={() => void flushSaves().then((ok) => ok && setSigning(true))}
              >
                Sign safety plan
              </button>
            )}
            {!locked && signing && (
              <>
                <button
                  type="button"
                  className={BTN}
                  disabled={!clientSig || !witnessSig}
                  onClick={async () => {
                    if (!accessToken || !clientSig || !witnessSig) return;
                    // Sign what is on screen: every edit is saved first.
                    if (!(await flushSaves())) return;
                    const ok = await run(
                      () =>
                        signSafetyPlan(accessToken, patientId, {
                          client: clientSig,
                          witness: witnessSig,
                        }),
                      "Couldn't sign the safety plan.",
                      "Safety plan signed.",
                    );
                    if (!ok) return; // a failed save keeps the drawings
                    setSigning(false);
                    setClientSig(null);
                    setWitnessSig(null);
                  }}
                >
                  Sign safety plan
                </button>
                <button
                  type="button"
                  className={BTN_GHOST}
                  onClick={() => {
                    setSigning(false);
                    setClientSig(null);
                    setWitnessSig(null);
                  }}
                >
                  Cancel
                </button>
              </>
            )}
            {locked && !plan.copy_given_at && (
              <button
                type="button"
                className={BTN}
                onClick={() =>
                  accessToken &&
                  void run(
                    () => giveSafetyPlanCopy(accessToken, patientId),
                    "Couldn't record the copy.",
                    "Copy recorded.",
                  )
                }
              >
                Record that the client was given a copy
              </button>
            )}
            {locked && (
              <button
                type="button"
                className={BTN_GHOST}
                onClick={() =>
                  accessToken &&
                  void run(
                    () => openSafetyPlan(accessToken, patientId),
                    "Couldn't start a revision.",
                    "Revision started.",
                  )
                }
              >
                Start a revision
              </button>
            )}
            {plan.copy_given_at && (
              <Tag tone="brand">Copy given {formatDateTime(plan.copy_given_at)}</Tag>
            )}
          </div>
          {!locked && !deferring && (
            <button
              type="button"
              className={`${BTN_GHOST} w-fit`}
              onClick={() => {
                const now = Date.now();
                setDeferWindow({
                  min: toLocalInput(new Date(now)),
                  max: toLocalInput(new Date(now + 7 * 24 * 60 * 60 * 1000)),
                });
                setDeferring(true);
              }}
            >
              Unable to establish a safety plan with the client
            </button>
          )}
          {!locked && deferring && (
            <div className="flex flex-col gap-2 rounded-lg border border-surface-border p-3">
              <p className="text-[12.5px] text-ink-700">
                For a client who cannot yet say their warning signs or contacts (acutely unwell,
                intoxicated, too distressed). The draft stays open and the Safety Plan task stays
                with you, due when you will revisit it.
              </p>
              <label className="flex flex-col gap-1">
                <span className={FIELD_LABEL}>Why a plan can&apos;t be established now</span>
                <AutoResizeTextarea
                  rows={2}
                  value={deferReason}
                  onChange={(e) => setDeferReason(e.target.value)}
                />
                {deferReason.trim().length < 10 && (
                  <span className="text-[11px] text-ink-500">
                    At least 10 characters ({deferReason.trim().length}/10).
                  </span>
                )}
              </label>
              <label className="flex max-w-[260px] flex-col gap-1">
                <span className={FIELD_LABEL}>Revisit by</span>
                <input
                  type="datetime-local"
                  className={INPUT}
                  value={revisitBy}
                  min={deferWindow.min || undefined}
                  max={deferWindow.max || undefined}
                  onChange={(e) => setRevisitBy(e.target.value)}
                />
                <span className="text-[11px] text-ink-500">Within the next 7 days.</span>
              </label>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className={BTN}
                  disabled={deferReason.trim().length < 10 || !revisitBy}
                  onClick={async () => {
                    if (!accessToken) return;
                    await flushSaves();
                    const ok = await run(
                      () =>
                        deferSafetyPlan(accessToken, patientId, {
                          reason: deferReason.trim(),
                          revisit_by: new Date(revisitBy).toISOString(),
                        }),
                      "Couldn't record that.",
                      "Recorded: the safety plan will be revisited.",
                    );
                    if (ok) setDeferring(false);
                  }}
                >
                  Record and revisit later
                </button>
                <button type="button" className={BTN_GHOST} onClick={() => setDeferring(false)}>
                  Cancel
                </button>
              </div>
            </div>
          )}
          {(locked || plan.deferred_at) && (
            <Link
              className={`${BTN_GHOST} w-fit`}
              to={clientRecordPath(patientId, "priority-actions")}
            >
              Back to Priority Clinical Actions
            </Link>
          )}
        </section>
      )}
    </div>
  );
}
