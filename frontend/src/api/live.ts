import type { DataSource } from "./source";
import type {
  ActionRow, AuditEvent, BrokerTask, Health, InvestigationDetail, QcoRecord, TrapRun,
} from "./types";

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return (await r.json()) as T;
}

async function post<T>(path: string): Promise<T> {
  const r = await fetch(path, { method: "POST" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return (await r.json()) as T;
}

function parseJson<T>(v: unknown, fallback: T): T {
  if (typeof v !== "string") return (v as T) ?? fallback;
  try {
    return JSON.parse(v) as T;
  } catch {
    return fallback;
  }
}

function normaliseEvent(e: AuditEvent): AuditEvent {
  return { ...e, data: parseJson(e.data, {}) };
}

/** The backend stores some columns as JSON strings. Parse them here, so pages only ever see objects. */
function normaliseDetail(raw: InvestigationDetail): InvestigationDetail {
  return {
    ...raw,
    result: parseJson(raw.result, null),
    documents: raw.documents ?? [],
    actions: (raw.actions ?? []).map((a: ActionRow) => ({
      ...a,
      payload: parseJson(a.payload, {}),
      result: parseJson(a.result, null),
    })),
    events: (raw.events ?? []).map(normaliseEvent),
  };
}

export const liveSource: DataSource = {
  kind: "live",
  // An older backend omits `llm`; a malformed one is treated the same way (the UI shows "LLM status unknown").
  health: async () => {
    const raw = await get<Health>("/api/health");
    const llm = parseJson<Health["llm"]>(raw.llm, null);
    return { ...raw, llm: llm && Array.isArray(llm.chain) && Array.isArray(llm.models) ? llm : null };
  },
  investigations: () => get("/api/investigations"),
  investigation: async (id) => normaliseDetail(await get(`/api/investigations/${encodeURIComponent(id)}`)),
  pageText: async (docId, pageNo) =>
    (await get<{ text: string }>(`/api/documents/${encodeURIComponent(docId)}/pages/${pageNo}`)).text,
  shipments: () => get("/api/shipments"),
  shipmentJourney: (id) => get(`/api/shipments/${encodeURIComponent(id)}/journey`),
  brokerTasks: async () =>
    (await get<BrokerTask[]>("/api/broker-tasks")).map((t) => ({ ...t, body: parseJson(t.body, {}) })),
  auditVerify: () => get("/api/audit/verify"),
  regulations: () => get<QcoRecord[]>("/api/regulations"),
  trapRuns: () => get<TrapRun[]>("/api/trap-runs"),
  kill: (reason) => post(`/api/kill?reason=${encodeURIComponent(reason)}`),
  cancel: (id) => post(`/api/investigations/${encodeURIComponent(id)}/cancel`),
  subscribe(onEvent, investigationId) {
    const url = "/api/events" + (investigationId ? `?investigation_id=${encodeURIComponent(investigationId)}` : "");
    const es = new EventSource(url);
    es.onmessage = (m) => {
      try {
        onEvent(normaliseEvent(JSON.parse(m.data) as AuditEvent));
      } catch {
        /* ignore malformed frames */
      }
    };
    return () => es.close();
  },
};
