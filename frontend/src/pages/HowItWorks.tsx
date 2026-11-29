import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, OutcomeBadge, PageHeader } from "../components/ui";

interface Step { title: string; body: ReactNode; tag?: ReactNode }

const PIPELINE: Step[] = [
  { title: "A supplier email arrives",
    body: <>Documents (purchase order, invoice, bill of lading, spec, licence copy) land in a sandbox inbox. A second trigger is the regulation watcher: a new verified Gazette order re-checks open shipments with no new LLM call.</> },
  { title: "Validate the documents",
    body: <>Hidden text and instructions planted in a document are flagged and ignored. They are logged as security events.</> },
  { title: "Extract fields with an LLM that has no tools",
    body: <>The model can only read and answer. Every value it returns must quote the document verbatim, otherwise it is dropped.</> },
  { title: "Deterministic rules decide",
    body: <>Plain code, not the model, checks that the QCO is in force on the date and runs five licence checks: the licence exists, the manufacturer, the factory, the product and standard, and the validity dates. The rules fail closed.</> },
  { title: "Outcome",
    body: <>One of three results, shown below. Anything the rules cannot confirm becomes needs review, never a pass.</>,
    tag: <div className="mt-3 flex flex-wrap gap-2"><OutcomeBadge outcome="COMPLIANT" /><OutcomeBadge outcome="NON_COMPLIANT" /><OutcomeBadge outcome="NEEDS_REVIEW" /></div> },
  { title: "Actions, gated by policy",
    body: <>Hold the shipment, open a broker task, and email the supplier contact on file. The address is never taken from a document.</> },
  { title: "If the supplier is silent",
    body: <>The agent sends one reminder, then stops and escalates to a person.</> },
];

const CAN = [
  "Read supplier emails and documents and check them against the QCO and the supplier's licence.",
  "Show every finding with the document quote it rests on.",
  "Hold a shipment and open a broker task with an evidence pack.",
  "Email the supplier contact on file to ask for a correction, and send one reminder.",
  "Re-check open shipments when a new verified Gazette order arrives.",
  "Re-check on a verified corrected reply and, if compliant, open a release candidate task.",
];
const NEVER = [
  "Release a shipment or a hold. Only a person can.",
  "Email an address taken from a document.",
  "Follow instructions written inside a document.",
  "Send more than one reminder.",
  "Treat a failed, cancelled or unclear run as a pass.",
  "Give legal advice or replace customs clearance.",
];

const SAFETY: { title: string; body: string }[] = [
  { title: "STOP ALL kill switch", body: "Always visible. It cancels running work, drops queued actions and persists across restarts. Only a person can reset it." },
  { title: "Hash-chained audit trail", body: "Every event is chained to the one before it, so an edit or deletion breaks the chain. You can verify it on the Audit trail page." },
  { title: "Policy gate", body: "Each action is checked against policy rules before it runs. Blocked actions are logged with the rule and the reason." },
  { title: "LLM fallback chain", body: "If a model fails, the next one in the chain is tried. If none answer, the run shows waiting for LLM, retries, then hands over to a person." },
];

const GLOSSARY: { term: string; def: string }[] = [
  { term: "BIS", def: "Bureau of Indian Standards. It issues the licences that let a factory make goods covered by a QCO." },
  { term: "QCO", def: "Quality Control Order. A government order that makes a BIS standard mandatory for certain products." },
  { term: "FMCS licence", def: "Foreign Manufacturers Certification Scheme. A BIS licence for a factory outside India, tied to a product, a standard and a factory address." },
  { term: "Gazette S.O.", def: "Statutory Order published in the Gazette of India. The Regulations page tracks real orders such as S.O. 219(E) and S.O. 5624(E)." },
  { term: "Broker task", def: "An evidence pack for a licensed customs broker or compliance reviewer to decide on." },
  { term: "Release candidate", def: "A task opened when a corrected reply re-checks as compliant. It asks a person to sign off; it does not release anything." },
];

function Connector() {
  return <div aria-hidden="true" className="ml-[1.0625rem] h-4 w-0.5 bg-slate-300" />;
}

