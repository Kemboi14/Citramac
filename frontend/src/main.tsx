import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
// Fonts are served from this site, not Google Fonts: loading them from Google
// sent every visitor's IP address to a third party on every page.
import "@fontsource/lexend/400.css";
import "@fontsource/lexend/500.css";
import "@fontsource/lexend/600.css";
import "@fontsource/lexend/700.css";
import "@fontsource/lexend/800.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/400-italic.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "./index.css";
import App from "./App.tsx";
import { ErrorBoundary } from "./components/ErrorBoundary.tsx";
import { AuthProvider } from "./auth/AuthContext.tsx";
import { PatientProvider } from "./clinical/PatientContext.tsx";
import { ThemeProvider } from "./theme/useTheme.ts";
import { ThemeUserSync } from "./theme/ThemeUserSync.tsx";
import { applyCachedPlatformTheme, setPlatformTheme } from "./theme/runtimeTheme.ts";
import { GlobalTooltips } from "./components/Tooltip";
import { loadPlatformBranding } from "./lib/brandingApi.ts";

// Paint the last-known platform theme before the first render, then refresh
// it — the branding endpoint is public, so this also themes the login screens.
applyCachedPlatformTheme();
loadPlatformBranding()
  .then((b) => setPlatformTheme(b.theme_overrides))
  .catch(() => {
    // Best-effort — the cached (or stock) palette stays in place.
  });

// A tab opened before a deploy still references the previous build's chunk
// names, which no longer exist. Reload once to pick up the new build instead
// of leaving that screen blank. Forms with unsaved changes warn before unload
// (shared/useAutosaveDraft), so typed clinical work is never discarded silently.
window.addEventListener("vite:preloadError", (event) => {
  const KEY = "citramac.chunk-reload-at";
  let last = 0;
  try {
    last = Number(sessionStorage.getItem(KEY)) || 0;
    sessionStorage.setItem(KEY, String(Date.now()));
  } catch {
    // Storage unavailable: still reload, the 30 s guard just can't apply.
  }
  if (Date.now() - last < 30_000) return; // already reloaded once — let the error surface
  event.preventDefault();
  window.location.reload();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider>
      <ErrorBoundary>
        <BrowserRouter>
          <AuthProvider>
            <ThemeUserSync />
            <PatientProvider>
              <App />
              <GlobalTooltips />
            </PatientProvider>
          </AuthProvider>
        </BrowserRouter>
      </ErrorBoundary>
    </ThemeProvider>
  </StrictMode>,
);
