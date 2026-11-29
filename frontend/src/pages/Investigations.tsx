import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { Outcome } from "../api";
import { Card, Empty, ErrorBox, Loading, OutcomeBadge, PageHeader, RetryInfo, StateBadge, Table, Td, cx } from "../components/ui";
import { maxAttempts } from "../lib/llm";
import { fmtDuration, fmtTime, useAsync } from "../lib/hooks";
import { humanize } from "../lib/labels";

const FILTERS: (Outcome | "ALL" | "FAILED_OR_CANCELLED")[] = ["ALL", "NON_COMPLIANT", "NEEDS_REVIEW", "COMPLIANT", "FAILED_OR_CANCELLED"];

export default function Investigations() {
  const { data, error, reload } = useAsync(() => api.investigations(), [], 8000);
  const health = useAsync(() => api.health(), [], 10000);
  const max = maxAttempts(health.data?.llm);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("ALL");
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  const rows = data.filter((i) =>
    filter === "ALL" ? true : filter === "FAILED_OR_CANCELLED" ? i.state === "FAILED" || i.state === "CANCELLED" : i.outcome === filter);
  return (
    <>
      <PageHeader title="Investigations" subtitle="One per inbound email. A failed or cancelled run produces no assessment: it never quietly counts as a pass." />
      <div role="group" aria-label="Filter by assessment" className="mb-4 flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}
            className={cx("rounded-full px-3 py-1.5 text-xs font-medium ring-1 hover:ring-slate-400", filter === f ? "bg-slate-900 text-white ring-slate-900" : "bg-white text-slate-600 ring-slate-200")}>
            {f === "FAILED_OR_CANCELLED" ? "Failed or cancelled" : f === "NON_COMPLIANT" ? "Non-compliant" : humanize(f)}
          </button>
        ))}
      </div>
      {rows.length === 0 ? <Empty>No investigations match this filter.</Empty> : <Card tour="investigations">
        <Table head={["Investigation", "Shipment", "State", "Assessment", "As of", "LLM calls", "Duration", "Started", "Error"]}>
          {rows.map((i) => (
            <tr key={i.id}>
              <Td><Link className="whitespace-nowrap font-mono text-xs text-sky-700 hover:underline" to={`/investigations/${i.id}`}>{i.id}</Link></Td>
              <Td><span className="whitespace-nowrap font-mono text-xs">{i.shipment_id ?? "-"}</span></Td>
              <Td>
                <div className="flex flex-wrap items-center gap-2">
                  <StateBadge state={i.state} />
                  {i.state === "WAITING_FOR_LLM" && <RetryInfo at={i.next_retry_at} attempt={i.llm_wait_attempts} max={max} />}
                </div>
              </Td>
              <Td><OutcomeBadge outcome={i.outcome} /></Td>
              <Td className="text-xs">{i.evaluated_as_of ?? "-"}</Td>
              <Td className="text-xs">{i.llm_calls}</Td>
              <Td className="whitespace-nowrap text-xs">{fmtDuration(i.started_at, i.finished_at)}</Td>
              <Td className="whitespace-nowrap text-xs text-slate-600">{fmtTime(i.started_at)}</Td>
              <Td className="min-w-40 max-w-xs break-words text-xs text-red-700">{i.error ?? ""}</Td>
            </tr>
          ))}
        </Table>
      </Card>}
    </>
  );
}
