import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { useAuth } from "./useAuth";

const SESSION_ACTIVITY_CHANNEL = "citramac.session_activity";

class TestBroadcastChannel {
  static instances: TestBroadcastChannel[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  readonly name: string;

  constructor(name: string) {
    this.name = name;
    TestBroadcastChannel.instances.push(this);
  }

  postMessage(data: unknown) {
    for (const channel of TestBroadcastChannel.instances) {
      if (channel !== this && channel.name === this.name) {
        channel.onmessage?.({ data } as MessageEvent);
      }
    }
  }

  close() {
    TestBroadcastChannel.instances = TestBroadcastChannel.instances.filter(
      (channel) => channel !== this,
    );
  }
}

function TestSessionStatus() {
  const { accessToken } = useAuth();
  return <div>{accessToken ? "Signed in" : "Signed out"}</div>;
}

function createAccessToken(timeoutMinutes: number) {
  const payload = btoa(
    JSON.stringify({
      user_id: "user-1",
      organization_id: "org-1",
      branch_ids: [],
      role: "Clinical",
      roles: ["Clinical"],
      email: "doctor@example.test",
      first_name: "Doctor",
      last_name: "User",
      session_timeout_minutes: timeoutMinutes,
      exp: Math.floor(Date.now() / 1000) + 3600,
      iat: Math.floor(Date.now() / 1000),
    }),
  );
  return `header.${payload}.signature`;
}

function stubAuthRequests(timeoutMinutes: number) {
  let refreshCalls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string) => {
      if (url.toString().includes("/auth/refresh/")) {
        refreshCalls += 1;
        return Promise.resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ access: createAccessToken(timeoutMinutes) }),
        });
      }
      return Promise.resolve({
        ok: false,
        status: 404,
        text: async () => JSON.stringify({ error: { code: "NOT_FOUND", message: "" } }),
      });
    }),
  );
  return () => refreshCalls;
}

async function mountSession(timeoutMinutes = 1) {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-16T09:00:00.000Z"));
  const getRefreshCalls = stubAuthRequests(timeoutMinutes);
  render(
    <MemoryRouter>
      <AuthProvider>
        <TestSessionStatus />
      </AuthProvider>
    </MemoryRouter>,
  );
  await act(async () => {
    for (let i = 0; i < 10; i += 1) await Promise.resolve();
  });
  return getRefreshCalls;
}

afterEach(() => {
  cleanup();
  TestBroadcastChannel.instances = [];
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("AuthProvider inactivity behavior", () => {
  it("shows a warning, renews when continued, then expires after another idle timeout", async () => {
    const getRefreshCalls = await mountSession();
    expect(screen.getByText("Signed in")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Session expires in");
    expect(getRefreshCalls()).toBe(1);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Continue session" }));
      for (let i = 0; i < 10; i += 1) await Promise.resolve();
    });
    expect(getRefreshCalls()).toBe(2);
    expect(screen.getByText("Signed in")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(screen.getByText("Signed out")).toBeInTheDocument();
  });

  it("resets the inactivity deadline on user activity", async () => {
    await mountSession();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50_000);
    });
    fireEvent.keyDown(window, { key: "a" });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(59_000);
    });
    expect(screen.getByText("Signed in")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(screen.getByText("Signed out")).toBeInTheDocument();
  });

  it("counts activity received from another tab", async () => {
    Object.defineProperty(window, "BroadcastChannel", {
      configurable: true,
      value: TestBroadcastChannel,
    });
    vi.stubGlobal("BroadcastChannel", TestBroadcastChannel);
    await mountSession();
    const otherTab = new TestBroadcastChannel(SESSION_ACTIVITY_CHANNEL);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50_000);
    });
    act(() => otherTab.postMessage({ type: "activity", at: Date.now() }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(59_000);
    });
    expect(screen.getByText("Signed in")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(screen.getByText("Signed out")).toBeInTheDocument();
  });

  it("refreshes an active session on the policy-derived keepalive interval", async () => {
    const getRefreshCalls = await mountSession(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    fireEvent.pointerDown(window);
    await act(async () => {
      for (let i = 0; i < 10; i += 1) await Promise.resolve();
    });

    expect(getRefreshCalls()).toBe(2);
    expect(screen.getByText("Signed in")).toBeInTheDocument();
  });
});
