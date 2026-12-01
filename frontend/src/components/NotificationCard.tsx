import { NotificationIcon } from "./NotificationIcon";
import { timeAgo } from "../lib/notificationFormat";
import type { Notification } from "../lib/notificationsApi";

/**
 * One notification, the same in the topbar dropdown and on the full page:
 * title and time, one line of what happened, then who or what it is about
 * ("Peter Doe · Care plan"). Unread is a bold title plus a dot, and is said
 * in the accessible name, so it never rests on colour alone. Opening it is
 * the caller's `onOpen` (mark read, then follow the link).
 */
export function NotificationCard({
  notification: n,
  onOpen,
}: {
  notification: Notification;
  onOpen: (n: Notification) => void;
}) {
  const reference = [n.subject_label, n.module].filter(Boolean).join(" · ");
  return (
    <button
      type="button"
      onClick={() => onOpen(n)}
      aria-label={[n.is_read ? "" : "Unread:", n.title, n.body, reference]
        .filter(Boolean)
        .join(" ")}
      className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-surface-bg focus-visible:bg-surface-bg focus-visible:outline-none"
    >
      <span className="mt-0.5 flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full bg-brand-green-tint text-brand-green-dark">
        <NotificationIcon notification={n} className="h-4 w-4" />
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex items-baseline justify-between gap-2">
          <span
            className={`truncate text-[13px] ${n.is_read ? "font-medium text-ink-700" : "font-semibold text-ink-900"}`}
          >
            {n.title}
          </span>
          <span
            className="flex-shrink-0 text-[11px] text-ink-400"
            title={new Date(n.created_at).toLocaleString()}
          >
            {timeAgo(n.created_at)}
          </span>
        </span>
        {n.body && (
          <span className="line-clamp-2 text-[12px] leading-snug text-ink-500">{n.body}</span>
        )}
        {reference && (
          <span className="truncate text-[11.5px] font-medium text-ink-700">{reference}</span>
        )}
      </span>
      {!n.is_read && (
        <span
          aria-hidden="true"
          className="mt-2 h-2 w-2 flex-shrink-0 rounded-full bg-brand-green"
        />
      )}
    </button>
  );
}
