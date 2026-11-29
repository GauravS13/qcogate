import { useEffect, useId, useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import type { Health } from "../api";
import { mockResetKill } from "../api/mock";
import { useAsync } from "../lib/hooks";
import { plural } from "../lib/labels";
import { llmChipStatus } from "../lib/llm";
import { hasSeenTour, tourSuppressed } from "../lib/tour";
import Tour from "./Tour";
import { Badge, Countdown, cx } from "./ui";

const NAV = [
  { to: "/", label: "Overview", end: true },
  { to: "/monitor", label: "Live monitor" },
  { to: "/investigations", label: "Investigations" },
  { to: "/shipments", label: "Shipments" },
  { to: "/tasks", label: "Broker tasks" },
  { to: "/regulations", label: "Regulations" },
  { to: "/audit", label: "Audit trail" },
  { to: "/how-it-works", label: "How it works" },
  { to: "/trap-pack", label: "Trap Pack" },
];

/** STOP is always visible. It stops every run immediately; only a human with the admin token can reset it. */
function KillSwitch() {
  const health = useAsync(() => api.health(), [], 3000);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const engaged = health.data?.kill_switch_engaged;
  const stop = async () => {
    setBusy(true);
    setFailed(null);
    try {
      await api.kill("STOP pressed in UI");
    } catch (e) {
      // Never fail silently: the operator must know the stop did not land, and try again or stop the process.
      setFailed(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      health.reload();
    }
  };
  if (failed) {
    return (
      <div className="flex min-w-0 flex-wrap items-center gap-2" role="alert" aria-live="assertive">
        <Badge tone="red"><span className="whitespace-normal break-words">Stop failed: {failed}</span></Badge>
        <button onClick={stop} className="rounded-lg bg-red-600 px-3 py-1.5 text-sm font-bold text-white hover:bg-red-700">Retry STOP ALL</button>
      </div>
    );
  }
  if (engaged) {
    return (
      <div className="flex min-w-0 flex-wrap items-center gap-2" role="alert" aria-live="assertive">
        <Badge tone="red"><span className="whitespace-normal">Kill switch engaged: all runs and actions stopped</span></Badge>
        {api.kind === "mock" && (
          <button className="text-xs text-slate-600 underline" onClick={() => { mockResetKill(); health.reload(); }}>
            Reset (mock only; live needs the admin token)
          </button>
        )}
      </div>
    );
  }
  return (
    <button onClick={stop} disabled={busy} aria-label="Stop all agent runs (kill switch)"
      className="shrink-0 whitespace-nowrap rounded-lg bg-red-600 px-3 py-2 text-sm font-bold tracking-wide text-white shadow hover:bg-red-700 focus:outline-none focus-visible:ring-4 focus-visible:ring-red-300 disabled:opacity-60 sm:px-4">
      ■ STOP ALL
    </button>
  );
}

/** LLM status chip: polls health every 10 s. Click or focus opens the per-model popover; Escape closes it. */
const CHIP_TONE = {
  slate: "border-slate-200 bg-slate-50 text-slate-700",
  amber: "border-amber-300 bg-amber-50 text-amber-900",
  red: "border-red-300 bg-red-50 text-red-800",
} as const;
const MODEL_STATE_LABEL = { ok: "ok", cooling_down: "cooling down", unknown: "not tried yet" } as const;

function LlmChip() {
  const health = useAsync(() => api.health(), [], 10000);
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const focusOpened = useRef(false);
  const popId = useId();
  const llm = health.data?.llm;
  const status = llmChipStatus(llm);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  if (!health.data) return null;
  return (
    <div ref={wrap} data-tour="llm" className="relative"
      onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
      onBlur={(e) => { if (!wrap.current?.contains(e.relatedTarget as Node)) setOpen(false); }}>
      <button type="button" aria-expanded={open} aria-controls={popId} aria-haspopup="true"
        onFocus={() => { if (!open) { focusOpened.current = true; setOpen(true); } }}
        onClick={() => { if (focusOpened.current) { focusOpened.current = false; return; } setOpen((v) => !v); }}
        className={cx("max-w-[calc(100vw-2rem)] truncate rounded-lg border px-3 py-1.5 text-xs font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 sm:max-w-[18rem]", CHIP_TONE[status.tone])}>
        <span aria-live="polite" role="status">{status.label}</span>
      </button>
      {open && (
        <div id={popId} role="group" aria-label="Language model chain"
          className="absolute left-0 top-full z-20 mt-2 w-[calc(100vw-2rem)] max-w-80 rounded-xl sm:left-auto sm:right-0 sm:w-80 border border-slate-200 bg-white p-3 text-xs shadow-lg">
          {llm ? (
            <>
              <div className="mb-2 font-semibold text-slate-800">Language model chain ({llm.backend})</div>
              <ul className="space-y-2">
                {llm.chain.map((name, i) => {
                  const m = llm.models.find((x) => x.name === name);
                  return (
                    <li key={name} className="rounded-lg border border-slate-100 p-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="min-w-0 break-all font-mono text-slate-800">{name}{i === 0 ? " (primary)" : ""}{llm.active_model === name ? " · active" : ""}</span>
                        <Badge tone={m?.state === "cooling_down" ? "amber" : "slate"}>{MODEL_STATE_LABEL[m?.state ?? "unknown"]}</Badge>
                      </div>
                      {m && m.failures > 0 && <div className="mt-1 text-slate-500">{plural(m.failures, "recent failure")}</div>}
                      {m?.state === "cooling_down" && m.cooldown_until && (
                        <div className="mt-1 text-amber-800">back in <Countdown until={m.cooldown_until} /></div>
                      )}
                      {m?.last_error && <div className="mt-1 break-words text-slate-600">Last error: {m.last_error}</div>}
                    </li>
                  );
                })}
              </ul>
              {llm.waiting_investigations > 0 && (
                <div className="mt-2 text-amber-800">{plural(llm.waiting_investigations, "investigation")} waiting for the LLM</div>
              )}
            </>
          ) : <div className="text-slate-600">This backend does not report language model status.</div>}
        </div>
      )}
    </div>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Primary" className="space-y-0.5 px-3">
      {NAV.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.end} onClick={onNavigate}
          className={({ isActive }) => cx("block rounded-md px-3 py-2 text-sm",
            isActive ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100")}>
          {n.label}
        </NavLink>
      ))}
    </nav>
  );
}

function Brand() {
  return (
    <div>
      <div className="text-lg font-bold tracking-tight">QCOGate</div>
      <div className="text-xs text-slate-500">BIS / QCO import-compliance agent</div>
    </div>
  );
}

function SideInfo({ health, onTour }: { health: Health | null; onTour: (el: HTMLElement) => void }) {
  return (
    <div className="mt-8 space-y-1 px-5 pb-6 text-xs text-slate-500">
      <button type="button" onClick={(e) => onTour(e.currentTarget)}
        className="mb-3 block w-full rounded-md border border-slate-300 px-3 py-2 text-left text-sm font-medium text-slate-700 hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
        Take the tour
      </button>
      <div>Data: <Badge tone={api.kind === "mock" ? "violet" : "emerald"}>{api.kind === "mock" ? "Mock data" : "Live API"}</Badge></div>
      {health && <>
        <div>Inbox: {health.inbox_mode}, polled every {health.poll_interval_s}s</div>
        <div className="break-words">LLM: {health.llm_model ?? "not configured"}</div>
      </>}
    </div>
  );
}

/** Mobile navigation sheet: a modal dialog. Escape closes it, focus moves in on open and returns to the menu button on close. */
function MobileNav({ id, open, onClose, health, onTour }: { id: string; open: boolean; onClose: () => void; health: Health | null; onTour: (el: HTMLElement) => void }) {
  const panel = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    closeBtn.current?.focus();
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = prev; };
  }, [open]);
  if (!open) return null;
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); onClose(); return; }
    if (e.key !== "Tab") return;
    const f = panel.current?.querySelectorAll<HTMLElement>("a[href], button:not([disabled])");
    if (!f?.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  return (
    <div className="fixed inset-0 z-40 md:hidden" onKeyDown={onKey}>
      <div className="absolute inset-0 bg-slate-900/50" onClick={onClose} aria-hidden="true" />
      <div ref={panel} id={id} role="dialog" aria-modal="true" aria-label="Main menu"
        className="absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col overflow-y-auto bg-white shadow-xl">
        <div className="flex items-start justify-between gap-2 px-5 py-4">
          <Brand />
          <button ref={closeBtn} type="button" onClick={onClose} aria-label="Close menu"
            className="-mr-2 rounded-md p-2 text-slate-600 hover:bg-slate-100">
            <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M5 5l10 10M15 5L5 15" /></svg>
          </button>
        </div>
        <NavList onNavigate={onClose} />
        <SideInfo health={health} onTour={onTour} />
      </div>
    </div>
  );
}

