import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { TOUR_STEPS, markTourSeen } from "../lib/tour";
import { cx } from "./ui";

/**
 * First-time-user walkthrough. Step 0 is a centred welcome dialog; steps 1..N are coach marks that navigate to a page,
 * highlight the element marked `data-tour="<key>"` and show a popover next to it. On narrow screens (<768px), or when
 * the target is missing or hidden, the popover becomes a bottom sheet with no spotlight.
 * Mounted only while open, so state resets on every start.
 */

const N = TOUR_STEPS.length;
const PAD = 6; // spotlight padding around the target
const GAP = 12; // gap between target and popover
const EDGE = 12; // minimum distance from the viewport edge

interface Box { top: number; left: number; width: number; height: number }

const reducedMotion = () => typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function isVisible(el: HTMLElement): boolean {
  if (el.getClientRects().length === 0) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
}

const btnPrimary = "rounded-lg bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2";
const btnSecondary = "rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2";
const btnQuiet = "rounded-lg px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500";

export default function Tour({ onClose, returnFocus }: { onClose: () => void; returnFocus: HTMLElement | null }) {
  const [step, setStep] = useState(0); // 0 = welcome, 1..N = coach marks
  const navigate = useNavigate();
  const root = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const bodyId = useId();
  const [mobile, setMobile] = useState(() => window.innerWidth < 768);
  const [target, setTarget] = useState<HTMLElement | null | undefined>(undefined); // undefined = still looking
  const [box, setBox] = useState<Box | null>(null);
  const [popH, setPopH] = useState(0);
  const [vp, setVp] = useState({ w: window.innerWidth, h: window.innerHeight });
  const cur = step > 0 ? TOUR_STEPS[step - 1] : null;

  const finish = useCallback(() => {
    markTourSeen();
    onClose();
    setTimeout(() => { if (returnFocus?.isConnected) returnFocus.focus(); }, 0);
  }, [onClose, returnFocus]);
  const next = () => (step >= N ? finish() : setStep(step + 1));
  const back = () => setStep(Math.max(0, step - 1));

  // Navigate to the step's page, then wait (up to 4s) for the target element to appear and be visible.
  useEffect(() => {
    if (!cur) { setTarget(undefined); setBox(null); return; }
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    setTarget(undefined);
    setBox(null);
    (async () => {
      let path = cur.to;
      if (path === "first-investigation") {
        try {
          const list = await api.investigations();
          path = list[0] ? `/investigations/${list[0].id}` : "/investigations";
        } catch { path = "/investigations"; }
      }
      if (cancelled) return;
      const here = window.location.hash.replace(/^#/, "").split("?")[0] || "/";
      if (here !== path) navigate(path);
      const t0 = Date.now();
      const look = () => {
        const el = document.querySelector<HTMLElement>(`[data-tour="${cur.key}"]`);
        if (el && isVisible(el)) { clearInterval(timer); if (!cancelled) setTarget(el); return; }
        if (Date.now() - t0 > 4000) { clearInterval(timer); if (!cancelled) setTarget(null); }
      };
      timer = setInterval(look, 120);
      look();
    })();
    return () => { cancelled = true; clearInterval(timer); };
    // navigate is stable enough; re-running on location change would restart the search needlessly
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  // Scroll the target into view once found.
  useEffect(() => {
    if (!target) return;
    const behavior: ScrollBehavior = reducedMotion() ? "auto" : "smooth";
    if (target.closest("header")) return; // sticky header: always in view
    const r = target.getBoundingClientRect();
    const tall = r.height > window.innerHeight * 0.55;
    if (mobile || tall) window.scrollTo({ top: window.scrollY + r.top - 96, behavior });
    else target.scrollIntoView({ block: "center", behavior });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  // Keep geometry fresh on resize and scroll (capture catches scrolling inside nested containers).
  useEffect(() => {
    let raf = 0;
    const measure = () => {
      raf = 0;
      setMobile(window.innerWidth < 768);
      setVp({ w: window.innerWidth, h: window.innerHeight });
      if (target?.isConnected) {
        const r = target.getBoundingClientRect();
        setBox({ top: r.top, left: r.left, width: r.width, height: r.height });
      }
    };
    const schedule = () => { if (!raf) raf = requestAnimationFrame(measure); };
    measure();
    window.addEventListener("resize", schedule);
    window.addEventListener("scroll", schedule, true);
    return () => { window.removeEventListener("resize", schedule); window.removeEventListener("scroll", schedule, true); cancelAnimationFrame(raf); };
  }, [target]);

  // Settle layout shifts after navigation or data loading (the target may move once content fills in).
  useEffect(() => {
    if (!target) return;
    const t = setInterval(() => { if (target.isConnected) { const r = target.getBoundingClientRect(); setBox((b) => (b && Math.abs(b.top - r.top) < 1 && Math.abs(b.left - r.left) < 1 && Math.abs(b.height - r.height) < 1 ? b : { top: r.top, left: r.left, width: r.width, height: r.height })); } }, 400);
    return () => clearInterval(t);
  }, [target]);

  // Measure popover height for placement.
  useLayoutEffect(() => {
    const h = root.current?.offsetHeight ?? 0;
    if (h && Math.abs(h - popH) > 1) setPopH(h);
  });

  // Move focus into the dialog on open and whenever the focused control disappears (e.g. welcome -> step 1).
  useEffect(() => {
    const r = root.current;
    if (r && !r.contains(document.activeElement)) r.focus();
  }, [step]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(); return; }
    const onControl = (e.target as HTMLElement).closest("button, a") !== null;
    if (e.key === "ArrowRight" || (e.key === "Enter" && !onControl)) { e.preventDefault(); next(); return; }
    if (e.key === "ArrowLeft") { e.preventDefault(); back(); return; }
    if (e.key === "Tab") {
      const f = root.current?.querySelectorAll<HTMLElement>("a[href], button:not([disabled])");
      if (!f?.length) return;
      const first = f[0], last = f[f.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || active === root.current)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
    }
  };

  const searching = !!cur && target === undefined;
  const spot = !!cur && !mobile && !!target && !!box;
  const sheet = !!cur && !searching && !spot;
  const welcome = step === 0;

  // Popover placement (desktop spotlight): below the target, else above, else clamped inside the viewport.
  let style: React.CSSProperties | undefined;
  if (spot && box) {
    const w = Math.min(352, vp.w - EDGE * 2);
    const h = popH || 200;
    let left = box.left + box.width / 2 - w / 2;
    left = Math.max(EDGE, Math.min(left, vp.w - w - EDGE));
    let top = box.top + box.height + PAD + GAP;
    if (top + h > vp.h - EDGE) top = box.top - PAD - GAP - h;
    if (top < EDGE) {
      // No room above or below (tall target): put the card at the viewport bottom edge, over the target.
      top = Math.max(EDGE, vp.h - h - EDGE);
    }
    style = { top, left, width: w };
  }

  const motion = reducedMotion() ? "" : "transition-[top,left] duration-200";
  const rootClass = welcome
    ? "fixed left-1/2 top-1/2 z-[61] max-h-[calc(100vh-2rem)] w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl"
    : sheet
      ? "fixed inset-x-0 bottom-0 z-[61] max-h-[70vh] overflow-y-auto rounded-t-2xl border border-slate-200 bg-white p-5 pb-6 shadow-2xl sm:inset-x-auto sm:left-1/2 sm:w-[min(32rem,calc(100vw-2rem))] sm:-translate-x-1/2 sm:rounded-2xl sm:bottom-4"
      : cx("fixed z-[61] rounded-xl border border-slate-200 bg-white p-4 shadow-2xl", motion, searching && "invisible");

  return (
    <>
      {/* Click shield: the page behind the tour is not interactive while it is open. */}
      <div className={cx("fixed inset-0 z-[60]", !spot && "bg-slate-900/50")} aria-hidden="true" />
      {spot && box && (
        <div aria-hidden="true"
          className={cx("pointer-events-none fixed z-[60] rounded-lg ring-2 ring-sky-400 shadow-[0_0_0_9999px_rgba(15,23,42,0.55)]", motion)}
          style={{ top: box.top - PAD, left: box.left - PAD, width: box.width + PAD * 2, height: box.height + PAD * 2 }} />
      )}
      <div ref={root} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={bodyId}
        tabIndex={-1} onKeyDown={onKey} style={{ outline: "none", ...(spot ? style : undefined) }} className={cx(rootClass, "focus:outline-none")}>
        <div className="sr-only" role="status" aria-live="polite">
          {welcome ? "Welcome to QCOGate" : `Step ${step} of ${N}: ${cur?.title}`}
        </div>
        {welcome ? (
          <>
            <h2 id={titleId} className="text-xl font-semibold text-slate-900">Welcome to QCOGate</h2>
            <p id={bodyId} className="mt-2 text-sm leading-6 text-slate-600">
              QCOGate is an unattended agent for Indian importers. When a supplier emails shipment documents, it checks whether the goods need a BIS licence under a Quality Control Order, and whether the supplier&apos;s licence really covers this product at this factory.
              It prepares evidence for a person to decide. It never approves or releases a shipment.
            </p>
            <div className="mt-5 flex flex-wrap items-center gap-2">
              <button type="button" onClick={next} className={btnPrimary}>Take the 1-minute tour</button>
              <button type="button" onClick={finish} className={btnSecondary}>Skip</button>
              <Link to="/how-it-works" onClick={finish}
                className="rounded-lg px-2 py-2 text-sm font-medium text-sky-700 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
                How it works
              </Link>
            </div>
          </>
        ) : (
          <>
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{step} of {N}</span>
              <button type="button" onClick={finish} className={cx(btnQuiet, "-mr-2 py-1 text-xs")}>Skip</button>
            </div>
            <h2 id={titleId} className="mt-1 text-base font-semibold text-slate-900">{cur?.title}</h2>
            <p id={bodyId} className="mt-1 text-sm leading-6 text-slate-600">{cur?.body}</p>
            <div className="mt-4 flex items-center justify-end gap-2">
              <button type="button" onClick={back} className={btnSecondary}>Back</button>
              <button type="button" onClick={next} className={btnPrimary}>{step === N ? "Done" : "Next"}</button>
            </div>
          </>
        )}
      </div>
    </>
  );
}
