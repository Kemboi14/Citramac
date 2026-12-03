import { Link } from "react-router-dom";
import { listClientEpisodes } from "../../../lib/carePathwayApi";
import { formatDate } from "../shared/format";
import { clientReportPath } from "../shared/recordRoutes";
import { BTN, BTN_GHOST, BTN_SM } from "../shared/styles";
import { ErrorNote, PageHeader, Tag } from "../shared/ui";
import type { RecordViewProps } from "./types";
import { useRecordData } from "./useRecordData";

/**
 * Episodes of care — every episode the client has had, newest first. An episode
 * stands alone (owner, 2026-12-03): opening one shows its episode record, all
 * that was done in it, with Preview and Download PDF.
 */
export function EpisodesView({ patientId }: RecordViewProps) {
  const { data, error } = useRecordData(
    patientId,
    0,
    (token) => listClientEpisodes(token, patientId),
    "Couldn't load the client's episodes of care.",
  );
  const rows = data?.results ?? null;
  return (
    <div className="animate-fade-in">
      <PageHeader
        title="Episodes of care"
        subtitle="Each episode stands alone. Open one to see everything done in it."
      />
      <ErrorNote>{error}</ErrorNote>
      {rows === null && !error && <p className="text-[13px] text-ink-500">Loading episodes…</p>}
      {rows && rows.length === 0 && (
        <p className="text-[13px] text-ink-500">No episode of care has been opened.</p>
      )}
      <ol className="flex flex-col gap-3">
        {(rows ?? []).map((row, index) => (
          <li
            key={row.id}
            className="flex flex-wrap items-center gap-3 rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm"
          >
            <div className="mr-auto min-w-0">
              <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ink-900">
                Episode {(rows ?? []).length - index}
                {row.open ? <Tag tone="brand">Current</Tag> : <Tag>Ended</Tag>}
                {row.outcome && <Tag tone="brand">{row.outcome}</Tag>}
              </p>
              <p className="text-[12.5px] text-ink-500">
                {formatDate(row.started_at)} – {row.ended_at ? formatDate(row.ended_at) : "now"}
                {row.branch ? ` · ${row.branch}` : ""}
                {row.care_coordinator ? ` · Care coordinator ${row.care_coordinator}` : ""}
              </p>
            </div>
            <Link
              className={`${row.open ? BTN_GHOST : BTN} ${BTN_SM}`}
              to={clientReportPath(patientId, { episode: row.id })}
            >
              Open episode record
            </Link>
          </li>
        ))}
      </ol>
    </div>
  );
}
