/**
 * Every cookie and browser-storage key CITRAMAC sets, for the cookie notice
 * and the /cookies page. All of them are strictly necessary for the service
 * or remember an interface choice the user made; there are no analytics,
 * advertising or third-party cookies, so nothing here waits for consent.
 *
 * Keep this list in step with the code: a new cookie or storage key is added
 * here in the same change (the test beside this file checks the source).
 */
export type StorageKind = "Cookie" | "Local storage" | "Session storage";

export interface StorageItem {
  name: string;
  kind: StorageKind;
  purpose: string;
  duration: string;
}

export const STORAGE_INVENTORY: StorageItem[] = [
  {
    name: "refresh_token (__Host-refresh_token on the demo and live servers)",
    kind: "Cookie",
    purpose:
      "Keeps you signed in. It cannot be read by scripts on the page and is sent only to this site.",
    duration:
      "Until you close the browser, or 7 days if you choose to stay signed in. Removed when you sign out.",
  },
  {
    name: "citramac.cookie-notice.dismissed",
    kind: "Local storage",
    purpose: "Remembers that you have read the cookie notice, so it is not shown again.",
    duration: "Until you clear this site's data in your browser.",
  },
  {
    name: "citramac.theme.platform, citramac.theme.org.<organisation>",
    kind: "Local storage",
    purpose:
      "The platform's and your organisation's colours, so pages open in them without a flash.",
    duration: "Until you clear this site's data in your browser.",
  },
  {
    name: "citramac.branding.platform-logo",
    kind: "Local storage",
    purpose: "The web address of the CITRAMAC logo, so the sign-in page shows it without waiting.",
    duration: "Until you clear this site's data in your browser.",
  },
  {
    name: "citramac.theme.user.<account>",
    kind: "Local storage",
    purpose: "Your light or dark mode choice.",
    duration: "Until you change it back or clear this site's data.",
  },
  {
    name: "citramac.sidebar.collapsed",
    kind: "Local storage",
    purpose: "Whether you collapsed the side menu.",
    duration: "Until you clear this site's data in your browser.",
  },
  {
    name: "psy-pref:<setting>",
    kind: "Local storage",
    purpose:
      "Psychotherapy screen layout choices (panel width, input mode, language, read-aloud). No client information.",
    duration: "Until you clear this site's data in your browser.",
  },
  {
    name: "citramac.workingBranch",
    kind: "Session storage",
    purpose: "The branch you are working in, for this browser tab.",
    duration: "Until the tab is closed.",
  },
  {
    name: "citramac.chunk-reload-at",
    kind: "Session storage",
    purpose: "Stops the page reloading itself more than once after an update.",
    duration: "Until the tab is closed.",
  },
];
