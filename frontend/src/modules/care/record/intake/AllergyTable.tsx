import type { ReactNode } from "react";
import type { IntakeAllergyRecord } from "../../../../lib/carePathwayApi";
import { formatDate } from "../../shared/format";
import { INPUT, TABLE, TD, TH } from "../../shared/styles";
import { Tag } from "../../shared/ui";
import type { ValueSetsApi } from "../../shared/useValueSets";

function statusOf(r: IntakeAllergyRecord): { label: string; tone: "risk" | "warn" | "neutral" } {
  if (r.clinical_status === "RESOLVED") return { label: "Resolved", tone: "neutral" };
  if (r.verification_status === "CONFIRMED") return { label: "Confirmed", tone: "risk" };
  if (r.suspected) return { label: r.review?.referred ? "Referred" : "Suspected", tone: "warn" };
  return { label: "Client-reported", tone: "warn" };
}

/** The client's allergies as a plain table — one row per substance, one status, and
 * the row's actions last. Shared by intake Section 5 and the Allergies page. */
export function AllergyTable({
  records,
  vs,
  actions,
  substanceExtra,
  onCriticality,
}: {
  records: IntakeAllergyRecord[];
  vs: ValueSetsApi;
  actions: (record: IntakeAllergyRecord) => ReactNode;
  /** Under the substance name (the intake's "Code to ingredient"). */
  substanceExtra?: (record: IntakeAllergyRecord) => ReactNode;
  /** Lets a row with no criticality yet have one chosen in place. */
  onCriticality?: (record: IntakeAllergyRecord, code: string) => void;
}) {
  if (records.length === 0)
    return <p className="text-[13px] text-ink-500">No allergies recorded.</p>;
  return (
    <div className="max-w-full overflow-x-auto">
      <table className={`${TABLE} min-w-[720px]`}>
        <thead>
          <tr>
            <th className={TH}>Substance</th>
            <th className={TH}>Type</th>
            <th className={TH}>Reaction</th>
            <th className={TH}>Severity</th>
            <th className={TH}>Criticality</th>
            <th className={TH}>Status</th>
            <th className={TH}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {records.map((r) => {
            const status = statusOf(r);
            const severity = r.severity
              ? vs.options("allergy-severity").some((o) => o.code === r.severity)
                ? vs.label("allergy-severity", r.severity)
                : r.severity
              : "—";
            return (
              <tr key={r.id} className={r.clinical_status === "RESOLVED" ? "opacity-60" : ""}>
                <td className={TD}>
                  <div className="font-semibold">{r.substance}</div>
                  <div className="text-[12px] text-ink-500">
                    Noted {formatDate(r.noted_at)}
                    {r.recorded_by ? ` · ${r.recorded_by}` : ""}
                  </div>
                  {substanceExtra?.(r)}
                </td>
                <td className={TD}>{vs.label("allergy-type", r.allergy_type)}</td>
                <td className={TD}>{r.reaction || "—"}</td>
                <td className={TD}>{severity}</td>
                <td className={TD}>
                  {r.criticality ? (
                    vs.label("allergy-criticality", r.criticality)
                  ) : onCriticality ? (
                    <select
                      className={`${INPUT} min-w-[140px]`}
                      aria-label={`Criticality of ${r.substance}`}
                      value=""
                      onChange={(e) => e.target.value && onCriticality(r, e.target.value)}
                    >
                      <option value="">Not set — choose</option>
                      {vs.options("allergy-criticality").map((o) => (
                        <option key={o.code} value={o.code}>
                          {o.display}
                        </option>
                      ))}
                    </select>
                  ) : (
                    "—"
                  )}
                </td>
                <td className={TD}>
                  <Tag tone={status.tone}>{status.label}</Tag>
                </td>
                <td className={TD}>{actions(r)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
