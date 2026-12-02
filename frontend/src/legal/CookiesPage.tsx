import { useNavigate } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { PublicDpoContact } from "../auth/steps/AuthCard";
import { STORAGE_INVENTORY } from "./storageInventory";

/**
 * Public page (no sign-in): every cookie and browser-storage item CITRAMAC
 * sets, what it is for and how long it lasts. Factual only; it cites no law
 * (guide.md §6).
 */
export function CookiesPage() {
  const navigate = useNavigate();
  return (
    <main className="min-h-screen bg-surface-bg px-4 py-10">
      <div className="mx-auto max-w-3xl rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm sm:p-8">
        <button
          type="button"
          onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/login"))}
          className="mb-4 flex items-center gap-1.5 text-sm font-medium text-brand-green-dark hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          Back
        </button>
        <h1 className="font-display text-xl font-bold text-ink-900">Cookies and browser storage</h1>
        <div className="mt-3 space-y-2 text-sm text-ink-700">
          <p>
            CITRAMAC keeps a small number of items in your browser. Each one either keeps the
            service working (signing you in) or remembers a choice you made on screen. None is used
            for tracking, analytics or advertising, none comes from another company, and no client
            or clinical information is ever stored in your browser.
          </p>
          <p>
            Because every item is needed for the service you asked for, or remembers your own
            choice, there is nothing to switch on or off. You can remove them at any time by signing
            out and clearing this site&rsquo;s data in your browser settings; you will then need to
            sign in again.
          </p>
          <p>
            Fonts and every other file the app needs are served from this site, so opening CITRAMAC
            does not send your address to any other service.
          </p>
        </div>

        <div className="mt-6 overflow-x-auto">
          <table className="w-full min-w-[560px] border-collapse text-left text-sm">
            <caption className="sr-only">Cookies and browser storage used by CITRAMAC</caption>
            <thead>
              <tr className="border-b border-surface-border text-xs uppercase tracking-wide text-ink-500">
                <th scope="col" className="py-2 pr-3 font-semibold">
                  Name
                </th>
                <th scope="col" className="py-2 pr-3 font-semibold">
                  Type
                </th>
                <th scope="col" className="py-2 pr-3 font-semibold">
                  What it is for
                </th>
                <th scope="col" className="py-2 font-semibold">
                  How long
                </th>
              </tr>
            </thead>
            <tbody>
              {STORAGE_INVENTORY.map((item) => (
                <tr key={item.name} className="border-b border-surface-border align-top">
                  <td className="py-2.5 pr-3 font-mono text-xs text-ink-900">{item.name}</td>
                  <td className="whitespace-nowrap py-2.5 pr-3 text-ink-700">{item.kind}</td>
                  <td className="py-2.5 pr-3 text-ink-700">{item.purpose}</td>
                  <td className="py-2.5 text-ink-500">{item.duration}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="mt-6 text-sm text-ink-700">
          Questions about how your information is handled can go to the Data Protection Officer.
        </p>
        <PublicDpoContact className="mt-1 !text-left !text-sm" />
      </div>
    </main>
  );
}
