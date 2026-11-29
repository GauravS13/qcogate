import { api } from "../api";
import { EventFeed } from "../components/domain";
import { Badge, Card, ErrorBox, Loading, Mono, PageHeader } from "../components/ui";
import { useAsync, useEvents } from "../lib/hooks";

export default function Audit() {
  const v = useAsync(() => api.auditVerify(), [], 10000);
  const events = useEvents(undefined, 100);
  if (v.error) return <ErrorBox error={v.error} onRetry={v.reload} />;
  if (!v.data) return <Loading />;
  const r = v.data;
  return (
    <>
      <PageHeader title="Audit trail"
        subtitle="Append-only, hash-chained: hash_n = SHA256(prev_hash || canonical_json(event_n)). Editing or removing any event breaks the chain at that point." />
      <Card tour="audit-verify" className="mb-6" title="Chain verification" actions={<button className="py-1 text-xs text-sky-700 underline" onClick={v.reload}>Re-verify</button>}>
        <div className="flex flex-wrap items-center gap-4">
          {r.ok ? <Badge tone="emerald">Chain intact</Badge> : <Badge tone="red">Chain broken{r.broken_at_seq ? ` at event ${r.broken_at_seq}` : ""}</Badge>}
          <span className="text-sm text-slate-600">{r.checked === 1 ? "1 event checked" : `${r.checked} events checked`}</span>
          {r.error && <span className="text-sm text-red-700">{r.error}</span>}
        </div>
        <div className="mt-3 break-words text-xs text-slate-600">
          Head hash <Mono>{r.head}</Mono>
          <p className="mt-1 text-slate-500">
            Truncating the newest events can only be detected against a saved head. Exported traces end with the head, and{" "}
            <Mono>python -m qcogate.cli audit-verify --expected-head HASH</Mono> checks it.
          </p>
        </div>
      </Card>
      <Card title="Latest events"><EventFeed events={events} /></Card>
    </>
  );
}
