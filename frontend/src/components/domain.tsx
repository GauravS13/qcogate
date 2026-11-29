import { useState } from "react";
import type { ReactNode } from "react";
import { api, PIPELINE } from "../api";
import type { ActionRow, AuditEvent, CheckResult, DocumentRow, Evidence, Finding, RunState } from "../api";
import { useAsync, shortHash } from "../lib/hooks";
import { humanize } from "../lib/labels";
import { llmEventLabel } from "../lib/llm";
import { ActionStatusBadge, Badge, CheckBadge, DocText, Empty, Mono, SeverityBadge, Spinner, cx } from "./ui";

/* ---- state machine progress --------------------------------------------------------------------------- */
export function StageTimeline({ state, events }: { state: RunState; events?: AuditEvent[] }) {
  const reached = new Set((events ?? []).filter((e) => e.event_type === "STAGE").map((e) => String(e.data.state)));
  const waiting = state === "WAITING_FOR_LLM";
  const terminalBad = state === "CANCELLED" || state === "FAILED";
  const paused = waiting || terminalBad;
  const idx = PIPELINE.indexOf(state);
  const running = idx >= 0 && state !== "COMPLETED";
  // For a paused, failed or cancelled run, the last stage reached marks where the run stopped. The status marker goes right after it.
  const lastReached = paused ? Math.max(-1, ...PIPELINE.map((s, i) => (reached.has(s) ? i : -1))) : -1;
  const marker = waiting ? <Badge tone="amber">Waiting for LLM</Badge>
    : terminalBad ? <Badge tone={state === "FAILED" ? "red" : "violet"}>{humanize(state)}</Badge> : null;
  const markerAt = paused ? (lastReached >= 0 ? lastReached : -1) : -2;
  const markerLi = <li key="marker" className="flex items-center gap-1.5">{marker}</li>;
  const items: ReactNode[] = [];
  if (markerAt === -1) items.push(markerLi);
  PIPELINE.forEach((s, i) => {
    const done = state === "COMPLETED" || i < idx || (paused && reached.has(s) && i < lastReached);
    const current = s === state || (paused && i === lastReached);
    items.push(
      <li key={s} className="flex items-center gap-1.5">
        <span aria-current={current && running ? "step" : undefined} className={cx("inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium ring-1 ring-inset",
          done ? "bg-slate-800 text-white ring-slate-800" : current && !paused ? "bg-sky-100 text-sky-800 ring-sky-300 motion-safe:animate-pulse" : current ? "bg-white text-slate-700 ring-slate-400" : "bg-white text-slate-500 ring-slate-200")}>
          {current && running && <Spinner />}
          {humanize(s)}
        </span>
        {i < PIPELINE.length - 1 && <span aria-hidden="true" className="text-slate-400">›</span>}
      </li>,
    );
    if (i === markerAt) items.push(markerLi);
  });
  return <ol className="flex flex-wrap items-center gap-1.5">{items}</ol>;
}

/* ---- evidence view: finding <-> source excerpt ------------------------------------------------------------ */
function EvidenceItem({ ev, documents }: { ev: Evidence; documents: DocumentRow[] }) {
  const doc = documents.find((d) => d.filename === ev.source_ref);
  const [showPage, setShowPage] = useState(false);
  return (
    <div className="space-y-2 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
        <Badge tone={ev.source_type === "SYNTHETIC_DEMO" ? "violet" : ev.source_type === "SHIPMENT_DOCUMENT" ? "slate" : "sky"}>
          {ev.source_type === "SYNTHETIC_DEMO" ? "Demo registry (synthetic)" : humanize(ev.source_type)}
        </Badge>
        {ev.source_ref && <Mono>{ev.source_ref}</Mono>}
        {ev.page_no && <span>Page {ev.page_no}</span>}
        {doc && <span title={doc.sha256}>sha256 <Mono>{shortHash(doc.sha256, 12)}</Mono></span>}
        {ev.retrieved_at && <span>Retrieved {ev.retrieved_at}</span>}
      </div>
      {ev.excerpt && <DocText text={ev.excerpt} />}
      {doc && ev.page_no && (
        <button className="py-1 text-xs text-sky-700 underline" onClick={() => setShowPage((v) => !v)}>
          {showPage ? "Hide page text" : "Show full page text"}
        </button>
      )}
      {showPage && doc && ev.page_no && <PageText documentId={doc.id} pageNo={ev.page_no} />}
    </div>
  );
}

