import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bell } from "lucide-react";
import { NotificationCard } from "../components/NotificationCard";
import { useAuth } from "../auth/useAuth";
import { TOPBAR_ICON_BUTTON } from "./brandTopbar";
import {
  getUnreadNotificationCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type Notification,
} from "../lib/notificationsApi";

const POLL_INTERVAL_MS = 60_000;

/**
 * Notification bell, shown on the right of every shell's topbar. Sign-out
 * moved into the sidebar's profile menu (AppShell.tsx) alongside "My
 * Profile" — one discoverable menu instead of a separate icon button.
 * `notificationsPath` is this shell's full notifications page ("View all").
 */
export function TopbarActions({
  pill,
  notificationsPath,
}: {
  pill: React.ReactNode;
  notificationsPath: string;
}) {
  const { accessToken } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifications, setNotifications] = useState<Notification[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!accessToken) return;
    const poll = () => {
      getUnreadNotificationCount(accessToken)
        .then((r) => setUnreadCount(r.count))
        .catch(() => {
          // Best-effort — a transient failure just means a stale badge until the next poll.
        });
    };
    poll();
    const interval = setInterval(poll, POLL_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [accessToken]);

  useEffect(() => {
    if (!open || !accessToken) return;
    // The dropdown lists unread notices only; read ones stay on the full page.
    listNotifications(accessToken, { unread: true })
      .then((res) => {
        setNotifications(res.results);
        setLoadError(false);
      })
      .catch(() => setLoadError(true));
  }, [open, accessToken]);

  useEffect(() => {
    if (!open) return;
    const handleClick = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, [open]);

  const openNotification = async (notification: Notification) => {
    if (!accessToken) return;
    if (!notification.is_read) {
      try {
        await markNotificationRead(accessToken, notification.id);
        setUnreadCount((c) => Math.max(0, c - 1));
        setNotifications((prev) =>
          (prev ?? []).map((n) => (n.id === notification.id ? { ...n, is_read: true } : n)),
        );
      } catch {
        // Best-effort — still navigate even if marking-read failed.
      }
    }
    setOpen(false);
    if (notification.link) navigate(notification.link);
  };

  const markAllRead = async () => {
    if (!accessToken) return;
    try {
      await markAllNotificationsRead(accessToken);
      setUnreadCount(0);
      setNotifications((prev) => (prev ?? []).map((n) => ({ ...n, is_read: true })));
    } catch {
      // Best-effort only.
    }
  };

  const shown = (notifications ?? []).filter((n) => !n.is_read);

  return (
    <>
      {pill}
      <div className="relative" ref={ref}>
        <button
          type="button"
          aria-label="Notifications"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={`relative ${TOPBAR_ICON_BUTTON}`}
        >
          <Bell className="h-[17px] w-[17px]" />
          {unreadCount > 0 && (
            <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-status-red px-1 text-[9px] font-bold text-on-status">
              {unreadCount > 9 ? "9+" : unreadCount}
            </span>
          )}
        </button>
        {open && (
          <div className="absolute right-0 top-11 z-30 w-[360px] max-w-[calc(100vw-2rem)] animate-scale-in overflow-hidden rounded-[10px] border border-surface-border bg-surface-card shadow-md">
            <div className="flex items-center justify-between border-b border-surface-border px-4 py-3">
              <span className="text-[14px] font-semibold text-ink-900">
                Notifications
                {unreadCount > 0 && (
                  <span className="ml-2 text-[12px] font-normal text-ink-500">
                    {unreadCount} unread
                  </span>
                )}
              </span>
              {unreadCount > 0 && (
                <button
                  type="button"
                  onClick={markAllRead}
                  className="text-[12px] font-semibold text-brand-green hover:underline"
                >
                  Mark all as read
                </button>
              )}
            </div>
            <div className="max-h-[420px] overflow-y-auto">
              {loadError ? (
                <p role="alert" className="px-4 py-6 text-center text-[12.5px] text-status-red">
                  Couldn&apos;t load notifications.
                </p>
              ) : notifications === null ? (
                <p className="px-4 py-6 text-center text-[12.5px] text-ink-500">Loading…</p>
              ) : (
                shown.length === 0 && (
                  <p className="px-4 py-6 text-center text-[12.5px] text-ink-500">
                    You&rsquo;re all caught up.
                  </p>
                )
              )}
              {shown.map((n) => (
                <div key={n.id} className="border-b border-surface-border last:border-b-0">
                  <NotificationCard notification={n} onOpen={openNotification} />
                </div>
              ))}
            </div>
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                navigate(notificationsPath);
              }}
              className="block w-full border-t border-surface-border px-3.5 py-2.5 text-center text-[12px] font-semibold text-brand-green hover:bg-surface-bg"
            >
              View all notifications
            </button>
          </div>
        )}
      </div>
    </>
  );
}
