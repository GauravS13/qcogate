import { Link } from "react-router-dom";
import { api } from "../api";
import { EventFeed } from "../components/domain";
import { plural } from "../lib/labels";
import { llmChipStatus } from "../lib/llm";
import { Badge, Card, Countdown, ErrorBox, Loading, OutcomeBadge, PageHeader, ShipmentStatusBadge, StateBadge, Stat, Table, Td } from "../components/ui";
import { fmtTime, useAsync, useEvents } from "../lib/hooks";

export default function Overview() {
  const inv = useAsync(() => api.investigations(), [], 8000);
  const ship = useAsync(() => api.shipments(), [], 8000);
  const events = useEvents();
  const health = useAsync(() => api.health(), [], 10000);
  const llm = health.data?.llm;
  const llmStatus = llmChipStatus(llm);
  if (inv.error) return <ErrorBox error={inv.error} onRetry={inv.reload} />;
  if (!inv.data || !ship.data) return <Loading />;
  const held = ship.data.filter((s) => s.status === "ON_HOLD");
  const review = inv.data.filter((i) => i.outcome === "NEEDS_REVIEW" || i.outcome === "NON_COMPLIANT").length;
  const security = events.filter((e) => e.event_type === "SECURITY_EVENT").length;
  return (
    <>
      <PageHeader title="Overview" subtitle="Shipment documents arrive by email; QCOGate investigates unattended and holds anything it cannot clear." />
      <div data-tour="overview-stats" className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Open shipments" value={ship.data.filter((s) => s.status !== "RELEASED").length} />
        <Stat label="On hold" value={held.length} tone={held.length ? "red" : "slate"} hint="Only a human can release" />
        <Stat label="Need human review" value={review} tone={review ? "amber" : "slate"} />
        <Stat label="Security events (live)" value={security} tone={security ? "red" : "slate"} hint="Injection attempts are ignored and logged" />
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        <Card title="Recent investigations" className="lg:col-span-3" actions={<Link to="/investigations" className="text-xs text-sky-700 hover:underline">All investigations →</Link>}>
          <Table head={["Investigation", "Shipment", "State", "Assessment", "Started"]}>
            {inv.data.slice(0, 6).map((i) => (
              <tr key={i.id}>
                <Td><Link className="whitespace-nowrap font-mono text-xs text-sky-700 hover:underline" to={`/investigations/${i.id}`}>{i.id}</Link></Td>
                <Td><span className="whitespace-nowrap font-mono text-xs">{i.shipment_id ?? "-"}</span></Td>
                <Td><StateBadge state={i.state} /></Td>
                <Td><OutcomeBadge outcome={i.outcome} /></Td>
                <Td className="whitespace-nowrap text-xs text-slate-600">{fmtTime(i.started_at)}</Td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card title="Live activity" className="lg:col-span-2" actions={<Link to="/monitor" className="text-xs text-sky-700 hover:underline">Live monitor →</Link>}>
          <EventFeed events={events.slice(0, 12)} compact />
        </Card>
        <Card title="Language model" className="lg:col-span-5">
          <p className={`mb-3 text-sm ${llmStatus.tone === "red" ? "text-red-700" : llmStatus.tone === "amber" ? "text-amber-800" : "text-slate-700"}`}>{llmStatus.label}</p>
          {llm?.chain?.length ? (
            <ul className="grid grid-cols-1 gap-2 lg:grid-cols-3">
              {llm.chain.map((name, i) => {
                const m = llm.models.find((x) => x.name === name);
                return (
                  <li key={name} className="rounded-lg border border-slate-200 p-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="min-w-0 break-all font-mono text-slate-800">{name}</span>
                      <Badge tone={m?.state === "cooling_down" ? "amber" : "slate"}>{m?.state === "cooling_down" ? "Cooling down" : m?.state === "ok" ? "OK" : "Not tried yet"}</Badge>
                    </div>
                    <div className="mt-1 text-slate-500">{i === 0 ? "Primary" : `Fallback ${i}`}{llm.active_model === name ? " · active" : ""}{m && m.failures > 0 ? ` · ${plural(m.failures, "failure")}` : ""}</div>
                    {m?.state === "cooling_down" && m.cooldown_until && <div className="mt-1 text-amber-800">back in <Countdown until={m.cooldown_until} /></div>}
                    {m?.last_error && <div className="mt-1 break-words text-slate-600">Last error: {m.last_error}</div>}
                  </li>
                );
              })}
            </ul>
          ) : <p className="text-sm text-slate-500">This backend does not report language model status.</p>}
          {llm && llm.waiting_investigations > 0 && <p className="mt-3 text-xs text-amber-800">{plural(llm.waiting_investigations, "investigation")} waiting for the LLM.</p>}
        </Card>
        <Card title="Shipments on hold" className="lg:col-span-5">
          {held.length === 0 ? <p className="text-sm text-slate-600">No shipments on hold.</p> : (
            <Table head={["Shipment", "PO", "Goods", "Status", "Hold reason"]}>
              {held.map((s) => (
                <tr key={s.id}>
                  <Td><span className="whitespace-nowrap font-mono text-xs">{s.id}</span></Td>
                  <Td>{s.po_number ?? "-"}</Td>
                  <Td>{s.reference ?? "-"}</Td>
                  <Td><ShipmentStatusBadge status={s.status} /></Td>
                  <Td className="min-w-48 text-xs text-slate-600">{s.hold_reason ?? "-"}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      </div>
    </>
  );
}
