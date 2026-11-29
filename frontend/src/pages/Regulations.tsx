import { api } from "../api";
import { Badge, Card, ErrorBox, Loading, Mono, PageHeader, Table, Td } from "../components/ui";
import { shortHash, useAsync } from "../lib/hooks";

/** Only real https URLs become links; anything else (e.g. javascript:) is shown as inert text. */
const isHttps = (u: string) => {
  try {
    return new URL(u).protocol === "https:";
  } catch {
    return false;
  }
};

/** Versioned regulatory registry and timeline. Watcher events (REGULATION_ADDED, re-evaluations) appear in the monitor. */
export default function Regulations() {
  const { data, error, reload } = useAsync(() => api.regulations(), []);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  const sorted = [...data].sort((a, b) => a.gazette_date.localeCompare(b.gazette_date));
  return (
    <>
      <PageHeader title="Regulations"
        subtitle="Quality Control Orders encoded from the Gazette text, versioned by S.O. number. Rules are evaluated as of a stated date." />
      <Card title="Timeline" className="mb-6">
        <ol className="relative ml-2 border-l border-slate-200">
          {sorted.map((r) => (
            <li key={r.qco_id} className="mb-6 ml-5">
              <span className="absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-white bg-slate-800" />
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold">{r.gazette_date}</span>
                <Badge tone="sky">{r.so_number}</Badge>
                {r.primary_verified ? <Badge tone="emerald">verified against Gazette</Badge> : <Badge tone="amber">not primary-verified</Badge>}
                {(r.supersedes ?? []).map((s) => <Badge key={s} tone="violet">supersedes {s}</Badge>)}
              </div>
              <div className="mt-1 text-sm text-slate-700">{r.title}</div>
              <div className="text-xs text-slate-500">{r.issuing_authority}</div>
            </li>
          ))}
        </ol>
      </Card>
      <div className="space-y-6">
        {sorted.map((r) => (
          <Card key={r.qco_id} title={<span>{r.so_number} <span className="ml-2 text-xs font-normal text-slate-500">{r.qco_id}</span></span>}>
            <Table head={["Product", "Indian Standard", "General", "Small", "Micro"]}>
              {r.products.map((p) => (
                <tr key={p.product_key}>
                  <Td>{p.description}</Td>
                  <Td><Mono>{p.indian_standard}</Mono></Td>
                  <Td>{p.implementation.GENERAL ?? "-"}</Td>
                  <Td>{p.implementation.SMALL ?? "-"}</Td>
                  <Td>{p.implementation.MICRO ?? "-"}</Td>
                </tr>
              ))}
            </Table>
            <div className="mt-3 space-y-1 text-xs text-slate-600">
              {r.sources.map((s) => (
                <div key={s.url}>
                  <Badge>{s.type}</Badge>{" "}
                  {isHttps(s.url)
                    ? <a className="text-sky-700 underline" href={s.url} target="_blank" rel="noreferrer noopener">{s.url}</a>
                    : <span className="font-mono">{s.url}</span>}{" "}
                  · retrieved {s.retrieved_at} · sha256 <span title={s.sha256}><Mono>{shortHash(s.sha256, 16)}</Mono></span>
                  {s.note && <> · {s.note}</>}
                </div>
              ))}
              <p className="pt-1">{r.notes}</p>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}
