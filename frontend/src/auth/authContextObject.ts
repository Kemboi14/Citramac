import { createContext } from "react";
import type { AccessTokenClaims } from "../lib/jwt";
import type { MfaChannel, MfaDeliveryMethod } from "../lib/authApi";
import type { MyProfile } from "../lib/myProfileApi";

export type LoginOutcome =
  | { requiresOtp: false }
  | {
      requiresOtp: true;
      otpToken: string;
      channel: MfaChannel;
      deliveryMethods: MfaDeliveryMethod[];
    };

export interface AuthContextValue {
  accessToken: string | null;
  claims: AccessTokenClaims | null;
  isLoading: boolean;
  login: (
    email: string,
    password: string,
    remember?: boolean,
    noOrganization?: boolean,
  ) => Promise<LoginOutcome>;
  loginVerifyOtp: (otpToken: string, otp: string) => Promise<void>;
  logout: () => void;
  /** Current user's uploaded profile picture, if any — null until fetched
   * or if never set. Not carried on the JWT (avatars can change without a
   * re-login), see `apps.accounts.views.MyProfileView`. */
  avatarUrl: string | null;
  /** The signed-in user's own profile — organisation, branches, department
   * (`GET /me/profile/`). Null until fetched, and for a moment after each
   * sign-in; drives the topbar organisation · branch pill. */
  profile: MyProfile | null;
  profileLoading: boolean;
  profileLoadError: boolean;
  /** Re-fetches the current user's profile (e.g. right after an avatar
   * upload elsewhere in the app) so every avatar on screen updates. */
  refreshProfile: () => Promise<void>;
  /** Set the moment any authenticated call comes back with a session-ending
   * error (the account/org/branch/department was deactivated mid-session) —
   * LoginPage reads this once to explain why the user landed back here. */
  sessionEndedMessage: string | null;
  /** The signed-out user's email, pre-filled on the sign-in screen after an
   * inactivity sign-out so they only need their password. */
  sessionEndedEmail: string | null;
  clearSessionEndedMessage: () => void;
  inactivityWarningSeconds: number | null;
  continueSession: () => void;
  /** Where to return after an inactivity sign-out — honoured only when the
   * same user signs back in (RootRedirect), never for someone else. */
  resumeAfterSignIn: ResumeAfterSignIn | null;
  clearResumeAfterSignIn: () => void;
}

export interface ResumeAfterSignIn {
  userId: string;
  path: string;
}

// Split from AuthContext.tsx (the `AuthProvider` component) and useAuth.ts
// (the hook) into its own module — a file exporting a React context alongside
// a component or hook breaks Fast Refresh (react-refresh/only-export-components).
export const AuthContext = createContext<AuthContextValue | undefined>(undefined);