export default function Layout() {
  const health = useAsync(() => api.health(), [], 5000);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuBtn = useRef<HTMLButtonElement>(null);
  const navId = useId();
  const closeMenu = () => { setMenuOpen(false); setTimeout(() => menuBtn.current?.focus(), 0); };
  const [tourOpen, setTourOpen] = useState(false);
  const tourTrigger = useRef<HTMLElement | null>(null);
  const startTour = (trigger: HTMLElement | null) => { tourTrigger.current = trigger; setTourOpen(true); };
  // Auto-open once on the first visit, unless the URL has tour=off (see lib/tour.ts).
  useEffect(() => {
    if (!hasSeenTour() && !tourSuppressed()) startTour(null);
  }, []);
  const runs = health.data ? plural(health.data.active_runs.length, "active run") : "Connecting…";
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-56 shrink-0 border-r border-slate-200 bg-white md:block">
        <div className="px-5 py-5"><Brand /></div>
        <NavList />
        <SideInfo health={health.data} onTour={startTour} />
      </aside>
      <MobileNav id={navId} open={menuOpen} onClose={closeMenu} health={health.data}
        onTour={() => { setMenuOpen(false); startTour(menuBtn.current); }} />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-slate-200 bg-white/95 px-4 py-2 backdrop-blur sm:px-6 sm:py-3">
          <div className="order-1 flex min-w-0 flex-1 items-center gap-2">
            <button ref={menuBtn} type="button" aria-expanded={menuOpen} aria-controls={navId} aria-label="Open menu"
              onClick={() => setMenuOpen(true)}
              className="-ml-2 rounded-md p-2 text-slate-700 hover:bg-slate-100 md:hidden">
              <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M3 5h14M3 10h14M3 15h14" /></svg>
            </button>
            <span className="text-base font-bold tracking-tight md:hidden">QCOGate</span>
            <span className="hidden text-sm text-slate-600 md:inline" role="status">{runs}</span>
          </div>
          <div data-tour="stop" className="order-2 flex min-w-0 items-center md:order-3"><KillSwitch /></div>
          <div className="order-3 flex w-full min-w-0 items-center justify-between gap-2 md:order-2 md:w-auto">
            <span className="text-xs text-slate-600 md:hidden" role="status">{runs}</span>
            <LlmChip />
          </div>
        </header>
        <main className="mx-auto w-full min-w-0 max-w-7xl flex-1 p-4 sm:p-6"><Outlet /></main>
        <footer className="border-t border-slate-200 px-4 py-3 text-xs text-slate-600 sm:px-6">
          QCOGate is an investigation aid, not legal advice or customs clearance. It cannot approve or release a shipment.
        </footer>
      </div>
      {tourOpen && <Tour returnFocus={tourTrigger.current} onClose={() => setTourOpen(false)} />}
    </div>
  );
}
