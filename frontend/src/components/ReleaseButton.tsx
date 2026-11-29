import { useEffect, useRef, useState } from "react";
import { isLiveRelease, releaseShipment } from "../api/human";
import { Spinner } from "./ui";

/** Human-only release of a held shipment. Inline panel, no browser dialogs; the token lives in state only. */
export function ReleaseButton({ shipmentId, assessment, onReleased }: { shipmentId: string; assessment?: string | null; onReleased?: () => void }) {
  const [open, setOpen] = useState(false);
  const [token, setToken] = useState("");
  const [note, setNote] = useState("");
  const [override, setOverride] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const tokenRef = useRef<HTMLInputElement>(null);
  const openRef = useRef<HTMLButtonElement>(null);
  const uid = `rel-${shipmentId}`;
  // The server decides on the latest finished check. Require the override when we know it is not COMPLIANT; offer it
  // (optional) when we don't know, and reveal it if the server asks for it (e.g. a newer check changed the outcome).
  const [serverWantsOverride, setServerWantsOverride] = useState(false);
  const mustOverride = (!!assessment && assessment !== "COMPLIANT") || serverWantsOverride;
  const showOverride = mustOverride || !assessment;
  const needsOverride = showOverride;
  const label = serverWantsOverride ? "non-compliant or unknown" : (assessment ?? "unknown").toLowerCase().replace(/_/g, " ");

  useEffect(() => { if (open) tokenRef.current?.focus(); }, [open]);

  function close() {
    setOpen(false); setToken(""); setNote(""); setOverride(false); setError(null);
    setTimeout(() => openRef.current?.focus(), 0);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await releaseShipment(shipmentId, { token, note: note.trim(), override: needsOverride && override });
      setToken(""); setNote(""); setDone(true); setOpen(false);
      onReleased?.();
    } catch (err) {
      setToken("");
      const status = (err as { status?: number }).status;
      const msg = err instanceof Error ? err.message : "release failed";
      if (status === 409 && /override/i.test(msg)) setServerWantsOverride(true);
      setError(`${status ? `HTTP ${status}: ` : ""}${msg}`);
      tokenRef.current?.focus();
    } finally {
      setBusy(false);
    }
  }

  const canSubmit = token.trim().length > 0 && note.trim().length >= 3 && (!mustOverride || override) && !busy;

  return (
    <div className="mt-3">
      <div aria-live="polite" role="status">
        {done && (isLiveRelease
          ? <p className="text-xs font-medium text-emerald-700">Released by a person, recorded in the audit trail</p>
          : <p className="text-xs font-medium text-violet-700">Simulated in demo data: nothing was released or recorded.</p>)}
      </div>
      {!open && !done && (
        <button ref={openRef} type="button" aria-expanded={false} aria-controls={`${uid}-panel`} onClick={() => setOpen(true)}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
          Release shipment (human)
        </button>
      )}
      {open && (
        <form id={`${uid}-panel`} onSubmit={submit} onKeyDown={(e) => { if (e.key === "Escape") close(); }}
          aria-label={`Release shipment ${shipmentId}`} className="mt-1 max-w-xl space-y-3 rounded-lg border border-slate-300 bg-slate-50 p-3 text-xs">
          <p className="rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 font-medium text-amber-900">
            This is a human decision. The agent can never do this. It is recorded in the audit trail.
          </p>
          <div>
            <label htmlFor={`${uid}-token`} className="mb-1 block font-medium text-slate-700">Admin token</label>
            <input ref={tokenRef} id={`${uid}-token`} type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} required
              className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500" />
          </div>
          <div>
            <label htmlFor={`${uid}-note`} className="mb-1 block font-medium text-slate-700">Why are you releasing this shipment?</label>
            <textarea id={`${uid}-note`} value={note} onChange={(e) => setNote(e.target.value)} required minLength={3} maxLength={500} rows={3}
              className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500" />
          </div>
          {needsOverride && (
            <label className="flex items-start gap-2 text-slate-800">
              <input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} className="mt-0.5" />
              <span>Override: release despite a {label} assessment{mustOverride ? "" : " (only needed if the latest check is not compliant)"}</span>
            </label>
          )}
          <div aria-live="assertive" role="alert">
            {error && <p className="rounded-md border border-red-200 bg-red-50 px-2 py-1.5 text-red-800">{error}</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="submit" disabled={!canSubmit}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 font-medium text-white hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
              {busy && <Spinner />} Confirm release
            </button>
            <button type="button" onClick={close} disabled={busy}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500">
              Cancel
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
