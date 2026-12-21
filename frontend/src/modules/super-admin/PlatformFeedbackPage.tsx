import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { StarDisplay } from "../../components/StarRating";
import { useAuth } from "../../auth/useAuth";
import { ApiError } from "../../lib/apiClient";
import {
  listPlatformFeedback,
  sentOn,
  type PlatformFeedbackPage as Page,
} from "../../lib/feedbackApi";

const CARD = "rounded-lg border border-surface-border bg-surface-card shadow-sm";
const TH =
  "border-b border-surface-border bg-surface-bg px-3.5 py-2.5 text-left text-[11px] font-semibold uppercase tracking-wide text-ink-500";
const TD = "border-b border-surface-border px-3.5 py-3 align-middle text-[13px] text-ink-900";
const INPUT =
  "rounded-lg border border-surface-border bg-surface-bg px-2.5 py-2 text-[13px] text-ink-900 outline-none focus:border-brand-green focus:bg-surface-card";
const SECONDARY_BTN =
  "inline-flex items-center justify-center rounded-[9px] border border-surface-border bg-surface-card px-3 py-1 text-xs font-semibold text-ink-700 hover:bg-surface-bg disabled:cursor-not-allowed disabled:opacity-50";

/** Super Admin: feedback from every organisation and branch, newest first. */
export function PlatformFeedbackPage() {
  const { accessToken } = useAuth();
  const [organization, setOrganization] = useState("");
  const [branch, setBranch] = useState("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Page | null>(null);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();

  useEffect(() => {
    const id = window.setTimeout(() => {
      setQ(search.trim());
      setPage(1);
    }, 300);
    return () => window.clearTimeout(id);
  }, [search]);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    listPlatformFeedback(accessToken, { organization, branch, q, page })
      .then((loaded) => {
        if (!cancelled) {
          setData(loaded);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled)
          setError(err instanceof ApiError ? err.message : "Feedback could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, organization, branch, q, page]);

  const branches = data?.organizations.find((o) => o.id === organization)?.branches ?? [];
  const pages = data ? Math.max(1, Math.ceil(data.count / data.page_size)) : 1;

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="font-display text-xl font-bold text-ink-900">User Feedback</h1>
        <p className="mt-1 text-[13px] text-ink-600">
          Feedback from staff in every organisation and branch, newest first. Entries are never
          edited.
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <select
          className={INPUT}
          aria-label="Organisation"
          value={organization}
          onChange={(e) => {
            setOrganization(e.target.value);
            setBranch("");
            setPage(1);
          }}
        >
          <option value="">All organisations</option>
          {data?.organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </select>
        <select
          className={INPUT}
          aria-label="Branch"
          value={branch}
          disabled={!organization}
          onChange={(e) => {
            setBranch(e.target.value);
            setPage(1);
          }}
        >
          <option value="">All branches</option>
          {branches.map((b) => (
            <option key={b.id} value={b.id}>
              {b.name}
            </option>
          ))}
        </select>
        <input
          aria-label="Search name, role or feedback"
          className={`${INPUT} w-64`}
          type="search"
          placeholder="Search name, role or feedback"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {data && (
          <span className="text-[12.5px] text-ink-500">
            {data.count} {data.count === 1 ? "entry" : "entries"}
          </span>
        )}
      </div>

      {error && <p className="text-[13px] text-status-red">{error}</p>}

      <div className={`${CARD} overflow-x-auto`}>
        <table className="w-full min-w-[760px] border-collapse">
          <thead>
            <tr>
              <th className={TH}>Sent</th>
              <th className={TH}>Given by</th>
              <th className={TH}>Organisation</th>
              <th className={TH}>Branch</th>
              <th className={TH}>Rating</th>
              <th className={TH}>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {data?.results.map((entry) => (
              <tr
                key={entry.id}
                className="cursor-pointer hover:bg-surface-bg"
                onClick={() => navigate(entry.id)}
              >
                <td className={`${TD} whitespace-nowrap text-ink-600`}>
                  {sentOn(entry.created_at)}
                </td>
                <td className={`${TD} font-medium`}>{entry.name}</td>
                <td className={TD}>{entry.organization_name}</td>
                <td className={TD}>{entry.branch_name || "—"}</td>
                <td className={TD}>
                  <StarDisplay value={entry.rating} />
                </td>
                <td className={`${TD} text-right`}>
                  <button
                    type="button"
                    className={SECONDARY_BTN}
                    onClick={(e) => {
                      e.stopPropagation();
                      navigate(entry.id);
                    }}
                  >
                    View
                  </button>
                </td>
              </tr>
            ))}
            {data && data.results.length === 0 && (
              <tr>
                <td className={`${TD} text-center text-ink-500`} colSpan={6}>
                  No feedback yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {pages > 1 && (
        <div className="flex items-center gap-2 text-[12.5px] text-ink-600">
          <button
            type="button"
            className={SECONDARY_BTN}
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </button>
          Page {page} of {pages}
          <button
            type="button"
            className={SECONDARY_BTN}
            disabled={page >= pages}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
}
