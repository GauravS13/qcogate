import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, Mono, OutcomeBadge, PageHeader, SeverityBadge } from "../components/ui";
import { fmtTime, useAsync } from "../lib/hooks";

export default function Tasks() {
  const { data, error, reload } = useAsync(() => api.brokerTasks(), [], 8000);
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Broker tasks" subtitle="Evidence packs the agent prepares for a licensed customs broker or compliance reviewer." />
      {data.length === 0 ? <Empty>No tasks.</Empty> : (
        <div className="space-y-3">
          {data.map((t) => (
            <Card key={t.id}
              title={<span className="flex items-center gap-2">{t.title} <OutcomeBadge outcome={t.body.outcome ?? null} /></span>}
              actions={<Badge tone={t.status === "OPEN" ? "amber" : "slate"}>{t.status.toLowerCase()}</Badge>}>
              <div className="flex flex-wrap gap-3 text-xs text-slate-500">
                {t.shipment_id === "UNASSIGNED" ? (
                  <span>No shipment (triage)</span>
                ) : (
                  <span>Shipment <Mono>{t.shipment_id}</Mono></span>
                )}
                <span>From <Link className="text-sky-700 hover:underline" to={`/investigations/${t.investigation_id}`}>{t.investigation_id}</Link></span>
                <span>{fmtTime(t.created_at)}</span>
                <span>Rules as of {t.body.evaluated_as_of ?? "-"}</span>
              </div>
              <button className="mt-3 text-xs text-sky-700 underline" onClick={() => setOpen(open === t.id ? null : t.id)}>
                {open === t.id ? "Hide" : "Show"} findings ({t.body.findings?.length ?? 0})
              </button>
              {open === t.id && (
                <ul className="mt-2 space-y-1.5">
                  {(t.body.findings ?? []).map((f, i) => (
                    <li key={i} className="flex gap-2 text-xs">
                      <SeverityBadge severity={f.severity} /><span className="font-mono">{f.code}</span>
                      <span className="text-slate-600">{f.description}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
