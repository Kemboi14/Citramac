import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ShieldCheck } from "lucide-react";
import { BTN } from "../modules/care/shared/styles";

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
      aria-labelledby="cookie-notice-title"
      className="fixed inset-x-3 bottom-3 z-50 sm:inset-x-auto sm:left-5 sm:bottom-5 sm:w-[22rem]"
    >
      <div className="rounded-xl border border-surface-border bg-surface-card p-4 shadow-xl">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-brand-green-dark" aria-hidden="true" />
          <h2 id="cookie-notice-title" className="text-sm font-semibold text-ink-900">
            Essential cookies only
          </h2>
        </div>
        <p className="mt-1.5 text-[13px] leading-relaxed text-ink-700">
          We use them to keep you signed in and remember your settings. No tracking or advertising.
        </p>
        <div className="mt-3 flex items-center justify-between gap-3">
          <Link
            to="/cookies"
            className="text-[13px] font-medium text-brand-green-dark underline-offset-2 hover:underline"
          >
            Cookie policy
          </Link>
          <button type="button" onClick={dismiss} className={BTN}>
            Got it
          </button>
        </div>
      </div>
    </section>
  );
}
