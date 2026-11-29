import { useEffect } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import type { JourneyActor, JourneyStep } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, Mono, OutcomeBadge, PageHeader, ShipmentStatusBadge, cx } from "../components/ui";
import { fmtTime, useAsync, useEvents } from "../lib/hooks";
import { ReleaseButton } from "../components/ReleaseButton";

const ACTOR: Record<JourneyActor, { label: string; dot: string; text: string }> = {
  AGENT: { label: "Agent", dot: "bg-sky-500 ring-sky-200", text: "text-sky-800" },
  SUPPLIER: { label: "Supplier", dot: "bg-slate-500 ring-slate-200", text: "text-slate-700" },
  HUMAN: { label: "Human", dot: "bg-violet-600 ring-violet-200", text: "text-violet-800" },
  SYSTEM: { label: "System", dot: "bg-slate-300 ring-slate-100", text: "text-slate-600" },
};

const isStop = (s: JourneyStep) => s.kind === "ESCALATION" || s.kind === "FOLLOWUP_STOPPED" || s.status === "BLOCKED" || s.kind === "RUN_FAILED";
const isCandidate = (s: JourneyStep) => s.kind === "RELEASE_CANDIDATE";
const isHuman = (s: JourneyStep) => s.actor === "HUMAN";

function Step({ s, last }: { s: JourneyStep; last: boolean }) {
  const a = ACTOR[s.actor] ?? ACTOR.SYSTEM;
  const stop = isStop(s), cand = isCandidate(s);
  return (
    <li className="relative min-w-0 pb-5 pl-8 last:pb-0">
      {!last && <span className="absolute bottom-0 left-[9px] top-5 w-px bg-slate-200" aria-hidden="true" />}
      <span aria-hidden="true" className={cx("absolute left-0 top-1.5 h-[19px] w-[19px] rounded-full ring-4", stop ? "bg-red-600 ring-red-100" : cand ? "bg-sky-500 ring-sky-200" : a.dot)} />
      <div className={cx("min-w-0 rounded-lg border p-3",
        stop ? "border-red-200 bg-red-50" : cand ? "border-sky-200 bg-sky-50" : isHuman(s) ? "border-violet-200 bg-violet-50" : "border-slate-200 bg-white")}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <time dateTime={s.at} className="text-xs text-slate-500">{fmtTime(s.at)}</time>
          <span className={cx("text-xs font-semibold", a.text)}>{isHuman(s) ? <Badge tone="violet">Human</Badge> : a.label}</span>
          {s.rule && <Badge tone="slate" title={`Policy rule ${s.rule}`}>{s.rule}</Badge>}
          {s.status === "BLOCKED" && <Badge tone="red">Blocked</Badge>}
          {s.outcome && <OutcomeBadge outcome={s.outcome} />}
        </div>
        <p className={cx("mt-1 break-words text-sm font-medium", stop ? "text-red-800" : "text-slate-900")}>{s.title}</p>
        {s.detail && <p className="mt-0.5 break-words text-xs text-slate-600">{s.detail}</p>}
        {s.investigation_id && (
          <Link to={`/investigations/${encodeURIComponent(s.investigation_id)}`} className="mt-1 inline-block break-all text-xs font-medium text-sky-700 underline"
            aria-label={`Open investigation ${s.investigation_id}`}>
            {s.investigation_id}
          </Link>
        )}
      </div>
    </li>
  );
}

export default function ShipmentJourney() {
  const { id = "" } = useParams();
  const { data, error, reload } = useAsync(() => api.shipmentJourney(id), [id], 8000);
  const latest = useEvents()[0]?.seq;
  useEffect(() => { if (latest !== undefined) reload(); }, [latest, reload]);

  if (error && !data) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  const sh = data.shipment;
  return (
    <>
      <PageHeader
        title={<span className="flex flex-wrap items-center gap-x-3 gap-y-1"><span>Shipment <span className="break-all font-mono text-lg">{sh.id}</span></span>
          <ShipmentStatusBadge status={sh.status} /><OutcomeBadge outcome={sh.assessment} /></span>}
        subtitle={<>PO <Mono>{sh.po_number ?? "-"}</Mono>{sh.reference ? <> · {sh.reference}</> : null}{sh.supplier ? <> · {sh.supplier}</> : null}
          {sh.hold_reason ? <> · Hold: {sh.hold_reason}</> : null}</>}
        actions={<Link to="/shipments" className="text-sm font-medium text-sky-700 underline">All shipments</Link>}
      />
      <Card title="Journey"
        actions={<ul aria-label="Legend" className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">
          {(["AGENT", "SUPPLIER", "HUMAN"] as JourneyActor[]).map((k) => (
            <li key={k} className="flex items-center gap-1"><span aria-hidden="true" className={cx("h-2.5 w-2.5 rounded-full", ACTOR[k].dot.split(" ")[0])} />{ACTOR[k].label}</li>
          ))}
        </ul>}>
        {data.steps.length === 0 ? <Empty>Nothing has happened to this shipment yet.</Empty> : (
          <ol aria-label={`Journey of shipment ${sh.id}, oldest first`} className="min-w-0">
            {data.steps.map((s, i) => <Step key={`${s.at}-${i}`} s={s} last={i === data.steps.length - 1} />)}
          </ol>
        )}
      </Card>
      {sh.status === "ON_HOLD" && data.steps.some(isCandidate) && (
        <Card title="Human decision" className="mt-4">
          <p className="mb-3 text-sm text-slate-600">
            The agent re-checked this shipment and raised a release candidate. It cannot release it itself.
            A person reviews the evidence above and decides.
          </p>
          <ReleaseButton shipmentId={sh.id} assessment={sh.assessment} onReleased={reload} />
        </Card>
      )}
    </>
  );
}
