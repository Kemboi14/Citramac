import { apiRequest } from "./apiClient";
import type { ThemeOverrides } from "../theme/themeTokens";

// Mirrors apps.tenancy's PlatformBrandingView — the CITRAMAC-the-product
// logo shown in every shell's sidebar and the generic (no-tenant-resolved)
// login screen. Distinct from an Organization's own logo_url, which is
// per-tenant branding shown only on that tenant's branded login screen.

export interface PlatformBranding {
  logo: string | null;
  /** Square icon for the platform console's sidebar only (Super Admin). */
  icon: string | null;
  theme_overrides: ThemeOverrides;
  updated_at: string;
}

export function getPlatformBranding() {
  return apiRequest<PlatformBranding>("/platform/branding/", { method: "GET" });
}

// The sign-in screens show the platform logo. Fetched once per page load and
// shared, with the image download started as soon as its URL is known, so the
// logo doesn't wait for the session check, the card's render and a second
// request in turn. The logo's URL (public, not clinical data) is remembered so
// the next load can show it at once.
const LOGO_CACHE_KEY = "citramac.branding.platform-logo";
let sharedBranding: Promise<PlatformBranding> | null = null;
let knownLogo: string | null = null;

function preloadImage(url: string | null) {
  if (url) new Image().src = url;
}

function readCachedLogo(): string | null {
  try {
    return localStorage.getItem(LOGO_CACHE_KEY);
  } catch {
    return null;
  }
}

function rememberLogo(url: string | null) {
  knownLogo = url;
  try {
    if (url) localStorage.setItem(LOGO_CACHE_KEY, url);
    else localStorage.removeItem(LOGO_CACHE_KEY);
  } catch {
    // Storage unavailable: the logo still shows once the request returns.
  }
}

/** The platform branding, one request per page load shared by every caller. */
export function loadPlatformBranding(): Promise<PlatformBranding> {
  if (!sharedBranding) {
    preloadImage(cachedPlatformLogo());
    sharedBranding = getPlatformBranding().then(
      (branding) => {
        rememberLogo(branding.logo);
        preloadImage(branding.logo);
        return branding;
      },
      (error: unknown) => {
        sharedBranding = null; // let a later caller try again
        throw error;
      },
    );
  }
  return sharedBranding;
}

/** Forget this load's branding and the remembered logo (tests start each case clean). */
export function resetPlatformBrandingCache() {
  sharedBranding = null;
  rememberLogo(null);
}

/** The logo URL known right now (this load, else the last one), for a first paint without waiting. */
export function cachedPlatformLogo(): string | null {
  return knownLogo ?? readCachedLogo();
}

export function uploadPlatformLogo(accessToken: string, file: File) {
  const body = new FormData();
  body.append("logo", file);
  return apiRequest<PlatformBranding>("/platform/branding/", {
    method: "POST",
    body,
    accessToken,
  });
}

/** The platform console's sidebar icon (Super Admin only); the logo is untouched. */
export function uploadPlatformIcon(accessToken: string, file: File) {
  const body = new FormData();
  body.append("icon", file);
  return apiRequest<PlatformBranding>("/platform/branding/", {
    method: "POST",
    body,
    accessToken,
  });
}

/** Platform-wide light/dark palette (every color token, including status
 * colors) — the baseline every user sees, including Super Admin, who has no
 * Organization to theme. An org's own theme applies on top of this, not
 * instead of it. */
export function updatePlatformTheme(
  accessToken: string,
  themeOverrides: PlatformBranding["theme_overrides"],
) {
  return apiRequest<PlatformBranding>("/platform/branding/", {
    method: "PATCH",
    body: { theme_overrides: themeOverrides },
    accessToken,
  });
}
