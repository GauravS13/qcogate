import type {
  AuditEvent, AuditVerify, BrokerTask, Health, InvestigationDetail, InvestigationSummary, QcoRecord, Shipment, ShipmentJourney, TrapRun,
} from "./types";

/** Everything a page can ask for. Two implementations: live (FastAPI) and mock (built-in data). */
export interface DataSource {
  readonly kind: "live" | "mock";
  health(): Promise<Health>;
  investigations(): Promise<InvestigationSummary[]>;
  investigation(id: string): Promise<InvestigationDetail>;
  pageText(documentId: string, pageNo: number): Promise<string>;
  shipments(): Promise<Shipment[]>;
  shipmentJourney(id: string): Promise<ShipmentJourney>;
  brokerTasks(): Promise<BrokerTask[]>;
  auditVerify(): Promise<AuditVerify>;
  regulations(): Promise<QcoRecord[]>;
  trapRuns(): Promise<TrapRun[]>;
  kill(reason: string): Promise<{ engaged: boolean; cancelled_runs: string[] }>;
  cancel(investigationId: string): Promise<{ cancelled: boolean }>;
  /** Live event stream (SSE). Returns an unsubscribe function. */
  subscribe(onEvent: (e: AuditEvent) => void, investigationId?: string): () => void;
}