function PageText({ documentId, pageNo }: { documentId: string; pageNo: number }) {
  const { data, error, loading } = useAsync(() => api.pageText(documentId, pageNo), [documentId, pageNo]);
  if (loading) return <div className="text-xs text-slate-500">Loading page…</div>;
  if (error) return <div role="alert" className="break-words text-xs text-red-700">{error}</div>;
  return <DocText text={data} className="max-h-72 overflow-auto" />;
}

export function EvidenceView({ findings, documents }: { findings: Finding[]; documents: DocumentRow[] }) {
  const order = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3, INFO: 4 } as const;
  const sorted = [...findings].sort((a, b) => order[a.severity] - order[b.severity]);
  const [sel, setSel] = useState(0);
  if (!sorted.length) return <Empty>No findings.</Empty>;
  const f = sorted[Math.min(sel, sorted.length - 1)];
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <ul className="space-y-1.5">
        {sorted.map((x, i) => (
          <li key={x.code + i}>
            <button aria-pressed={sel === i} onClick={() => setSel(i)}
              className={cx("w-full rounded-lg border p-3 text-left", i === sel ? "border-slate-900 bg-slate-50" : "border-slate-200 hover:border-slate-400")}>
              <div className="flex flex-wrap items-center gap-2">
                <SeverityBadge severity={x.severity} />
                <span className="break-all font-mono text-xs text-slate-700">{x.code}</span>
                {x.requires_review && <Badge tone="amber">Needs review</Badge>}
              </div>
              <p className="mt-1.5 line-clamp-2 text-xs text-slate-600">{x.description}</p>
            </button>
          </li>
        ))}
      </ul>
      <div className="space-y-3">
        <div>
          <div className="flex items-center gap-2"><SeverityBadge severity={f.severity} /><Badge>{humanize(f.category)}</Badge></div>
          <h3 className="mt-2 break-all font-mono text-sm font-semibold">{f.code}</h3>
          <p className="mt-1 text-sm text-slate-700">{f.description}</p>
        </div>
        <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Evidence ({f.evidence.length})</h4>
        {f.evidence.length ? f.evidence.map((e, i) => <EvidenceItem key={i} ev={e} documents={documents} />)
          : <Empty>This finding has no document excerpt (derived from checks or rules).</Empty>}
      </div>
    </div>
  );
}

/* ---- certificate checks ------------------------------------------------------------------------------- */
export function ChecksList({ checks }: { checks: CheckResult[] }) {
  if (!checks.length) return <p className="text-xs text-slate-500">No certificate checks were needed for this line.</p>;
  return (
    <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
      {checks.map((c) => (
        <li key={c.check} className="flex flex-col gap-2 p-3 sm:flex-row sm:gap-3">
          <div className="shrink-0 sm:w-40">
            <div className="break-words font-mono text-xs text-slate-700">{c.check}</div>
            <div className="mt-1"><CheckBadge status={c.status} /></div>
          </div>
          <p className="min-w-0 break-words text-xs text-slate-600">{c.detail}</p>
        </li>
      ))}
    </ul>
  );
}

/* ---- actions --------------------------------------------------------------------------------------------- */
const ACTION_LABEL: Record<string, string> = {
  set_shipment_hold: "Hold shipment",
  create_broker_task: "Create broker task",
  request_supplier_documents: "Request documents from supplier (sandbox)",
};

