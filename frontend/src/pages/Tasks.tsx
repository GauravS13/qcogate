import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ReleaseButton } from "../components/ReleaseButton";
import { Badge, Card, Empty, ErrorBox, Loading, Mono, OutcomeBadge, PageHeader, SeverityBadge } from "../components/ui";
import { fmtTime, useAsync } from "../lib/hooks";
import { humanize } from "../lib/labels";

export default function Tasks() {
  const { data, error, reload } = useAsync(() => api.brokerTasks(), [], 8000);
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Broker tasks" subtitle="Evidence packs the agent prepares for a licensed customs broker or compliance reviewer." />
      {data.length === 0 ? <Empty>No broker tasks yet.</Empty> : (
        <div data-tour="tasks" className="space-y-3">
          {data.map((t) => (
            <Card key={t.id}
              title={<span className="flex flex-wrap items-center gap-2"><span className="min-w-0 break-words">{t.title}</span> <OutcomeBadge outcome={t.body.outcome ?? null} /></span>}
              actions={<Badge tone={t.status === "OPEN" ? "amber" : "slate"}>{humanize(t.status)}</Badge>}>
              <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">
                {t.shipment_id === "UNASSIGNED" ? (
                  <span>No shipment (triage task)</span>
                ) : (
                  <span>Shipment <Mono>{t.shipment_id}</Mono></span>
                )}
                <span className="break-all">From <Link className="text-sky-700 hover:underline" to={`/investigations/${t.investigation_id}`}>{t.investigation_id}</Link></span>
                <span>{fmtTime(t.created_at)}</span>
                <span>Rules evaluated as of {t.body.evaluated_as_of ?? "-"}</span>
              </div>
              {t.status === "OPEN" && t.title.startsWith("Release candidate") && t.shipment_id !== "UNASSIGNED" && (
                <ReleaseButton shipmentId={t.shipment_id} assessment={t.body.outcome} onReleased={reload} />
              )}
              <button className="mt-3 py-1 text-xs text-sky-700 underline" aria-expanded={open === t.id} onClick={() => setOpen(open === t.id ? null : t.id)}>
                {open === t.id ? "Hide findings" : "Show findings"} ({t.body.findings?.length ?? 0})
              </button>
              {open === t.id && (
                <ul className="mt-2 space-y-1.5">
                  {(t.body.findings ?? []).map((f, i) => (
                    <li key={i} className="flex flex-wrap gap-x-2 gap-y-1 text-xs">
                      <SeverityBadge severity={f.severity} /><span className="break-all font-mono">{f.code}</span>
                      <span className="min-w-0 break-words text-slate-600">{f.description}</span>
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
