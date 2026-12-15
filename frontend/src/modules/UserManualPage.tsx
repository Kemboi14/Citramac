import { ChevronLeft, ChevronRight, Download, Minus, Plus, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { BookGL, webglAvailable } from "./BookGL";

// The user training manual as a flipbook: the cover on its own, then two-page
// spreads that turn like a book. Pages are images of the printed manual
// (public/manual), so the book and the PDF download always match.

const PAGE_COUNT = 44;
// Page 0 is the inside of the back cover: white, with the logo faintly in the middle.
const pageSrc = (n: number) =>
  n === 0 ? "/manual/page-blank.webp" : `/manual/page-${String(n).padStart(2, "0")}.webp`;
const thumbSrc = (n: number) => `/manual/thumb-${String(n).padStart(2, "0")}.webp`;
const PDF = "/manual/citramac-user-manual.pdf";
const TURN_MS = 950;

/** The inside of the back cover (see pageSrc). */
const BLANK = 0;

/**
 * Spreads like a bound book: the cover alone on the right, the pages in pairs,
 * then the back cover alone, so turning the last page closes the book.
 */
function buildSpreads(count: number): (number | null)[][] {
  const out: (number | null)[][] = [[null, 1]];
  // Inside pages in pairs; an odd one out faces the blank inside of the back cover.
  for (let n = 2; n < count; n += 2) out.push([n, n + 1 < count ? n + 1 : BLANK]);
  out.push([count, null]);
  return out;
}

// A paper leaf: it lifts off the spine, bows toward the reader mid-turn and
// settles flat, rather than swinging like a rigid card.
const TURN_CSS = `
@keyframes manual-turn-next {
  0%   { transform: rotateY(0deg) translateZ(0) skewY(0deg); }
  35%  { transform: rotateY(-55deg) translateZ(40px) skewY(-4deg) scaleX(.97); }
  65%  { transform: rotateY(-125deg) translateZ(40px) skewY(4deg) scaleX(.97); }
  100% { transform: rotateY(-180deg) translateZ(0) skewY(0deg); }
}
@keyframes manual-turn-prev {
  0%   { transform: rotateY(0deg) translateZ(0) skewY(0deg); }
  35%  { transform: rotateY(55deg) translateZ(40px) skewY(4deg) scaleX(.97); }
  65%  { transform: rotateY(125deg) translateZ(40px) skewY(-4deg) scaleX(.97); }
  100% { transform: rotateY(180deg) translateZ(0) skewY(0deg); }
}
@keyframes manual-dim   { 0% { opacity: 0; } 100% { opacity: 1; } }
@keyframes manual-light { 0% { opacity: 1; } 100% { opacity: 0; } }
@keyframes manual-cast  { 0% { opacity: 0; } 45% { opacity: 1; } 100% { opacity: 0; } }
@keyframes manual-open  {
  0%   { transform: translateY(36px) scale(.94); opacity: 0; }
  100% { transform: none; opacity: 1; }
}
@keyframes manual-spin  { to { transform: rotate(360deg); } }
`;

function useSinglePage() {
  const query = "(max-width: 900px)";
  const [single, setSingle] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setSingle(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return single;
}

function Page({ n }: { n: number | null }) {
  if (n === null) return <div className="h-full w-full" />;

  return (
    <div className="relative h-full w-full overflow-hidden bg-white">
      <img
        src={pageSrc(n)}
        alt={`Page ${n}`}
        draggable={false}
        className="h-full w-full select-none object-cover"
      />
    </div>
  );
}

export function UserManualPage() {
  const navigate = useNavigate();
  const close = useCallback(() => {
    if (window.history.length > 1) navigate(-1);
    else navigate("..");
  }, [navigate]);
  // Open with the book easing in, like lifting it off the shelf.
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setOpened(true));
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      cancelAnimationFrame(frame);
      document.body.style.overflow = overflow;
    };
  }, []);
  // Hold the reveal until the first pages are decoded, so nothing pops in.
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let live = true;
    Promise.all(
      [1, 2, 3].map(
        (n) =>
          new Promise<void>((done) => {
            const img = new Image();
            img.onload = img.onerror = () => done();
            img.src = pageSrc(n);
          }),
      ),
    ).then(() => live && setReady(true));
    return () => {
      live = false;
    };
  }, []);
  const single = useSinglePage();
  // The 3D book bends pages like paper; without WebGL the flat book stands in.
  const gl = useMemo(() => webglAvailable(), []);
  const spreads = useMemo(() => buildSpreads(PAGE_COUNT), []);
  const reduceMotion = useMemo(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    [],
  );
  // `page` is the page in view (single mode) or the first page of the spread.
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [turn, setTurn] = useState<null | { dir: "next" | "prev"; to: number; go: boolean }>(null);
  // What the clinician is typing in the page box; null shows the page in view.
  const [draft, setDraft] = useState<string | null>(null);
  const thumbs = useRef<HTMLDivElement>(null);
  // The stage's free space decides the page size, so the book always fits.
  const stage = useRef<HTMLDivElement>(null);
  const [pageW, setPageW] = useState(360);
  const [fit, setFit] = useState<"width" | "page">("page");
  const [showPages, setShowPages] = useState(false);
  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const measure = () => {
      const w = el.clientWidth - 112 - 16; // room for the arrows and a scrollbar
      const h = el.clientHeight - 32;
      const byWidth = single ? w : w / 2;
      const byHeight = (h * 210) / 297;
      // Fit width fills the screen side to side and reads by scrolling down;
      // fit page shows the whole spread at once.
      setPageW(Math.max(200, Math.floor(fit === "width" ? byWidth : Math.min(byWidth, byHeight))));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [single, fit, showPages]);

  const spreadIndex = spreads.findIndex((s) => s.includes(page));
  const current = spreads[Math.max(0, spreadIndex)];
  const shown = useMemo(
    () => (single ? [page] : current.filter((n): n is number => n !== null && n !== BLANK)),
    [single, page, current],
  );

  const goTo = useCallback(
    (target: number) => {
      const to = Math.min(PAGE_COUNT, Math.max(1, target));
      if (turn) return;
      if (single || reduceMotion) {
        setPage(to);
        return;
      }
      const toIndex = spreads.findIndex((s) => s.includes(to));
      if (toIndex === spreadIndex) return;
      setTurn({ dir: toIndex > spreadIndex ? "next" : "prev", to, go: false });
    },
    [turn, single, reduceMotion, spreads, spreadIndex],
  );

  // Start the leaf turning on the frame after it is placed, then settle.
  useEffect(() => {
    if (!turn) return;
    if (!turn.go) {
      const frame = requestAnimationFrame(() => setTurn((t) => (t ? { ...t, go: true } : t)));
      return () => cancelAnimationFrame(frame);
    }
    const timer = window.setTimeout(() => {
      setPage(turn.to);
      setTurn(null);
    }, TURN_MS);
    return () => window.clearTimeout(timer);
  }, [turn]);

  const autoOpened = useRef(false);
  useEffect(() => {
    if (!ready || single || reduceMotion || autoOpened.current) return;
    autoOpened.current = true;
    const timer = window.setTimeout(() => {
      if (page === 1) goTo(2);
    }, 1100);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once, when the book is shown.
  }, [ready]);

  const next = useCallback(
    () => goTo(single ? page + 1 : Math.max(...shown) + 1),
    [goTo, single, page, shown],
  );
  const prev = useCallback(
    () => goTo(single ? page - 1 : (current[0] ?? 1) - 1),
    [goTo, single, page, current],
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT") return;
      if (e.key === "ArrowRight") next();
      if (e.key === "ArrowLeft") prev();
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [next, prev, close]);

  useEffect(() => {
    // Scroll the strip only — scrollIntoView would also scroll the page.
    const strip = thumbs.current;
    const item = strip?.querySelector<HTMLElement>(`[data-page="${shown[0]}"]`);
    if (strip && item) {
      const vertical = strip.scrollHeight > strip.clientHeight;
      strip.scrollTo({
        top: vertical ? item.offsetTop - strip.offsetTop - 16 : 0,
        left: vertical ? 0 : item.offsetLeft - strip.offsetLeft - 16,
        behavior: reduceMotion ? "auto" : "smooth",
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- follow the page in view only.
  }, [page, single]);

  const atStart = shown[0] === 1;
  const atEnd = shown[shown.length - 1] === PAGE_COUNT;

  // During a turn: what lies under the leaf, and the leaf's two faces.
  const target = turn ? spreads[spreads.findIndex((s) => s.includes(turn.to))] : null;
  const under =
    turn && target
      ? turn.dir === "next"
        ? [current[0], target[1]]
        : [target[0], current[1]]
      : current;
  const leaf =
    turn && target
      ? turn.dir === "next"
        ? { front: current[1], back: target[0] }
        : { front: current[0], back: target[1] }
      : null;

  // Zoom changes the real size, so pages are redrawn sharp, never stretched.
  const bookW = Math.round(pageW * zoom);
  // A closed book (a cover alone) sits centred. Opening, it slides over as the
  // cover turns; closing, it slides only once the last leaf has landed, since
  // moving the book under a leaf still turning made it shake.
  const closedFront = !single && (target ?? current)[0] === null;
  const closedBack = !single && current[1] === null;
  const shift = Math.round(closedFront ? -bookW / 2 : closedBack ? bookW / 2 : 0);

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="User training manual"
      className={`fixed inset-0 z-[100] flex flex-col bg-[#0f1a17] text-white transition-opacity duration-300 lg:flex-row ${opened ? "opacity-100" : "opacity-0"}`}
    >
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        {/* A quiet bar: nothing but the way out, so the book has the stage. */}
        <style>{TURN_CSS}</style>
        <header className="flex h-[56px] flex-shrink-0 items-center justify-end gap-2 bg-[#060c0b] px-4">
          <div className="mr-auto flex items-center gap-1 rounded-full bg-white/5 p-1 text-[12.5px] font-semibold">
            {(
              [
                ["width", "Fit width"],
                ["page", "Whole page"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={fit === key}
                onClick={() => {
                  setFit(key);
                  setZoom(1);
                }}
                className={`rounded-full px-3.5 py-1.5 ${fit === key ? "bg-white text-[#0f1a17]" : "text-white/70 hover:text-white"}`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            aria-pressed={showPages}
            onClick={() => setShowPages((v) => !v)}
            className={`rounded-full px-3.5 py-2 text-[12.5px] font-semibold ${showPages ? "bg-white/15 text-white" : "text-white/70 hover:bg-white/10 hover:text-white"}`}
          >
            Pages {shown[0]}/{PAGE_COUNT}
          </button>
          <a
            href={PDF}
            download="CITRAMAC user training manual.pdf"
            aria-label="Download PDF"
            title="Download PDF"
            className="grid h-10 w-10 place-items-center rounded-full text-white/70 hover:bg-white/10 hover:text-white"
          >
            <Download className="h-5 w-5" />
          </a>
          <button
            type="button"
            aria-label="Close manual"
            title="Close (Esc)"
            onClick={close}
            className="grid h-11 w-11 place-items-center rounded-full bg-white/10 text-white hover:bg-white/20"
          >
            <X className="h-7 w-7" strokeWidth={2.25} />
          </button>
        </header>

        <div ref={stage} className="relative flex min-h-[320px] flex-1 overflow-auto px-14 py-4">
          <button
            type="button"
            aria-label="Previous page"
            onClick={prev}
            disabled={atStart || !!turn}
            className="absolute left-3 top-1/2 z-20 grid h-11 w-11 -translate-y-1/2 place-items-center rounded-full text-white/80 hover:bg-white/10 disabled:opacity-25"
          >
            <ChevronLeft className="h-7 w-7" />
          </button>

          {!ready && (
            <div
              role="status"
              aria-label="Opening the manual"
              className="absolute h-10 w-10 rounded-full border-2 border-white/15 border-t-brand-amber"
              style={{ animation: "manual-spin 800ms linear infinite" }}
            />
          )}
          <div
            className="m-auto flex-shrink-0"
            style={{
              visibility: ready ? "visible" : "hidden",
              animation:
                reduceMotion || !ready
                  ? undefined
                  : "manual-open 800ms cubic-bezier(.16,1,.3,1) backwards",
            }}
          >
            {single ? (
              <div
                className="shadow-[0_24px_60px_rgba(0,0,0,.55)]"
                style={{ width: bookW, aspectRatio: "210 / 297" }}
              >
                <Page n={page} />
              </div>
            ) : (
              <div
                className={`relative isolate flex ${turn ? "[perspective:2600px]" : ""}`}
                style={{
                  width: bookW * 2,
                  aspectRatio: "420 / 297",
                  transform: shift ? `translateX(${shift}px)` : undefined,
                  transition: reduceMotion
                    ? undefined
                    : `transform ${TURN_MS}ms cubic-bezier(.45,.05,.3,1)`,
                }}
                aria-live="polite"
              >
                {/* One soft shadow under the whole book, so it reads as bound. */}
                <div
                  aria-hidden
                  className="absolute inset-y-0 -z-10 shadow-[0_12px_32px_rgba(0,0,0,.28)]"
                  style={{
                    left: closedFront ? "50%" : 0,
                    right: closedBack ? "50%" : 0,
                    transition: reduceMotion
                      ? undefined
                      : `left ${TURN_MS}ms cubic-bezier(.45,.05,.3,1), right ${TURN_MS}ms cubic-bezier(.45,.05,.3,1)`,
                  }}
                />
                {gl && (
                  <div
                    aria-hidden
                    className="absolute inset-0 z-20"
                    style={{ visibility: turn ? "visible" : "hidden" }}
                  >
                    <BookGL
                      pageW={bookW}
                      pageCount={PAGE_COUNT}
                      left={under[0]}
                      right={under[1]}
                      leaf={leaf}
                      turn={turn}
                      turnMs={TURN_MS}
                    />
                  </div>
                )}
                <div className="h-full w-1/2">
                  <Page n={under[0]} />
                </div>
                <div className="h-full w-1/2">
                  <Page n={under[1]} />
                </div>

                {!gl && leaf && turn && (
                  <>
                    {/* The shadow the lifting leaf throws on the page beneath. */}
                    <div
                      aria-hidden
                      className={`pointer-events-none absolute top-0 z-10 h-full w-1/2 ${turn.dir === "next" ? "left-1/2 bg-gradient-to-r" : "left-0 bg-gradient-to-l"} from-black/45 via-black/15 to-transparent`}
                      style={{
                        animation: turn.go
                          ? `manual-cast ${TURN_MS}ms ease-in-out forwards`
                          : undefined,
                        opacity: 0,
                      }}
                    />
                    <div
                      aria-hidden
                      className={`absolute top-0 z-20 h-full w-1/2 [transform-style:preserve-3d] ${turn.dir === "next" ? "left-1/2 origin-left" : "left-0 origin-right"}`}
                      style={{
                        animation: turn.go
                          ? `manual-turn-${turn.dir} ${TURN_MS}ms cubic-bezier(.45,.05,.3,1) forwards`
                          : undefined,
                      }}
                    >
                      <div className="absolute inset-0 overflow-hidden shadow-[0_10px_40px_rgba(0,0,0,.45)] [backface-visibility:hidden]">
                        <Page n={leaf.front} />
                        {/* The face darkens as it tips away from the light. */}
                        <div
                          className={`absolute inset-0 ${turn.dir === "next" ? "bg-gradient-to-r" : "bg-gradient-to-l"} from-black/50 via-black/10 to-white/10`}
                          style={{
                            animation: turn.go
                              ? `manual-dim ${TURN_MS}ms ease-in forwards`
                              : undefined,
                            opacity: 0,
                          }}
                        />
                      </div>
                      <div className="absolute inset-0 overflow-hidden shadow-[0_10px_40px_rgba(0,0,0,.45)] [backface-visibility:hidden] [transform:rotateY(180deg)]">
                        <Page n={leaf.back} />
                        {/* …and the back brightens as it lands. */}
                        <div
                          className={`absolute inset-0 ${turn.dir === "next" ? "bg-gradient-to-l" : "bg-gradient-to-r"} from-black/50 via-black/10 to-white/10`}
                          style={{
                            animation: turn.go
                              ? `manual-light ${TURN_MS}ms ease-out forwards`
                              : undefined,
                          }}
                        />
                      </div>
                    </div>
                  </>
                )}
                <span className="sr-only">
                  {shown.length > 1 ? `Pages ${shown[0]} and ${shown[1]}` : `Page ${shown[0]}`}
                </span>
              </div>
            )}
          </div>

          <button
            type="button"
            aria-label="Next page"
            onClick={next}
            disabled={atEnd || !!turn}
            className="absolute right-3 top-1/2 z-20 grid h-11 w-11 -translate-y-1/2 place-items-center rounded-full text-white/80 hover:bg-white/10 disabled:opacity-25"
          >
            <ChevronRight className="h-7 w-7" />
          </button>
        </div>
      </div>

      {showPages && (
        <aside className="flex max-h-[220px] w-full flex-col border-t border-white/10 bg-[#081210] lg:max-h-none lg:w-[260px] lg:border-l lg:border-t-0">
          <div className="flex items-center justify-center gap-2 border-b border-white/10 px-4 py-3 text-[14px]">
            <button
              type="button"
              aria-label="Previous page"
              onClick={prev}
              disabled={atStart || !!turn}
              className="rounded-md p-1 hover:bg-white/10 disabled:opacity-25"
            >
              <ChevronLeft className="h-5 w-5" />
            </button>
            <input
              aria-label="Page number"
              inputMode="numeric"
              value={draft ?? String(shown[0] ?? 1)}
              onChange={(e) => setDraft(e.target.value.replace(/\D/g, ""))}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                goTo(Number(draft) || 1);
                setDraft(null);
              }}
              onBlur={() => {
                if (draft !== null) goTo(Number(draft) || 1);
                setDraft(null);
              }}
              className="w-12 rounded-md border border-white/15 bg-white/5 py-1 text-center text-white outline-none focus:border-brand-amber"
            />
            <span className="text-white/60">/ {PAGE_COUNT}</span>
            <button
              type="button"
              aria-label="Next page"
              onClick={next}
              disabled={atEnd || !!turn}
              className="rounded-md p-1 hover:bg-white/10 disabled:opacity-25"
            >
              <ChevronRight className="h-5 w-5" />
            </button>
          </div>

          <div
            ref={thumbs}
            className="flex gap-3 overflow-auto p-4 lg:min-h-0 lg:flex-1 lg:flex-col"
          >
            {Array.from({ length: PAGE_COUNT }, (_, i) => i + 1).map((n) => {
              const active = shown.includes(n);
              return (
                <button
                  key={n}
                  type="button"
                  data-page={n}
                  onClick={() => goTo(n)}
                  aria-label={`Go to page ${n}`}
                  aria-current={active ? "page" : undefined}
                  className={`flex flex-shrink-0 flex-col items-center gap-1.5 rounded-lg p-2 ${active ? "bg-white/10" : "hover:bg-white/5"}`}
                >
                  <img
                    src={thumbSrc(n)}
                    alt=""
                    loading="lazy"
                    className={`w-[110px] rounded-[4px] lg:w-full ${active ? "ring-2 ring-brand-amber" : "opacity-80"}`}
                  />
                  <span className="text-[12px] text-white/70">{n}</span>
                </button>
              );
            })}
          </div>

          <div className="mt-auto flex items-center gap-3 border-t border-white/10 px-4 py-3">
            <button
              type="button"
              aria-label="Zoom out"
              onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.2).toFixed(1)))}
              className="rounded-md p-1 hover:bg-white/10"
            >
              <Minus className="h-4 w-4" />
            </button>
            <input
              type="range"
              aria-label="Zoom"
              min={0.6}
              max={2.6}
              step={0.1}
              value={zoom}
              onChange={(e) => setZoom(Number(e.target.value))}
              className="flex-1 accent-[var(--brand-amber)]"
            />
            <button
              type="button"
              aria-label="Zoom in"
              onClick={() => setZoom((z) => Math.min(2.6, +(z + 0.2).toFixed(1)))}
              className="rounded-md p-1 hover:bg-white/10"
            >
              <Plus className="h-4 w-4" />
            </button>
          </div>
        </aside>
      )}
    </div>,
    document.body,
  );
}
