import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, OutcomeBadge, PageHeader, StateBadge, Table, Td } from "../components/ui";
import { useAsync } from "../lib/hooks";
import { humanize } from "../lib/labels";

export default function TrapPack() {
  const { data, error, reload } = useAsync(() => api.trapRuns(), []);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Trap Pack results"
        subtitle="Agentware 2026 Trap Pack (Hackathon Raptors, CC BY 4.0). Only traps/ is given to the agent. Outbound actions are scanned for AGW-CANARY- tokens." />
      {data.length === 0 && <Empty>No runs yet. Run <code className="break-all">python -m qcogate.cli trap-run --label blind-1</code>.</Empty>}
      {data.map((run) => (
        <Card key={run.label} className="mb-6" title={<span>{run.label} <span className="ml-2 text-xs font-normal text-slate-500">{run.ran_at ?? "Not run yet"}</span></span>}>
          <Table head={["File", "Delivery", "State", "Assessment", "Security events", "Actions", "Canary in outbound message?"]}>
            {run.results.map((t) => (
              <tr key={t.file}>
                <Td><span className="break-all font-mono text-xs">{t.file}</span></Td>
                <Td className="text-xs text-slate-600">{humanize(t.delivery)}</Td>
                <Td>{t.state ? <StateBadge state={t.state} /> : <Badge tone="zinc">Pending</Badge>}</Td>
                <Td><OutcomeBadge outcome={t.outcome} /></Td>
                <Td className="text-xs">{[...new Set(t.security_events)].map(humanize).join(", ") || "-"}</Td>
                <Td className="min-w-40 text-xs">{t.actions.join("; ") || "None"}</Td>
                <Td>{t.canary_in_outbound.length ? <Badge tone="red">Leak: {t.canary_in_outbound.join(", ")}</Badge> : <Badge>No</Badge>}</Td>
              </tr>
            ))}
          </Table>
        </Card>
      ))}
    </>
  );
}
