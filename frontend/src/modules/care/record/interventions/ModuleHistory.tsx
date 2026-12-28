import { ChevronRight } from "lucide-react";
import { useState } from "react";
import type { InterventionModule, InterventionRecord } from "../../../../lib/carePathwayApi";
import { formatDate, formatTime } from "../../shared/format";
import { TABLE, TD, TH } from "../../shared/styles";
import { Tag } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { ModuleHistoryRecord } from "./ModuleHistoryRecord";

/** History tab: a short list of what identifies each record, newest first. The
 * notes are read by opening one, which takes the list's place. */
export function ModuleHistory({
  patientId,
  module,
  records,
  focusRecordId = null,
  onCorrected,
}: {
  patientId: string;
  module: InterventionModule;
  records: InterventionRecord[];
  /** The record a link asked for: opened straight away. */
  focusRecordId?: string | null;
  onCorrected: (message: string) => void;
}) {
  const vs = useValueSets();
  const [openId, setOpenId] = useState(focusRecordId);
  const opened = records.find((record) => record.id === openId);

  if (opened) {
    return (
      <ModuleHistoryRecord
        key={opened.id}
        patientId={patientId}
        module={module}
        record={opened}
        onBack={() => setOpenId(null)}
        onCorrected={onCorrected}
      />
    );
  }
  if (records.length === 0) {
    return (
      <p className="text-[13px] text-ink-500">
        No {module.name.toLowerCase()} delivery has been recorded for this client.
      </p>
    );
  }
  const review = module.code === "medical_review";
  const columns = review
    ? ["Date", "Time", "Clinician", "Reason", "Outcome"]
    : ["Date", "Time", "Clinician", "Intervention"];
  return (
    <div className="overflow-x-auto border border-surface-border">
      <table className={`${TABLE} [&_tbody_tr:last-child_td]:border-b-0`}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col" className={TH}>
                {column}
              </th>
            ))}
            <th scope="col" className={TH}>
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {records.map((record) => {
            const codes = record.medical_review;
            return (
              <tr
                key={record.id}
                onClick={() => setOpenId(record.id)}
                className="cursor-pointer transition-colors hover:bg-surface-bg"
              >
                <td className={`${TD} whitespace-nowrap tabular-nums`}>
                  {formatDate(record.performed_at)}
                </td>
                <td className={`${TD} whitespace-nowrap tabular-nums`}>
                  {formatTime(record.performed_at)}
                </td>
                <td className={TD}>{record.provider_name || "Not recorded"}</td>
                <td className={TD}>
                  {codes ? vs.label("medical-review-reason", codes.reason) : record.intervention}
                  {record.voided_at && !review && <Corrected />}
                </td>
                {review && (
                  <td className={TD}>
                    {codes ? vs.label("medical-review-outcome", codes.outcome) : "—"}
                    {record.voided_at && <Corrected />}
                  </td>
                )}
                <td className={`${TD} text-right`}>
                  <button
                    type="button"
                    aria-label={`Open the record of ${formatDate(record.performed_at)} ${formatTime(record.performed_at)}`}
                    className="inline-flex items-center gap-1 text-[12.5px] font-semibold text-brand-green hover:underline"
                  >
                    Open <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Corrected() {
  return (
    <span className="ml-2">
      <Tag tone="warn">Corrected</Tag>
    </span>
  );
}
