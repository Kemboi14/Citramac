import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { Notification } from "../lib/notificationsApi";
import { NotificationCard } from "./NotificationCard";
import { NotificationsPage } from "../modules/NotificationsPage";
import { TopbarActions } from "../shells/TopbarActions";

const now = new Date();
const daysAgo = (d: number) => new Date(now.getTime() - d * 86_400_000).toISOString();

const NOTICES: Notification[] = [
  {
    id: "n1",
    category: "CARE_TASK",
    severity: "INFO",
    title: "Intervention assigned",
    body: "An intervention on the care plan was assigned to you by Jane.",
    subject_label: "Peter Doe",
    module: "Care plan",
    link: "/clinical/clients/p1/actions/detox",
    is_read: false,
    created_at: now.toISOString(),
  },
  {
    id: "n2",
    category: "SYSTEM",
    severity: "INFO",
    title: "Subscription renewed",
    body: "",
    subject_label: "",
    module: "",
    link: "",
    is_read: true,
    created_at: daysAgo(5),
  },
];

const page = { count: NOTICES.length, next: null, previous: null, results: NOTICES };
const list = vi.fn<(token: string, opts?: unknown) => Promise<typeof page>>(() =>
  Promise.resolve(page),
);
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ accessToken: "t" }) }));
vi.mock("../modules/care/DecisionInbox", () => ({ DecisionInbox: () => null }));
vi.mock("../lib/notificationsApi", () => ({
  listNotifications: (token: string, opts?: unknown) => list(token, opts),
  getUnreadNotificationCount: () => Promise.resolve({ count: 1 }),
  markNotificationRead: vi.fn(() => Promise.resolve({})),
  markAllNotificationsRead: vi.fn(() => Promise.resolve({})),
}));

describe("NotificationCard", () => {
  it("shows title, one line, the client and module, and says it is unread", () => {
    const onOpen = vi.fn();
    render(<NotificationCard notification={NOTICES[0]} onOpen={onOpen} />);
    expect(screen.getByText("Peter Doe · Care plan")).toBeInTheDocument();
    const card = screen.getByRole("button", { name: /^Unread: Intervention assigned/ });
    fireEvent.click(card);
    expect(onOpen).toHaveBeenCalledWith(NOTICES[0]);
  });
});

describe("Notification dropdown", () => {
  it("lists unread notices only", async () => {
    render(
      <MemoryRouter>
        <TopbarActions pill={null} notificationsPath="/clinical/notifications" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Intervention assigned")).toBeInTheDocument();
    expect(screen.queryByText("Subscription renewed")).not.toBeInTheDocument();
    expect(list).toHaveBeenCalledWith("t", expect.objectContaining({ unread: true }));
  });
});

describe("Notifications page", () => {
  it("groups by day and searches on the server", async () => {
    render(
      <MemoryRouter>
        <NotificationsPage />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("heading", { name: "Today" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Earlier" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search notifications" }), {
      target: { value: "peter" },
    });
    await vi.waitFor(() =>
      expect(list).toHaveBeenLastCalledWith("t", expect.objectContaining({ q: "peter", page: 1 })),
    );
  });
});
