import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import * as authApi from "../lib/authApi";
import {
  ApiError,
  setSessionInvalidatedHandler,
  setTokenRefresher,
  type TokenRefreshResult,
} from "../lib/apiClient";
import { decodeAccessToken, type AccessTokenClaims } from "../lib/jwt";
import { getMyProfile, type MyProfile } from "../lib/myProfileApi";
import { ALL_BRANCHES, getWorkingBranch, setWorkingBranch } from "../lib/workingBranch";
import { AuthContext, type LoginOutcome, type ResumeAfterSignIn } from "./authContextObject";

// Re-exported for existing consumers (e.g. steps/TenantLoginStep.tsx) — the
// type itself now lives in authContextObject.ts alongside the context, per
// react-refresh/only-export-components (this file exports only the
// `AuthProvider` component).
export type { LoginOutcome };

const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart", "scroll"] as const;
const RESUME_AFTER_SIGN_IN_KEY = "citramac.resume_after_sign_in";
const ACTIVITY_CHANNEL_KEY = "citramac.session_activity";
const MAX_KEEPALIVE_MS = 15 * 60 * 1000;

function inactivityMessage(): string {
  return "Session Timeout. Please sign in again.";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [profile, setProfile] = useState<MyProfile | null>(null);
  const [profileLoading, setProfileLoading] = useState(false);
  const [profileLoadError, setProfileLoadError] = useState(false);
  const [sessionEndedMessage, setSessionEndedMessage] = useState<string | null>(null);
  const [sessionEndedEmail, setSessionEndedEmail] = useState<string | null>(null);
  const [resumeAfterSignIn, setResumeAfterSignIn] = useState<ResumeAfterSignIn | null>(null);
  const [inactivityWarningSeconds, setInactivityWarningSeconds] = useState<number | null>(null);

  const claimsRef = useRef<AccessTokenClaims | null>(null);
  // Stamped when a session starts (page load, sign-in) and on each renewal.
  const lastRefreshAtRef = useRef(0);
  const lastActivityAtRef = useRef(0);
  const refreshInFlightRef = useRef<Promise<TokenRefreshResult> | null>(null);
  const loggingOutRef = useRef(false);
  const activityChannelRef = useRef<BroadcastChannel | null>(null);
  const claims = useMemo(
    () => (accessToken ? decodeAccessToken(accessToken) : null),
    [accessToken],
  );

  // On first load, a valid refresh_token cookie from a previous session
  // silently restores access — docs/05-AUTHENTICATION-FLOW.md §5.3.
  useEffect(() => {
    let cancelled = false;
    let retryTimer = 0;

    const restoreSession = async (attempt = 0) => {
      try {
        const { access } = await authApi.refresh();
        if (cancelled) return;
        // Opening or reloading the page is activity.
        lastRefreshAtRef.current = Date.now();
        lastActivityAtRef.current = Date.now();
        setProfileLoading(true);
        setProfileLoadError(false);
        setAccessToken(access);
        setIsLoading(false);
      } catch (error) {
        if (cancelled) return;

        if (error instanceof ApiError) {
          const networkFailure = error.status === 0 || error.status >= 500;
          const refreshRace = error.status === 401 && error.code !== "MISSING_REFRESH_TOKEN";

          if (networkFailure) {
            const delay = Math.min(1000 * 2 ** attempt, 10000);
            retryTimer = window.setTimeout(() => {
              void restoreSession(attempt + 1);
            }, delay);
            return;
          }

          if (refreshRace && attempt < 2) {
            retryTimer = window.setTimeout(
              () => {
                void restoreSession(attempt + 1);
              },
              400 * (attempt + 1),
            );
            return;
          }
        }

        setAccessToken(null);
        setIsLoading(false);
      }
    };

    void restoreSession();
    return () => {
      cancelled = true;
      if (retryTimer) window.clearTimeout(retryTimer);
    };
  }, []);

  // apiClient has no React context of its own — this is how it tells us an
  // already-authenticated call came back with a session-ending error (see
  // SESSION_INVALIDATING_CODES there), from anywhere in the app, so the
  // user gets forced back to login with an explanation instead of silently
  // failing whatever page they were on.
  useEffect(() => {
    setSessionInvalidatedHandler((message) => {
      setAccessToken(null);
      setProfile(null);
      setProfileLoading(false);
      setProfileLoadError(false);
      setWorkingBranch("");
      setInactivityWarningSeconds(null);
      setSessionEndedMessage(message);
    });
    return () => setSessionInvalidatedHandler(null);
  }, []);

  const clearSessionEndedMessage = useCallback(() => {
    setSessionEndedMessage(null);
    setSessionEndedEmail(null);
  }, []);
  const clearResumeAfterSignIn = useCallback(() => {
    setResumeAfterSignIn(null);
    try {
      window.sessionStorage.removeItem(RESUME_AFTER_SIGN_IN_KEY);
    } catch {
      // Session storage can be unavailable in privacy modes; in-memory resume
      // state still works for the normal sign-out/sign-in flow.
    }
  }, []);

  // The session timed out (or its refresh cookie is gone): back to sign-in,
  // addressed by name, with their email filled in, and — if the same person
  // signs back in — returned to the page they were on. Unsaved typing on
  // that page is lost, which is why activity keeps the session alive below.
  const endSessionForInactivity = useCallback(() => {
    if (loggingOutRef.current) return;
    const current = claimsRef.current;
    const resume = current
      ? {
          userId: current.user_id,
          path: `${window.location.pathname}${window.location.search}${window.location.hash}`,
        }
      : null;
    setSessionEndedMessage(inactivityMessage());
    setSessionEndedEmail(current?.email ?? null);
    setInactivityWarningSeconds(null);
    setResumeAfterSignIn(resume);
    if (resume) {
      try {
        window.sessionStorage.setItem(RESUME_AFTER_SIGN_IN_KEY, JSON.stringify(resume));
      } catch {
        // Continue with in-memory resume state.
      }
    }
    setAccessToken(null);
    setProfile(null);
    setProfileLoading(false);
    setProfileLoadError(false);
    setWorkingBranch("");
  }, []);

  // One refresh at a time, shared by every caller. A 401 from /auth/refresh/
  // is retried once after a pause: another open tab may have just rotated
  // the shared refresh cookie, and the retry sends the one it wrote.
  // Network/server trouble is "unavailable", never a sign-out.
  const refreshAccessToken = useCallback((): Promise<TokenRefreshResult> => {
    if (!refreshInFlightRef.current) {
      refreshInFlightRef.current = (async (): Promise<TokenRefreshResult> => {
        for (let attempt = 0; attempt < 2; attempt += 1) {
          try {
            const { access } = await authApi.refresh();
            lastRefreshAtRef.current = Date.now();
            setProfileLoading(true);
            setProfileLoadError(false);
            setAccessToken(access);
            return { access };
          } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 401) return "unavailable";
            if (attempt === 0) await new Promise((resolve) => window.setTimeout(resolve, 400));
          }
        }
        return "expired";
      })().finally(() => {
        refreshInFlightRef.current = null;
      });
    }
    return refreshInFlightRef.current;
  }, []);

  // apiClient asks for a new token when a call is refused with 401. Renewed
  // only if someone has used the page since the last renewal, so background
  // polling on an unattended screen can't keep a session open forever.
  useEffect(() => {
    setTokenRefresher(async () => {
      if (lastActivityAtRef.current <= lastRefreshAtRef.current) return "expired";
      return refreshAccessToken();
    }, endSessionForInactivity);
    return () => setTokenRefresher(null, null);
  }, [refreshAccessToken, endSessionForInactivity]);

  const continueSession = useCallback(() => {
    const now = Date.now();
    lastActivityAtRef.current = now;
    setInactivityWarningSeconds(null);
    try {
      activityChannelRef.current?.postMessage({ type: "activity", at: now });
    } catch {
      // Cross-tab activity sharing is best-effort.
    }
    void refreshAccessToken();
  }, [refreshAccessToken]);

  // Broadcast real activity to other tabs so one idle tab cannot sign the
  // same user out while another tab is still being used.
  useEffect(() => {
    if (!accessToken) return;
    if (!("BroadcastChannel" in window)) return;
    const channel = new BroadcastChannel(ACTIVITY_CHANNEL_KEY);
    activityChannelRef.current = channel;
    channel.onmessage = (event: MessageEvent<{ type?: string; at?: number }>) => {
      if (event.data?.type !== "activity" || typeof event.data.at !== "number") return;
      lastActivityAtRef.current = Math.max(lastActivityAtRef.current, event.data.at);
      setInactivityWarningSeconds(null);
    };
    return () => {
      channel.close();
      activityChannelRef.current = null;
    };
  }, [accessToken]);

  // Activity renews only at policy-derived intervals, never on every browser
  // event or background timer. For a 30-minute policy this is at most every
  // 15 minutes; short test policies scale down to at least one second.
  useEffect(() => {
    if (!accessToken) return;
    const onActivity = () => {
      const now = Date.now();
      lastActivityAtRef.current = now;
      setInactivityWarningSeconds(null);
      try {
        activityChannelRef.current?.postMessage({ type: "activity", at: now });
      } catch {
        // Cross-tab activity sharing is best-effort.
      }

      const timeoutMinutes =
        typeof claims?.session_timeout_minutes === "number" ? claims.session_timeout_minutes : 30;
      const timeoutMs = timeoutMinutes * 60 * 1000;
      const keepaliveEveryMs = Math.min(MAX_KEEPALIVE_MS, Math.max(1000, timeoutMs / 2));
      if (now - lastRefreshAtRef.current < keepaliveEveryMs) return;
      void refreshAccessToken().then((result) => {
        if (result === "expired") endSessionForInactivity();
      });
    };
    for (const name of ACTIVITY_EVENTS) {
      window.addEventListener(name, onActivity, { passive: true, capture: true });
    }
    const onVisibility = () => {
      if (document.visibilityState === "visible") onActivity();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      for (const name of ACTIVITY_EVENTS) {
        window.removeEventListener(name, onActivity, { capture: true });
      }
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [accessToken, claims, refreshAccessToken, endSessionForInactivity]);

  const login = useCallback(
    async (
      email: string,
      password: string,
      remember = false,
      noOrganization = false,
    ): Promise<LoginOutcome> => {
      const result = await authApi.login(email, password, remember, noOrganization);
      if ("access" in result) {
        lastRefreshAtRef.current = Date.now();
        lastActivityAtRef.current = Date.now();
        setInactivityWarningSeconds(null);
        setProfileLoading(true);
        setProfileLoadError(false);
        setAccessToken(result.access);
        return { requiresOtp: false };
      }
      return {
        requiresOtp: true,
        otpToken: result.otp_token,
        channel: result.channel,
        deliveryMethods: result.delivery_methods,
      };
    },
    [],
  );

  const loginVerifyOtp = useCallback(async (otpToken: string, otp: string) => {
    const { access } = await authApi.loginVerifyOtp(otpToken, otp);
    lastRefreshAtRef.current = Date.now();
    lastActivityAtRef.current = Date.now();
    setInactivityWarningSeconds(null);
    setProfileLoading(true);
    setProfileLoadError(false);
    setAccessToken(access);
  }, []);

  const logout = useCallback(() => {
    // A deliberate sign-out is not a timeout: no "you were signed out"
    // message even if the logout call itself finds the session expired.
    // The screen signs out at once; the server call finishes in the background.
    // Its response carries Clear-Site-Data "cache", and the browser holds that
    // response until the cache is cleared — awaiting it left the page signed
    // in until a refresh.
    loggingOutRef.current = true;
    const token = accessToken;
    setResumeAfterSignIn(null);
    setInactivityWarningSeconds(null);
    setAccessToken(null);
    setProfile(null);
    setProfileLoading(false);
    setProfileLoadError(false);
    setWorkingBranch("");
    if (token) {
      authApi
        .logout(token)
        .catch((error) => {
          if (!(error instanceof ApiError)) console.error("Sign-out request failed", error);
        })
        .finally(() => {
          loggingOutRef.current = false;
        });
    } else {
      loggingOutRef.current = false;
    }
  }, [accessToken]);

  useEffect(() => {
    claimsRef.current = claims;
  }, [claims]);

  useEffect(() => {
    if (!accessToken || !claims) return;
    const timeoutMinutes =
      typeof claims.session_timeout_minutes === "number" ? claims.session_timeout_minutes : 30;
    const timeoutMs = timeoutMinutes * 60 * 1000;
    const warningMs = Math.min(60 * 1000, timeoutMs / 2);
    const checkInactivity = () => {
      const remainingMs = timeoutMs - (Date.now() - lastActivityAtRef.current);
      if (remainingMs <= 0) {
        setInactivityWarningSeconds(null);
        endSessionForInactivity();
      } else if (remainingMs <= warningMs) {
        setInactivityWarningSeconds(Math.max(1, Math.ceil(remainingMs / 1000)));
      } else {
        setInactivityWarningSeconds(null);
      }
    };
    const timer = window.setInterval(checkInactivity, 1000);
    return () => window.clearInterval(timer);
  }, [accessToken, claims, endSessionForInactivity]);

  const refreshProfile = useCallback(async () => {
    if (!accessToken) return;
    setProfileLoading(true);
    setProfileLoadError(false);
    try {
      setProfile(await getMyProfile(accessToken));
    } catch (error) {
      setProfile(null);
      setProfileLoadError(true);
      console.error("Could not refresh the signed-in user's profile", error);
    } finally {
      setProfileLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    // Re-fetch on every token change (including silent refreshes) so branch
    // or role changes made by an admin show up without a fresh sign-in.
    if (!accessToken) return;
    let ignore = false;
    getMyProfile(accessToken)
      .then((fetched) => {
        if (ignore) return;
        // A branch remembered from earlier that this user can't (or can no
        // longer) work in would make every request fail — fall back to the
        // server's default instead.
        const working = getWorkingBranch();
        const allowed =
          working === ALL_BRANCHES
            ? fetched.all_branches
            : fetched.branches.some((branch) => branch.id === working);
        if (working && !allowed) setWorkingBranch("");
        setProfile(fetched);
      })
      .catch((error) => {
        if (ignore) return;
        setProfile(null);
        setProfileLoadError(true);
        console.error("Could not load the signed-in user's profile", error);
      })
      .finally(() => {
        if (!ignore) setProfileLoading(false);
      });
    return () => {
      ignore = true;
    };
  }, [accessToken]);

  const avatarUrl = profile?.avatar ?? null;

  const value = useMemo(
    () => ({
      accessToken,
      claims,
      isLoading,
      login,
      loginVerifyOtp,
      logout,
      avatarUrl,
      profile,
      profileLoading,
      profileLoadError,
      refreshProfile,
      sessionEndedMessage,
      sessionEndedEmail,
      clearSessionEndedMessage,
      resumeAfterSignIn,
      clearResumeAfterSignIn,
      inactivityWarningSeconds,
      continueSession,
    }),
    [
      accessToken,
      claims,
      isLoading,
      login,
      loginVerifyOtp,
      logout,
      avatarUrl,
      profile,
      profileLoading,
      profileLoadError,
      refreshProfile,
      sessionEndedMessage,
      sessionEndedEmail,
      clearSessionEndedMessage,
      resumeAfterSignIn,
      clearResumeAfterSignIn,
      inactivityWarningSeconds,
      continueSession,
    ],
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
      {inactivityWarningSeconds !== null && (
        <div
          role="alert"
          className="fixed bottom-4 left-1/2 z-[100] flex -translate-x-1/2 items-center gap-4 rounded-lg border border-amber-300 bg-white px-4 py-3 text-sm text-ink-900 shadow-lg"
        >
          <span>Session expires in {inactivityWarningSeconds}s.</span>
          <button
            type="button"
            className="rounded-md bg-brand-green px-3 py-1.5 font-medium text-white"
            onClick={continueSession}
          >
            Continue session
          </button>
        </div>
      )}
    </AuthContext.Provider>
  );
}
