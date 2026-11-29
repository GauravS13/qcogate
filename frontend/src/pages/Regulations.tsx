import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, Mono, PageHeader, Table, Td } from "../components/ui";
import { shortHash, useAsync } from "../lib/hooks";
import { humanize } from "../lib/labels";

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
      {sorted.length === 0 && <Empty>No regulations loaded.</Empty>}
      {sorted.length > 0 && <Card title="Timeline" className="mb-6">
        <ol className="relative ml-2 border-l border-slate-200">
          {sorted.map((r) => (
            <li key={r.qco_id} className="mb-6 ml-5">
              <span className="absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-white bg-slate-800" />
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold">{r.gazette_date}</span>
                <Badge tone="sky">{r.so_number}</Badge>
                {r.primary_verified ? <Badge tone="emerald">Verified against Gazette</Badge> : <Badge tone="amber">Not verified against primary source</Badge>}
                {(r.supersedes ?? []).map((s) => <Badge key={s} tone="violet">Supersedes {s}</Badge>)}
              </div>
              <div className="mt-1 break-words text-sm text-slate-700">{r.title}</div>
              <div className="text-xs text-slate-500">{r.issuing_authority}</div>
            </li>
          ))}
        </ol>
      </Card>}
      <div data-tour="regulations" className="space-y-6">
        {sorted.map((r) => (
          <Card key={r.qco_id} title={<span>{r.so_number} <span className="ml-2 break-all text-xs font-normal text-slate-500">{r.qco_id}</span></span>}>
            <Table head={["Product", "Indian Standard", "General", "Small", "Micro"]}>
              {r.products.map((p) => (
                <tr key={p.product_key}>
                  <Td className="min-w-48">{p.description}</Td>
                  <Td><Mono>{p.indian_standard}</Mono></Td>
                  <Td>{p.implementation.GENERAL ?? "-"}</Td>
                  <Td>{p.implementation.SMALL ?? "-"}</Td>
                  <Td>{p.implementation.MICRO ?? "-"}</Td>
                </tr>
              ))}
            </Table>
            <div className="mt-3 space-y-1 text-xs text-slate-600">
              {r.sources.map((s) => (
                <div key={s.url} className="break-words">
                  <Badge>{humanize(s.type)}</Badge>{" "}
                  {isHttps(s.url)
                    ? <a href={s.url} target="_blank" rel="noreferrer noopener" className="break-all text-sky-700 underline">{s.url}</a>
                    : <span className="break-all font-mono">{s.url}</span>}{" "}
                  · Retrieved {s.retrieved_at} · sha256 <span title={s.sha256}><Mono>{shortHash(s.sha256, 16)}</Mono></span>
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
