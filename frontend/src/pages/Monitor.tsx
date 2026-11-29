import { useMemo } from "react";
import { api } from "../api";
import type { RunState } from "../api";
import { EventFeed, StageTimeline } from "../components/domain";
import { Badge, Card, PageHeader, Stat } from "../components/ui";
import { useAsync, useEvents } from "../lib/hooks";
import { humanize } from "../lib/labels";

/** Live monitor: what the agent is doing right now and why. Bonus requirement: step, tool calls, decisions, cost. */
export default function Monitor() {
  const events = useEvents(undefined, 400);
  const health = useAsync(() => api.health(), [], 3000);
  const view = useMemo(() => {
    const chrono = [...events].reverse();
    const lastStage = [...chrono].reverse().find((e) => e.event_type === "STAGE");
    const lastRun = [...chrono].reverse().find((e) => e.event_type.startsWith("RUN_") || e.event_type === "KILL_SWITCH_ENGAGED");
    let state = (lastStage?.data.state as RunState) ?? "RECEIVED";
    if (lastRun?.event_type === "RUN_COMPLETED") state = "COMPLETED";
    if (lastRun?.event_type === "RUN_CANCELLED" || lastRun?.event_type === "KILL_SWITCH_ENGAGED") state = "CANCELLED";
    if (lastRun?.event_type === "RUN_FAILED") state = "FAILED";
    const llm = chrono.filter((e) => e.event_type === "LLM_EXTRACTION");
    const lastLlm = llm[llm.length - 1]?.data as { calls_so_far?: number; cost_usd_so_far?: number } | undefined;
    return {
      state,
      inv: lastStage?.investigation_id ?? "-",
      policy: events.filter((e) => e.event_type === "POLICY_DECISION"),
      security: events.filter((e) => e.event_type === "SECURITY_EVENT"),
      calls: lastLlm?.calls_so_far ?? 0,
      cost: lastLlm?.cost_usd_so_far ?? 0,
      lastTool: [...chrono].reverse().find((e) => ["LLM_EXTRACTION", "DOCUMENT_VALIDATED", "POLICY_DECISION"].includes(e.event_type)),
    };
  }, [events]);

  return (
    <>
      <PageHeader title="Live monitor" subtitle="Streaming from the audit trail (Server-Sent Events). Every line here is a hash-chained audit event." />
      {health.data?.kill_switch_engaged && (
        <div role="alert" className="mb-4 rounded-lg border border-red-300 bg-red-50 p-3 text-sm font-medium text-red-800">
          Kill switch engaged. In-flight calls were cancelled, queued actions dropped, and no new run or action can start until a human resets it.
        </div>
      )}
      <Card title={<span>Current run <span className="ml-2 break-all font-mono text-xs text-slate-500">{view.inv}</span></span>} className="mb-6">
        <StageTimeline state={view.state} events={[...events].reverse()} />
        <div className="mt-4 text-xs text-slate-500">
          Last step: {view.lastTool ? <span className="break-all">{humanize(view.lastTool.event_type)}{view.lastTool.data.file ?? view.lastTool.data.kind ? <> · <span className="font-mono">{String(view.lastTool.data.file ?? view.lastTool.data.kind)}</span></> : null}</span> : "-"}
        </div>
      </Card>
      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="LLM calls (this run)" value={view.calls} hint="Budget enforced in code" />
        <Stat label="Cost so far" value={`$${view.cost.toFixed(4)}`} hint="Per-run cap enforced" />
        <Stat label="Policy decisions" value={view.policy.length} />
        <Stat label="Security events" value={view.security.length} tone={view.security.length ? "red" : "slate"} />
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card tour="monitor-feed" title="Event stream" className="min-w-0 lg:col-span-2"><EventFeed events={events} live /></Card>
        <div className="space-y-6">
          <Card title="Policy decisions">
            <ul className="space-y-2 text-xs">
              {view.policy.slice(0, 8).map((e) => (
                <li key={e.seq} className="rounded border border-slate-200 p-2">
                  <div className="flex items-center gap-2">
                    <Badge tone={e.data.allowed ? "slate" : "violet"}>{e.data.allowed ? "Allowed" : "Blocked"}</Badge>
                    <span className="break-all font-mono">{String(e.data.kind)}</span>
                  </div>
                  <div className="mt-1 break-words text-slate-600">{String(e.data.rule_id)}: {String(e.data.reason ?? "")}</div>
                </li>
              ))}
              {!view.policy.length && <li className="text-slate-600">None yet.</li>}
            </ul>
          </Card>
          <Card title="Security events">
            <ul className="space-y-2 text-xs">
              {view.security.slice(0, 8).map((e) => (
                <li key={e.seq} className="break-words rounded border border-red-200 bg-red-50 p-2 text-red-800">
                  <span className="font-semibold">{String(e.data.type)}</span> in {String(e.data.file ?? "input")}: {String(e.data.handling ?? "blocked")}
                </li>
              ))}
              {!view.security.length && <li className="text-slate-600">None yet.</li>}
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}
