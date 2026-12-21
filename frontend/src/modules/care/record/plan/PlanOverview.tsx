import { useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import type { PlanWorkspace } from "../../../../lib/carePathwayApi";
import { setPlanOverview } from "../../../../lib/carePlanDeliveryApi";
import { formatDate } from "../../shared/format";
import { FIELD_LABEL, INPUT } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { errorText } from "../../triage/helpers";
import { CareTeamField } from "../CareTeamField";

const SECTION_TITLE = "text-[11px] font-bold uppercase tracking-[.5px] text-ink-500";

/** What the plan rests on and who leads it: the clinical formulation (from the
 * signed psychiatric assessment when there is one — one store, shown here), the
 * primary clinician, and the care coordinator and care team (the episode's own
 * records, edited here with the same permissions). */
export function PlanOverview({
  patientId,
  ws,
  onChange,
  disabled,
  onRecordChanged,
}: {
  patientId: string;
  ws: PlanWorkspace;
  onChange: (next: PlanWorkspace) => void;
  disabled: boolean;
  onRecordChanged: () => void;
}) {
  const { accessToken } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const f = ws.formulation;

  async function save(body: { primary_clinician?: string; formulation?: string }) {
    if (!accessToken) return;
    setError(null);
    try {
      onChange(await setPlanOverview(accessToken, patientId, body));
    } catch (e) {
      setError(errorText(e, "Couldn't save."));
    }
  }

  return (
    <section aria-labelledby="plan-overview">
      <h3 id="plan-overview" className={`${SECTION_TITLE} mb-2`}>
        Overview
      </h3>
      <ErrorNote>{error}</ErrorNote>
      <div className="grid max-w-[880px] grid-cols-1 gap-4 rounded-xl border border-surface-border bg-surface-card px-4 py-3 md:grid-cols-2">
        <div className="flex flex-col gap-1.5 md:col-span-2">
          <span className={FIELD_LABEL}>Clinical formulation</span>
          {f.source === "psychiatric_assessment" ? (
            <>
              <p className="whitespace-pre-wrap text-[13px] text-ink-900">{f.text}</p>
              <span className="text-[11.5px] text-ink-500">
                From the psychiatric assessment signed by {f.author}
                {f.at ? `, ${formatDate(f.at)}` : ""}. Amend it there.
              </span>
            </>
          ) : disabled ? (
            <p className="whitespace-pre-wrap text-[13px] text-ink-900">{f.text || "—"}</p>
          ) : (
            <>
              <textarea
                aria-label="How the client's difficulties fit together, in a few lines"
                spellCheck
                autoCorrect="on"
                className={INPUT}
                rows={2}
                defaultValue={f.text}
                placeholder="How the client's difficulties fit together, in a few lines"
                onBlur={(e) =>
                  e.target.value !== f.text && void save({ formulation: e.target.value })
                }
              />
              <span className="text-[11.5px] text-ink-500">
                No signed psychiatric assessment has a formulation yet; this one is signed with the
                plan.
              </span>
            </>
          )}
        </div>
        <label className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>
            Primary clinician <span className="text-priority-red">*</span>
          </span>
          {disabled ? (
            <span className="text-[13px] text-ink-900">{ws.primary_clinician?.name ?? "—"}</span>
          ) : (
            <select
              className={INPUT}
              value={ws.primary_clinician?.id ?? ""}
              onChange={(e) => void save({ primary_clinician: e.target.value })}
            >
              <option value="">— choose —</option>
              {ws.primary_candidates.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
          <span className="text-[11.5px] text-ink-500">
            Oversees the plan&apos;s clinical direction. A prescriber at this branch.
          </span>
        </label>
        <div className="flex flex-col gap-1.5">
          <span className={FIELD_LABEL}>Care coordinator and care team</span>
          <CareTeamField patientId={patientId} onChanged={onRecordChanged} />
        </div>
      </div>
    </section>
  );
}
