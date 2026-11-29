import { useEffect, useId, useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import { mockResetKill } from "../api/mock";
import { useAsync } from "../lib/hooks";
import { llmChipStatus } from "../lib/llm";
import { Badge, Countdown, cx } from "./ui";

const NAV = [
  { to: "/", label: "Overview", end: true },
  { to: "/monitor", label: "Live monitor" },
  { to: "/investigations", label: "Investigations" },
  { to: "/shipments", label: "Shipments" },
  { to: "/tasks", label: "Broker tasks" },
  { to: "/regulations", label: "Regulations" },
  { to: "/audit", label: "Audit trail" },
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
      <div className="flex items-center gap-2" role="alert" aria-live="assertive">
        <Badge tone="red">STOP FAILED: {failed}</Badge>
        <button onClick={stop} className="rounded-lg bg-red-600 px-3 py-1.5 text-sm font-bold text-white">Retry STOP</button>
      </div>
    );
  }
  if (engaged) {
    return (
      <div className="flex items-center gap-2" role="alert" aria-live="assertive">
        <Badge tone="red">KILL SWITCH ENGAGED: all runs and actions stopped</Badge>
        {api.kind === "mock" && (
          <button className="text-xs text-slate-500 underline" onClick={() => { mockResetKill(); health.reload(); }}>
            reset (mock only; live needs the admin token)
          </button>
        )}
      </div>
    );
  }
  return (
    <button onClick={stop} disabled={busy} aria-label="Stop all agent runs (kill switch)"
      className="rounded-lg bg-red-600 px-4 py-2 text-sm font-bold tracking-wide text-white shadow hover:bg-red-700 focus:outline-none focus:ring-4 focus:ring-red-300 disabled:opacity-60">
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
    <div ref={wrap} className="relative"
      onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
      onBlur={(e) => { if (!wrap.current?.contains(e.relatedTarget as Node)) setOpen(false); }}>
      <button type="button" aria-expanded={open} aria-controls={popId} aria-haspopup="true"
        onFocus={() => { if (!open) { focusOpened.current = true; setOpen(true); } }}
        onClick={() => { if (focusOpened.current) { focusOpened.current = false; return; } setOpen((v) => !v); }}
        className={cx("max-w-[18rem] truncate rounded-lg border px-3 py-1.5 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-sky-400", CHIP_TONE[status.tone])}>
        <span aria-live="polite" role="status">{status.label}</span>
      </button>
      {open && (
        <div id={popId} role="group" aria-label="Language model chain"
          className="absolute right-0 top-full z-20 mt-2 w-80 rounded-xl border border-slate-200 bg-white p-3 text-xs shadow-lg">
          {llm ? (
            <>
              <div className="mb-2 font-semibold text-slate-800">Language model chain ({llm.backend})</div>
              <ul className="space-y-2">
                {llm.chain.map((name, i) => {
                  const m = llm.models.find((x) => x.name === name);
                  return (
                    <li key={name} className="rounded-lg border border-slate-100 p-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-slate-800">{name}{i === 0 ? " (primary)" : ""}{llm.active_model === name ? " · active" : ""}</span>
                        <Badge tone={m?.state === "cooling_down" ? "amber" : "slate"}>{MODEL_STATE_LABEL[m?.state ?? "unknown"]}</Badge>
                      </div>
                      {m && m.failures > 0 && <div className="mt-1 text-slate-500">{m.failures} recent failure(s)</div>}
                      {m?.state === "cooling_down" && m.cooldown_until && (
                        <div className="mt-1 text-amber-800">back in <Countdown until={m.cooldown_until} /></div>
                      )}
                      {m?.last_error && <div className="mt-1 break-words text-slate-600">last error: {m.last_error}</div>}
                    </li>
                  );
                })}
              </ul>
              {llm.waiting_investigations > 0 && (
                <div className="mt-2 text-amber-800">{llm.waiting_investigations} investigation(s) waiting for the LLM</div>
              )}
            </>
          ) : <div className="text-slate-600">This backend does not report language model status.</div>}
        </div>
      )}
    </div>
  );
}

export default function Layout() {
  const health = useAsync(() => api.health(), [], 5000);
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-56 shrink-0 border-r border-slate-200 bg-white md:block">
        <div className="px-5 py-5">
          <div className="text-lg font-bold tracking-tight">QCOGate</div>
          <div className="text-xs text-slate-500">BIS / QCO import-compliance agent</div>
        </div>
        <nav aria-label="Primary" className="space-y-0.5 px-3">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}
              className={({ isActive }) => cx("block rounded-md px-3 py-2 text-sm",
                isActive ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100")}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-8 space-y-1 px-5 text-xs text-slate-500">
          <div>Data: <Badge tone={api.kind === "mock" ? "violet" : "emerald"}>{api.kind === "mock" ? "MOCK DATA" : "LIVE API"}</Badge></div>
          {health.data && <>
            <div>Inbox: {health.data.inbox_mode}, polled every {health.data.poll_interval_s}s</div>
            <div>LLM: {health.data.llm_model ?? "not configured"}</div>
          </>}
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-200 bg-white/90 px-6 py-3 backdrop-blur">
          <div className="text-sm text-slate-600">
            {health.data ? `${health.data.active_runs.length} active run(s)` : "connecting..."}
          </div>
          <div className="flex items-center gap-3">
            <LlmChip />
            <KillSwitch />
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 p-6"><Outlet /></main>
        <footer className="border-t border-slate-200 px-6 py-3 text-xs text-slate-500">
          QCOGate is an investigation aid, not legal advice or customs clearance. It cannot approve or release a shipment.
        </footer>
      </div>
    </div>
  );
}
