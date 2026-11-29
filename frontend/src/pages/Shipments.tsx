import { Link } from "react-router-dom";
import { api } from "../api";
import { Card, Empty, ErrorBox, Loading, Mono, OutcomeBadge, PageHeader, ShipmentStatusBadge, Table, Td } from "../components/ui";
import { fmtTime, useAsync } from "../lib/hooks";

export default function Shipments() {
  const { data, error, reload } = useAsync(() => api.shipments(), [], 8000);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Shipments"
        subtitle="The agent can place a hold. Only a human, via the admin-token endpoint, can release a shipment or mark it compliant." />
      {data.length === 0 ? <Empty>No shipments yet.</Empty> : <Card>
        <Table head={["Shipment", "PO", "Goods", "Status", "Latest assessment", "Hold reason", "Updated"]}>
          {data.map((s) => (
            <tr key={s.id}>
              <Td><span className="whitespace-nowrap"><Mono>{s.id}</Mono></span>{" "}
                <Link to={`/shipments/${encodeURIComponent(s.id)}`} className="text-xs font-medium text-sky-700 underline"
                  aria-label={`View journey of shipment ${s.id}`}>View journey</Link></Td>
              <Td>{s.po_number ?? "-"}</Td>
              <Td>{s.reference ?? "-"}</Td>
              <Td><ShipmentStatusBadge status={s.status} /></Td>
              <Td><OutcomeBadge outcome={s.assessment} /></Td>
              <Td className="min-w-48 max-w-sm break-words text-xs text-slate-600">{s.hold_reason ?? "-"}</Td>
              <Td className="whitespace-nowrap text-xs text-slate-600">{fmtTime(s.updated_at)}</Td>
            </tr>
          ))}
        </Table>
      </Card>}
    </>
  );
}