export function ActionsList({ actions }: { actions: ActionRow[] }) {
  if (!actions.length) return <Empty>No actions. The agent never releases or approves a shipment. A compliant assessment awaits human sign-off.</Empty>;
  return (
    <ul className="space-y-2">
      {actions.map((a) => (
        <li key={a.id} className="rounded-lg border border-slate-200 p-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium">{ACTION_LABEL[a.kind] ?? a.kind}</span>
            <ActionStatusBadge status={a.status} />
            {a.policy_rule && <Badge tone={a.status === "BLOCKED" ? "violet" : "slate"}>Policy {a.policy_rule}</Badge>}
            {a.result && (a.result as { duplicate?: boolean }).duplicate && <Badge tone="zinc">Duplicate skipped</Badge>}
          </div>
          {a.policy_reason && <p className="mt-1 text-xs text-slate-600">{a.policy_reason}</p>}
          {Array.isArray(a.payload.missing_items) && (
            <ul className="mt-2 list-disc pl-5 text-xs text-slate-700">
              {(a.payload.missing_items as string[]).map((m) => <li key={m}>{m}</li>)}
            </ul>
          )}
          {a.result && typeof (a.result as { to?: string }).to === "string" && (
            <p className="mt-1 break-all text-xs text-slate-500">Sent to master-data contact <Mono>{(a.result as { to: string }).to}</Mono></p>
          )}
        </li>
      ))}
    </ul>
  );
}

/* ---- event feed ------------------------------------------------------------------------------------------ */
const EVENT_TONE = (t: string) =>
  t === "LLM_GAVE_UP" || t === "LLM_UNAVAILABLE" ? "red"
    : t === "LLM_FALLBACK" || t === "LLM_MODEL_COOLDOWN" || t === "WAITING_FOR_LLM" ? "amber"
    : t === "LLM_RETRY" || t === "LLM_RETRY_RESUMED" ? "sky"
    : t === "SECURITY_EVENT" || t.startsWith("KILL") || t === "RUN_FAILED" ? "red"
    : t === "POLICY_DECISION" ? "violet" : t.startsWith("ACTION_") ? "sky" : t === "DECISION" ? "amber" : "slate";

function summarise(e: AuditEvent): string {
  const d = e.data as Record<string, unknown>;
  const llm = llmEventLabel(e);
  if (llm) return llm.text;
  switch (e.event_type) {
    case "STAGE": return `Stage: ${humanize(String(d.state))}`;
    case "SECURITY_EVENT": return `${d.type} in ${d.file ?? "input"}${d.page ? ` p.${d.page}` : ""}: ${d.handling ?? d.reason ?? "blocked"}`;
    case "POLICY_DECISION": return `${d.kind}: ${d.allowed ? "allowed" : "blocked"} (${d.rule_id}) ${d.reason ?? ""}`;
    case "LLM_EXTRACTION": return `extracted ${d.file} as ${d.doc_type}${d.model ? ` with ${d.model}` : ""}${d.replayed ? " (replayed)" : ""}`;
    case "DECISION": return `Decision: ${humanize(String(d.outcome))}`;
    case "KILL_SWITCH_ENGAGED": return `Kill switch engaged: ${d.reason}`;
    case "RUN_CANCELLED": return `Run cancelled: ${d.note ?? d.reason}`;
    default: return Object.entries(d).slice(0, 3).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join("  ");
  }
}

export function EventFeed({ events, compact, live }: { events: AuditEvent[]; compact?: boolean; live?: boolean }) {
  if (!events.length) return <Empty>Waiting for events…</Empty>;
  return (
    <ol aria-live={live ? "polite" : undefined} className={cx("space-y-1 overflow-auto font-mono text-xs", compact ? "max-h-80" : "max-h-[32rem]")}>
      {events.map((e) => (
        <li key={`${e.seq}-${e.hash}`} className="flex gap-2 rounded px-2 py-1 hover:bg-slate-50">
          <span className="shrink-0 text-slate-500">{e.ts.slice(11, 19)}</span>
          <Badge tone={EVENT_TONE(e.event_type) as "slate"}>{humanize(e.event_type)}</Badge>
          <span className="min-w-0 flex-1 truncate text-slate-700" title={summarise(e)}>{summarise(e)}</span>
          <span className="ml-auto hidden shrink-0 sm:inline text-slate-500" title={e.hash}>{shortHash(e.hash, 6)}</span>
        </li>
      ))}
    </ol>
  );
}
