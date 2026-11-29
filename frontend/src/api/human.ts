export interface ReleaseArgs {
  token: string;
  note: string;
  override: boolean;
}

export class ReleaseError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

const live = import.meta.env.VITE_DATA_SOURCE === "live";
/** True when calls go to the real backend; false in mock/demo-data mode (nothing is really released). */
export const isLiveRelease = live;

/** Human-only release. The token is passed per call and never stored. */
export async function releaseShipment(shipmentId: string, { token, note, override }: ReleaseArgs): Promise<{ released: string }> {
  if (!live) {
    await new Promise((r) => setTimeout(r, 600));
    if (!token.trim()) throw new ReleaseError(401, "admin token required");
    return { released: shipmentId };
  }
  // The reason goes in the JSON body, never in the URL (URLs end up in access logs and browser history).
  const r = await fetch(`/api/human/shipments/${encodeURIComponent(shipmentId)}/release`, {
    method: "POST",
    headers: { "X-Admin-Token": token, Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ note, override }),
  });
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* keep statusText */ }
    throw new ReleaseError(r.status, msg || "request failed");
  }
  return (await r.json()) as { released: string };
}