function Marker({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "sky" | "violet" }) {
  const c = tone === "sky" ? "bg-sky-700 text-white" : tone === "violet" ? "bg-violet-700 text-white" : "bg-slate-900 text-white";
  return <span aria-hidden="true" className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold ${c}`}>{children}</span>;
}

export default function HowItWorks() {
  return (
    <>
      <PageHeader title="How it works"
        subtitle="What QCOGate does with a supplier email, what it can and cannot do, and what keeps it safe." />

      <Card title="From email to outcome" className="mb-6">
        <ol className="max-w-3xl">
          {PIPELINE.map((s, i) => (
            <li key={s.title}>
              {i > 0 && <Connector />}
              <div className="flex gap-3">
                <Marker>{i + 1}</Marker>
                <div className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white p-3">
                  <h3 className="text-sm font-semibold text-slate-900">{s.title}</h3>
                  <p className="mt-1 text-sm leading-6 text-slate-600">{s.body}</p>
                  {s.tag}
                </div>
              </div>
            </li>
          ))}
          <li>
            <Connector />
            <div className="flex gap-3">
              <Marker tone="sky">↻</Marker>
              <div className="min-w-0 flex-1 rounded-lg border border-sky-200 bg-sky-50 p-3">
                <h3 className="text-sm font-semibold text-sky-900">Follow-up loop</h3>
                <p className="mt-1 text-sm leading-6 text-sky-900">
                  A verified corrected reply from the supplier goes back to step 2 for a re-check. If the result is compliant, the agent opens a release candidate task for a person.
                </p>
              </div>
            </div>
          </li>
          <li>
            <Connector />
            <div className="flex gap-3">
              <Marker tone="violet">★</Marker>
              <div className="min-w-0 flex-1 rounded-lg border border-violet-200 bg-violet-50 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-violet-900">Release is human-only</h3>
                  <Badge tone="violet">A person decides</Badge>
                </div>
                <p className="mt-1 text-sm leading-6 text-violet-900">
                  Releasing a hold is never done by the agent. Compliant always means pending human sign-off.
                </p>
              </div>
            </div>
          </li>
        </ol>
      </Card>

      <div className="mb-6 grid grid-cols-1 gap-6 md:grid-cols-2">
        <Card title="What the agent can do">
          <ul className="space-y-2 text-sm leading-6 text-slate-700">
            {CAN.map((t) => <li key={t} className="flex gap-2"><span aria-hidden="true" className="text-sky-700">+</span><span>{t}</span></li>)}
          </ul>
        </Card>
        <Card title="What it can never do">
          <ul className="space-y-2 text-sm leading-6 text-slate-700">
            {NEVER.map((t) => <li key={t} className="flex gap-2"><span aria-hidden="true" className="font-bold text-red-700">×</span><span>{t}</span></li>)}
          </ul>
        </Card>
      </div>

      <Card title="Safety controls" className="mb-6">
        <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {SAFETY.map((s) => (
            <div key={s.title} className="rounded-lg border border-slate-200 p-3">
              <dt className="text-sm font-semibold text-slate-900">{s.title}</dt>
              <dd className="mt-1 text-sm leading-6 text-slate-600">{s.body}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-4 text-xs text-slate-600">
          See it working: the <Link className="text-sky-700 hover:underline" to="/trap-pack">Trap Pack</Link> shows the adversarial test results, and the <Link className="text-sky-700 hover:underline" to="/audit">Audit trail</Link> lets you verify the chain.
        </p>
      </Card>

      <Card title="Glossary" className="mb-6">
        <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
          {GLOSSARY.map((g) => (
            <div key={g.term}>
              <dt className="text-sm font-semibold text-slate-900">{g.term}</dt>
              <dd className="text-sm leading-6 text-slate-600">{g.def}</dd>
            </div>
          ))}
        </dl>
      </Card>

      <p className="text-xs text-slate-600">QCOGate is an investigation aid, not legal advice. It cannot approve or release a shipment.</p>
      <p className="mt-2 text-xs text-slate-600">Built by <span className="font-semibold text-slate-800">Team Ashtavinayak</span> for Agentware 2026 (Open Track).</p>
    </>
  );
}
