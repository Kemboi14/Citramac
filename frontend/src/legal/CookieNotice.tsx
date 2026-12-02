import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Cookie, X } from "lucide-react";

export const COOKIE_NOTICE_KEY = "citramac.cookie-notice.dismissed";

function wasDismissed(): boolean {
  try {
    return window.localStorage.getItem(COOKIE_NOTICE_KEY) === "1";
  } catch {
    return false; // Storage blocked: show the notice; it is only information.
  }
}

/**
 * Tells every visitor, once, what CITRAMAC keeps in their browser. Everything
 * it keeps is strictly necessary or an interface choice the user made, so
 * there is nothing to accept or refuse: this is a notice, not a consent
 * prompt. The full list is the /cookies page (storageInventory.ts).
 */
export function CookieNotice() {
  const [dismissed, setDismissed] = useState(wasDismissed);
  const { pathname } = useLocation();
  if (dismissed || pathname === "/cookies") return null;

  const dismiss = () => {
    try {
      window.localStorage.setItem(COOKIE_NOTICE_KEY, "1");
    } catch {
      // Not remembered in a private window; it simply shows again next time.
    }
    setDismissed(true);
  };

  return (
    <section
      role="region"
      aria-label="Cookie notice"
      className="fixed inset-x-0 bottom-0 z-50 flex justify-center px-4 pb-4"
    >
      <div className="flex w-full max-w-2xl items-start gap-3 rounded-lg border border-surface-border bg-surface-card p-4 shadow-lg">
        <Cookie className="mt-0.5 h-5 w-5 shrink-0 text-brand-green-dark" aria-hidden="true" />
        <p className="flex-1 text-sm text-ink-700">
          CITRAMAC uses only essential cookies and browser storage: to keep you signed in and to
          remember interface choices such as dark mode. No tracking, analytics or advertising, and
          nothing is shared with other sites.{" "}
          <Link to="/cookies" className="font-medium text-brand-green-dark underline">
            What we store
          </Link>
        </p>
        <button
          type="button"
          onClick={dismiss}
          className="flex shrink-0 items-center gap-1 rounded-md bg-brand-green-dark px-3 py-1.5 text-sm font-semibold text-on-primary hover:bg-brand-green"
        >
          <X className="h-4 w-4" aria-hidden="true" />
          OK
        </button>
      </div>
    </section>
  );
}
