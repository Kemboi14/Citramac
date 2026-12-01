import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { NotificationCard } from "../components/NotificationCard";
import { Pager } from "../components/Pager";
import { ApiError } from "../lib/apiClient";
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type Notification,
  type NotificationCategory,
} from "../lib/notificationsApi";
import { DecisionInbox } from "./care/DecisionInbox";

const CATEGORY_FILTERS: { value: NotificationCategory | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "RISK_ALERT", label: "Risk alerts" },
  { value: "CARE_TASK", label: "Tasks assigned" },
  { value: "LAB_RESULT", label: "Lab results" },
  { value: "PRACTITIONER_PROFILE", label: "Professional profiles" },
  { value: "SUBSCRIPTION", label: "Subscription" },
  { value: "RETENTION", label: "Records retention" },
  { value: "FACILITY_LICENCE", label: "Facility licence" },
  { value: "SYSTEM", label: "System" },
];

const PAGE_SIZE = 25;
const SEARCH_DELAY_MS = 300;

/** Today / Yesterday / Earlier, in the viewer's own timezone. */
function dayGroup(iso: string, now = new Date()): "Today" | "Yesterday" | "Earlier" {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diff = Math.round((day(now) - day(new Date(iso))) / 86_400_000);
  return diff <= 0 ? "Today" : diff === 1 ? "Yesterday" : "Earlier";
}

function groupByDay(items: Notification[]) {
  const groups: { label: string; items: Notification[] }[] = [];
  for (const n of items) {
    const label = dayGroup(n.created_at);
    const last = groups[groups.length - 1];
    if (last?.label === label) last.items.push(n);
    else groups.push({ label, items: [n] });
  }
  return groups;
}

/**
 * Every notification the signed-in user has received — the "View all" page
 * behind the topbar bell (shells/TopbarActions.tsx), mounted in each shell.
 * Filters and search are server-side (`?category=`, `?unread=`, `?q=`), so
 * they apply to the whole history rather than just the page on screen.
 * Entries are grouped Today / Yesterday / Earlier.
 */
export function NotificationsPage({ showDecisionInbox = false }: { showDecisionInbox?: boolean }) {
  const { accessToken } = useAuth();
  const navigate = useNavigate();
  const [category, setCategory] = useState<NotificationCategory | "">("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Notification[]>([]);
  const [count, setCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Bumped to re-fetch the current page (e.g. after "mark all as read").
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!accessToken) return;
    let ignore = false;
    listNotifications(accessToken, {
      page,
      category: category || undefined,
      unread: unreadOnly,
      q: query,
    })
      .then((result) => {
        if (ignore) return;
        setItems(result.results);
        setCount(result.count);
        setError(null);
      })
      .catch((err) => {
        if (!ignore) {
          setError(err instanceof ApiError ? err.message : "Couldn't load notifications.");
        }
      })
      .finally(() => {
        if (!ignore) setLoading(false);
      });
    return () => {
      ignore = true;
    };
  }, [accessToken, page, category, unreadOnly, query, version]);

  // Search runs on the server across the whole history, a moment after typing stops.
  useEffect(() => {
    if (searchText.trim() === query) return;
    const timer = setTimeout(() => {
      setLoading(true);
      setQuery(searchText.trim());
      setPage(1);
    }, SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [searchText, query]);

  // Every filter/page change goes through here, so the loading state is set
  // by the event that caused the re-fetch rather than inside the effect.
  const refetch = (apply: () => void) => {
    setLoading(true);
    apply();
  };

  const open = async (notification: Notification) => {
    if (!accessToken) return;
    if (!notification.is_read) {
      try {
        await markNotificationRead(accessToken, notification.id);
        setItems((prev) =>
          prev.map((n) => (n.id === notification.id ? { ...n, is_read: true } : n)),
        );
      } catch {
        // Best-effort — still follow the link.
      }
    }
    if (notification.link) navigate(notification.link);
  };

  const markAll = async () => {
    if (!accessToken) return;
    try {
      await markAllNotificationsRead(accessToken);
      refetch(() => setVersion((v) => v + 1));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't mark notifications as read.");
    }
  };

  return (
    <div className="flex flex-col gap-6 animate-fade-in">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-brand-green-dark">
            Inbox
          </div>
          <h1 className="font-display text-2xl font-bold text-ink-900">Notifications</h1>
        </div>
        <button
          type="button"
          onClick={markAll}
          className="rounded-md border border-surface-border bg-surface-card px-4 py-2 text-sm font-semibold text-ink-700 transition-colors duration-150 hover:bg-surface-bg"
        >
          Mark all as read
        </button>
      </div>

      {showDecisionInbox && <DecisionInbox />}

      <input
        type="search"
        value={searchText}
        onChange={(e) => setSearchText(e.target.value)}
        placeholder="Search notifications"
        aria-label="Search notifications"
        maxLength={100}
        className="w-full max-w-md rounded-md border border-surface-border bg-surface-card px-3 py-2 text-sm text-ink-900 focus:border-brand-green focus:outline-none"
      />

      <div className="flex flex-wrap items-center gap-2">
        {CATEGORY_FILTERS.map((filter) => (
          <button
            key={filter.value || "all"}
            type="button"
            onClick={() =>
              refetch(() => {
                setCategory(filter.value);
                setPage(1);
              })
            }
            className={`rounded-full px-3 py-1.5 text-[12.5px] font-semibold transition-colors duration-150 ${
              category === filter.value
                ? "bg-brand-green text-on-primary"
                : "border border-surface-border bg-surface-card text-ink-700 hover:bg-surface-bg"
            }`}
          >
            {filter.label}
          </button>
        ))}
        <label className="ml-auto flex items-center gap-2 text-[12.5px] font-medium text-ink-700">
          <input
            type="checkbox"
            checked={unreadOnly}
            onChange={(e) => {
              const checked = e.target.checked;
              refetch(() => {
                setUnreadOnly(checked);
                setPage(1);
              });
            }}
            className="accent-brand-green"
          />
          Unread only
        </label>
        <Pager
          page={page}
          pageSize={PAGE_SIZE}
          total={count}
          shown={items.length}
          disabled={loading}
          onPage={(next) => refetch(() => setPage(next))}
        />
      </div>

      {error && (
        <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">{error}</p>
      )}

      <div className="overflow-hidden rounded-lg border border-surface-border bg-surface-card shadow-sm">
        {loading ? (
          <div className="flex items-center justify-center gap-2 px-4 py-12 text-sm text-ink-500">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading notifications…
          </div>
        ) : items.length === 0 ? (
          <p className="px-4 py-12 text-center text-sm text-ink-500">
            {unreadOnly || category || query
              ? "Nothing matches these filters."
              : "No notifications yet."}
          </p>
        ) : (
          groupByDay(items).map((group) => (
            <section key={group.label} aria-label={group.label}>
              <h2 className="border-b border-surface-border bg-surface-bg px-4 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-ink-500">
                {group.label}
              </h2>
              <ul>
                {group.items.map((n) => (
                  <li key={n.id} className="border-b border-surface-border last:border-b-0">
                    <NotificationCard notification={n} onOpen={open} />
                  </li>
                ))}
              </ul>
            </section>
          ))
        )}
      </div>
    </div>
  );
}
