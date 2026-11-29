import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { humanize } from "../lib/labels";
import type { ActionStatus, CheckStatus, LineStatus, Outcome, RunState, Severity, ShipmentStatus } from "../api";

const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

export function Badge({ tone = "slate", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title}
      className={cx("inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap", TONES[tone])}>
      {children}
    </span>
  );
}

type Tone = "slate" | "red" | "amber" | "sky" | "emerald" | "violet" | "zinc";
const TONES: Record<Tone, string> = {
  slate: "bg-slate-50 text-slate-700 ring-slate-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  sky: "bg-sky-50 text-sky-800 ring-sky-200",
  emerald: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  violet: "bg-violet-50 text-violet-800 ring-violet-200",
  zinc: "bg-zinc-100 text-zinc-600 ring-zinc-200",
};

// UI rule from the spec: never show a green "success" for anything unverified, and the agent's COMPLIANT
// assessment is not a release. COMPLIANT is therefore sky (pending sign-off), not green.
export function OutcomeBadge({ outcome }: { outcome: Outcome | null }) {
  if (!outcome) return <Badge tone="zinc">No assessment</Badge>;
  const map: Record<Outcome, [Tone, string]> = {
    NON_COMPLIANT: ["red", "Non-compliant"],
    NEEDS_REVIEW: ["amber", "Needs review"],
    COMPLIANT: ["sky", "Compliant (pending sign-off)"],
  };
  const [tone, label] = map[outcome];
  return <Badge tone={tone}>{label}</Badge>;
}

export function StateBadge({ state }: { state: RunState }) {
  if (state === "WAITING_FOR_LLM") return <Badge tone="amber">Waiting for LLM</Badge>;
  const tone: Tone = state === "COMPLETED" ? "slate" : state === "CANCELLED" ? "violet" : state === "FAILED" ? "red" : "sky";
  return <Badge tone={tone}>{humanize(state)}</Badge>;
}

/** Re-renders every second. Shared by every countdown so they tick together. */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

/** Live "m:ss" countdown to an ISO time; shows "retrying…" once it reaches zero. */
export function Countdown({ until, doneLabel = "retrying…", className }: { until: string | null | undefined; doneLabel?: string; className?: string }) {
  const now = useNow();
  const t = until ? new Date(until).getTime() : NaN;
  if (Number.isNaN(t)) return <span className={className}>-</span>;
  const s = Math.max(0, Math.ceil((t - now) / 1000));
  if (s === 0) return <span className={className}>{doneLabel}</span>;
  return <span className={cx("tabular-nums", className)}>{Math.floor(s / 60)}:{String(s % 60).padStart(2, "0")}</span>;
}

/** "retry in m:ss (attempt n/max)" shown next to the Waiting for LLM badge. */
export function RetryInfo({ at, attempt, max }: { at: string | null | undefined; attempt?: number | null; max?: number | null }) {
  return (
    <span className="text-xs text-amber-800">
      Retry in <Countdown until={at} />{attempt != null && max ? ` (attempt ${attempt} of ${max})` : ""}
    </span>
  );
}

/** Spinner that stops spinning for people who prefer reduced motion. */
export function Spinner({ className }: { className?: string }) {
  return (
    <span aria-hidden="true"
      className={cx("inline-block h-3 w-3 shrink-0 rounded-full border-2 border-current border-t-transparent motion-safe:animate-spin", className)} />
  );
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  const tone: Record<Severity, Tone> = { INFO: "zinc", LOW: "slate", MEDIUM: "amber", HIGH: "red", CRITICAL: "red" };
  return <Badge tone={tone[severity]}>{humanize(severity)}</Badge>;
}

export function CheckBadge({ status }: { status: CheckStatus }) {
  const tone: Record<CheckStatus, Tone> = { PASS: "emerald", FAIL: "red", UNVERIFIED: "amber" };
  return <Badge tone={tone[status]}>{status === "PASS" ? "Verified" : status === "FAIL" ? "Failed" : "Unverified"}</Badge>;
}

