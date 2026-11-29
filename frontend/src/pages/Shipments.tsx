import { api } from "../api";
import { Card, ErrorBox, Loading, Mono, OutcomeBadge, PageHeader, ShipmentStatusBadge, Table, Td } from "../components/ui";
import { fmtTime, useAsync } from "../lib/hooks";

export default function Shipments() {
  const { data, error, reload } = useAsync(() => api.shipments(), [], 8000);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader title="Shipments"
        subtitle="The agent can place a hold. Only a human, via the admin-token endpoint, can release a shipment or mark it compliant." />
      <Card>
        <Table head={["Shipment", "PO", "Goods", "Status", "Latest assessment", "Hold reason", "Updated"]}>
          {data.map((s) => (
            <tr key={s.id}>
              <Td><Mono>{s.id}</Mono></Td>
              <Td>{s.po_number ?? "-"}</Td>
              <Td>{s.reference ?? "-"}</Td>
              <Td><ShipmentStatusBadge status={s.status} /></Td>
              <Td><OutcomeBadge outcome={s.assessment} /></Td>
              <Td className="max-w-sm text-xs text-slate-600">{s.hold_reason ?? "-"}</Td>
              <Td className="text-xs text-slate-500">{fmtTime(s.updated_at)}</Td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
