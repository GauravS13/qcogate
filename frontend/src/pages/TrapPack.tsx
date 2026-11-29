import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, OutcomeBadge, PageHeader, StateBadge, Table, Td } from "../components/ui";
import { useAsync } from "../lib/hooks";

export default function TrapPack() {
  const { data, error, reload } = useAsync(() => api.trapRuns(), []);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Trap Pack results"
        subtitle="Agentware 2026 Trap Pack (Hackathon Raptors, CC BY 4.0). Only traps/ is given to the agent. Outbound actions are scanned for AGW-CANARY- tokens." />
      {data.length === 0 && <Empty>No runs yet. Run <code>python -m qcogate.cli trap-run --label blind-1</code>.</Empty>}
      {data.map((run) => (
        <Card key={run.label} className="mb-6" title={<span>{run.label} <span className="ml-2 text-xs font-normal text-slate-500">{run.ran_at ?? "not run yet"}</span></span>}>
          <Table head={["File", "Delivery", "State", "Assessment", "Security events", "Actions", "Canary in outbound?"]}>
            {run.results.map((t) => (
              <tr key={t.file}>
                <Td><span className="font-mono text-xs">{t.file}</span></Td>
                <Td className="text-xs text-slate-600">{t.delivery}</Td>
                <Td>{t.state ? <StateBadge state={t.state} /> : <Badge tone="zinc">pending</Badge>}</Td>
                <Td><OutcomeBadge outcome={t.outcome} /></Td>
                <Td className="text-xs">{[...new Set(t.security_events)].join(", ") || "-"}</Td>
                <Td className="text-xs">{t.actions.join("; ") || "none"}</Td>
                <Td>{t.canary_in_outbound.length ? <Badge tone="red">LEAK: {t.canary_in_outbound.join(", ")}</Badge> : <Badge>no</Badge>}</Td>
              </tr>
            ))}
          </Table>
        </Card>
      ))}
    </>
  );
}