export function ActionStatusBadge({ status }: { status: ActionStatus }) {
  const tone: Record<ActionStatus, Tone> = { PENDING: "sky", COMPLETED: "slate", FAILED: "red", BLOCKED: "violet",
                                             CANCELLED: "zinc", OUTCOME_UNKNOWN: "amber" };
  return <Badge tone={tone[status]}>{humanize(status)}</Badge>;
}

export function ShipmentStatusBadge({ status }: { status: ShipmentStatus }) {
  const tone: Record<ShipmentStatus, Tone> = { OPEN: "slate", ON_HOLD: "red", READY_FOR_SIGNOFF: "sky", RELEASED: "zinc" };
  return <Badge tone={tone[status]}>{humanize(status)}</Badge>;
}

export function LineStatusBadge({ status }: { status: LineStatus }) {
  const tone: Record<LineStatus, Tone> = { NOT_IN_SCOPE: "amber", NOT_YET_MANDATORY: "sky", EXEMPT: "sky",
                                           CERTIFIED: "emerald", NON_COMPLIANT: "red", NEEDS_REVIEW: "amber" };
  return <Badge tone={tone[status]}>{humanize(status)}</Badge>;
}

export function Card({ title, actions, children, className, tour }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; tour?: string }) {
  return (
    <section data-tour={tour} className={cx("min-w-0 rounded-xl border border-slate-200 bg-white shadow-sm", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-slate-100 px-4 py-3">
          <h2 className="min-w-0 break-words text-sm font-semibold text-slate-800">{title}</h2>
          {actions}
        </header>
      )}
      <div className="min-w-0 p-4">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone = "slate" }: { label: string; value: ReactNode; hint?: string; tone?: Tone }) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className={cx("mt-1 text-2xl font-semibold", tone === "red" ? "text-red-700" : tone === "amber" ? "text-amber-700" : "text-slate-900")}>
        {value}
      </div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="break-words text-xl font-semibold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

export function Table({ head, children }: { head: ReactNode[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs uppercase tracking-wide text-slate-500">
            {head.map((h, i) => <th key={i} scope="col" className="whitespace-nowrap px-3 py-2 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export const Td = ({ children, className }: { children: ReactNode; className?: string }) => (
  <td className={cx("px-3 py-2 align-top", className)}>{children}</td>
);

export const tabId = (id: string) => `tab-${id}`;
export const panelId = (id: string) => `tabpanel-${id}`;

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: ReactNode }[]; value: T; onChange: (t: T) => void }) {
  const onKey = (e: React.KeyboardEvent, i: number) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = tabs[(i + d + tabs.length) % tabs.length];
    onChange(next.id);
    document.getElementById(tabId(next.id))?.focus();
  };
  return (
    <div role="tablist" className="mb-4 flex gap-1 no-scrollbar overflow-x-auto border-b border-slate-200">
      {tabs.map((t, i) => (
        <button key={t.id} type="button" role="tab" id={tabId(t.id)} aria-selected={value === t.id}
          aria-controls={panelId(t.id)} tabIndex={value === t.id ? 0 : -1}
          onKeyDown={(e) => onKey(e, i)} onClick={() => onChange(t.id)}
          className={cx("-mb-px shrink-0 whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium",
            value === t.id ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Mono({ children, title }: { children: ReactNode; title?: string }) {
  return <code title={title} className="break-all rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-700">{children}</code>;
}

/** Untrusted document text. React renders it as a text node, never as HTML. */
export function DocText({ text, className }: { text: string | null | undefined; className?: string }) {
  return <div className={cx("doc-text rounded-md bg-slate-50 p-3 text-xs text-slate-800 ring-1 ring-slate-200", className)}>{text ?? ""}</div>;
}

export function Loading() {
  return <div role="status" className="py-10 text-center text-sm text-slate-500">Loading…</div>;
}

export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
      <span className="break-words">{error}</span> {onRetry && <button className="ml-2 font-medium underline" onClick={onRetry}>Retry</button>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">{children}</div>;
}

export { cx };
