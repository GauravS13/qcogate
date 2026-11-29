import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { ActionsList, ChecksList, EvidenceView, EventFeed, StageTimeline } from "../components/domain";
import { Badge, Card, ErrorBox, LineStatusBadge, Loading, Mono, OutcomeBadge, PageHeader, RetryInfo, Spinner, StateBadge, Table, Tabs, Td, panelId, tabId } from "../components/ui";
import { fmtDuration, fmtTime, shortHash, useAsync, useEvents } from "../lib/hooks";
import { humanize, lcFirst } from "../lib/labels";
import { extractionHint, hhmm, maxAttempts } from "../lib/llm";

type Tab = "findings" | "products" | "actions" | "documents" | "audit";

export default function InvestigationDetail() {
  const { id = "" } = useParams();
  const { data: inv, error, reload } = useAsync(() => api.investigation(id), [id], 5000);
  const [tab, setTab] = useState<Tab>("findings");
  const live = useEvents(id);
  const health = useAsync(() => api.health(), [], 10000);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!inv) return <Loading />;
  const running = !["COMPLETED", "CANCELLED", "FAILED"].includes(inv.state);
  const r = inv.result;
  // Merge streamed events with the fetched ones (deduplicated by sequence number) so the page reacts between polls.
  const bySeq = new Map(inv.events.map((e) => [e.seq, e]));
  live.forEach((e) => bySeq.set(e.seq, e));
  const events = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  const waiting = inv.state === "WAITING_FOR_LLM";
  // LLM_GAVE_UP is followed by RUN_FAILED, so look for it anywhere rather than only at the end.
  const gaveUpEv = [...events].reverse().find((e) => e.event_type === "LLM_GAVE_UP");
  const gaveUp = !!gaveUpEv;
  const waitEv = [...events].reverse().find((e) => e.event_type === "WAITING_FOR_LLM")?.data as Record<string, unknown> | undefined;
  const attempt = inv.llm_wait_attempts ?? (typeof waitEv?.attempt === "number" ? waitEv.attempt : null);
  const max = (typeof waitEv?.max_attempts === "number" ? waitEv.max_attempts : null) ?? maxAttempts(health.data?.llm);
  const retryAt = inv.next_retry_at ?? (typeof waitEv?.retry_at === "string" ? waitEv.retry_at : null);
  const gaveUpAttempts = (gaveUpEv?.data as Record<string, unknown> | undefined)?.attempts;
  const replayed = events.some((e) => e.event_type === "LLM_EXTRACTION" && (e.data as Record<string, unknown> | null)?.replayed === true);
  const hint = running && !waiting ? extractionHint(events) : null;
  return (
    <>
      <PageHeader
        title={<span className="flex flex-wrap items-center gap-x-3 gap-y-1"><span className="break-all font-mono text-lg">{inv.id}</span><OutcomeBadge outcome={inv.outcome} /></span>}
        subtitle={<>Shipment {inv.shipment_id ? <Link to={`/shipments/${encodeURIComponent(inv.shipment_id)}`} className="underline" title="View shipment journey"><Mono>{inv.shipment_id}</Mono></Link> : <Mono>unmatched</Mono>} · Trigger: {lcFirst(humanize(inv.trigger))} · Started {fmtTime(inv.started_at)} · {fmtDuration(inv.started_at, inv.finished_at)}</>}
        actions={running && (
          <button onClick={() => api.cancel(inv.id).then(reload)}
            className="rounded-lg border border-red-300 px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-50">Cancel this run</button>
        )}
      />
      {waiting && (
        <div role="status" className="mb-4 rounded-lg border border-amber-200 border-l-4 border-l-amber-500 bg-amber-50 p-4 text-sm text-amber-900">
          The language model is unavailable, so nothing has been assessed or acted on yet. QCOGate will retry automatically at{" "}
          <b>{hhmm(retryAt)}</b>{attempt != null && max ? ` (attempt ${attempt} of ${max})` : ""}. STOP ALL still works.
        </div>
      )}
      {gaveUp && !waiting && (
        <div role="status" className="mb-4 rounded-lg border border-red-200 border-l-4 border-l-red-500 bg-red-50 p-4 text-sm text-red-900">
          QCOGate gave up after {String(gaveUpAttempts ?? inv.llm_wait_attempts ?? "several")} attempts and handed this to a person (triage task). No assessment was made.
        </div>
      )}
      <Card className="mb-6">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <StateBadge state={inv.state} />
          {waiting && <RetryInfo at={retryAt} attempt={attempt} max={max} />}
          {replayed && <Badge tone="violet" title="Model output re-served from recorded live Gemini runs (replay mode). Rules, policy and actions ran live.">Replayed model responses</Badge>}
          {r && <span className="text-xs text-slate-600">Rules evaluated as of <b>{r.evaluated_as_of}</b></span>}
          <span className="text-xs text-slate-600">LLM calls {inv.llm_calls} · cost ${inv.cost_usd.toFixed(4)}</span>
          {inv.error && <Badge tone="red"><span className="whitespace-normal break-words">{inv.error}</span></Badge>}
        </div>
        {replayed && <p className="mt-2 text-xs text-slate-600">Model output re-served from recorded live Gemini runs (replay mode). Rules, policy and actions ran live.</p>}
        <div className="mt-4"><StageTimeline state={inv.state} events={events} /></div>
        {hint && <p className="mt-3 flex items-center gap-2 text-xs text-sky-800" role="status"><Spinner />{hint}</p>}
        {r?.regulatory_notes.length ? (
          <ul className="mt-3 list-disc break-words pl-5 text-xs text-slate-600">{r.regulatory_notes.map((n) => <li key={n}>{n}</li>)}</ul>
        ) : null}
      </Card>

      <Tabs<Tab> value={tab} onChange={setTab} tabs={[
        { id: "findings", label: `Findings and evidence (${r?.findings.length ?? 0})` },
        { id: "products", label: `Products and licences (${r?.lines.length ?? 0})` },
        { id: "actions", label: `Actions (${inv.actions.length})` },
        { id: "documents", label: `Documents (${inv.documents.length})` },
        { id: "audit", label: `Audit trail (${events.length})` },
      ]} />

      <div data-tour="findings" role="tabpanel" id={panelId(tab)} aria-labelledby={tabId(tab)}>
      {tab === "findings" && (r ? <EvidenceView findings={r.findings} documents={inv.documents} />
        : <Card><p className="text-sm text-slate-600">No assessment: the run did not complete (state: {lcFirst(humanize(inv.state))}). Nothing was assumed.</p></Card>)}

      {tab === "products" && (
        <div className="space-y-4">
          {(r?.lines ?? []).map((l, i) => (
            <Card key={i} title={<span className="flex flex-wrap items-center gap-2"><span className="min-w-0 break-words">{l.description ?? "(unnamed product)"}</span> {l.model && <Mono>{l.model}</Mono>} <LineStatusBadge status={l.status} /></span>}>
              {l.qco && (
                <div className="mb-3 flex flex-wrap gap-2 text-xs">
                  <Badge tone="sky">{l.qco.so_number}</Badge><Badge>{l.qco.indian_standard}</Badge>
                  <Badge tone={l.qco.match_confidence === "HIGH" ? "slate" : "amber"}>Matched by {lcFirst(humanize(l.qco.match_basis))}</Badge>
                  <span className="text-slate-600">Gazette {l.qco.gazette_date}</span>
                </div>
              )}
              {l.notes.length > 0 && <ul className="mb-3 list-disc pl-5 text-xs text-slate-600">{l.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Licence checks</h4>
              <ChecksList checks={l.checks} />
            </Card>
          ))}
          {!r && <Card><p className="text-sm text-slate-600">No product assessment for this run.</p></Card>}
        </div>
      )}

      {tab === "actions" && <Card><ActionsList actions={inv.actions} /></Card>}

      {tab === "documents" && (
        <Card>
          <Table head={["File", "Type", "Status", "Pages", "Size", "sha256"]}>
            {inv.documents.map((d) => (
              <tr key={d.id}>
                <Td><span className="break-all"><Mono>{d.filename}</Mono></span></Td>
                <Td className="text-xs">{d.doc_type ? humanize(d.doc_type) : "-"}</Td>
                <Td><Badge tone={d.status === "OK" ? "slate" : "amber"}>{humanize(d.status)}</Badge></Td>
                <Td className="text-xs">{d.page_count ?? "-"}</Td>
                <Td className="text-xs">{(d.size_bytes / 1024).toFixed(1)} KB</Td>
                <Td><span title={d.sha256}><Mono>{shortHash(d.sha256, 16)}</Mono></span></Td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      {tab === "audit" && (
        <Card actions={<Link to="/audit" className="text-xs text-sky-700 hover:underline">Verify chain →</Link>}>
          <EventFeed events={[...events].reverse()} />
        </Card>
      )}
      </div>
    </>
  );
}
