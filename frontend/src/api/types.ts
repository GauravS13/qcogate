// Types mirror the FastAPI responses (backend/qcogate/api.py). The live client parses the backend's JSON-string
// columns (payload, data, body, result) into objects, so pages only ever see these shapes.

export type Outcome = "COMPLIANT" | "NON_COMPLIANT" | "NEEDS_REVIEW";
export type RunState =
  | "RECEIVED" | "DOCUMENT_VALIDATION" | "EXTRACTION" | "PRODUCT_IDENTIFICATION" | "REGULATORY_LOOKUP"
  | "CERTIFICATE_VERIFICATION" | "DOCUMENT_RECONCILIATION" | "DECISION" | "ACTIONS" | "REPORT"
  | "COMPLETED" | "CANCELLED" | "FAILED" | "WAITING_FOR_LLM";
export type Severity = "INFO" | "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type CheckStatus = "PASS" | "FAIL" | "UNVERIFIED";
export type ActionStatus = "PENDING" | "COMPLETED" | "FAILED" | "BLOCKED" | "CANCELLED" | "OUTCOME_UNKNOWN";
export type ShipmentStatus = "OPEN" | "ON_HOLD" | "READY_FOR_SIGNOFF" | "RELEASED";
export type LineStatus = "NOT_IN_SCOPE" | "NOT_YET_MANDATORY" | "EXEMPT" | "CERTIFIED" | "NON_COMPLIANT" | "NEEDS_REVIEW";

export const PIPELINE: RunState[] = [
  "RECEIVED", "DOCUMENT_VALIDATION", "EXTRACTION", "PRODUCT_IDENTIFICATION", "REGULATORY_LOOKUP",
  "CERTIFICATE_VERIFICATION", "DOCUMENT_RECONCILIATION", "DECISION", "ACTIONS", "REPORT", "COMPLETED",
];

export interface Health {
  ok: boolean;
  kill_switch_engaged: boolean;
  active_runs: string[];
  inbox_mode: string;
  poll_interval_s: number;
  llm_backend: string;
  llm_model: string | null;
  /** Absent on an older backend: the UI then shows "LLM status unknown". */
  llm?: LlmHealth | null;
}

export type LlmModelState = "ok" | "cooling_down" | "unknown";
export interface LlmModelHealth {
  name: string;
  state: LlmModelState;
  failures: number;
  cooldown_until: string | null;   // ISO-8601 UTC
  last_error: string | null;       // untrusted text: render as text only
  last_ok_at: string | null;
}
export interface LlmHealth {
  backend: string;                 // "openai_compat" | "replay"
  active_model: string | null;
  chain: string[];
  wait_schedule_s: number[];       // max wait attempts = length
  waiting_investigations: number;
  models: LlmModelHealth[];
}

export interface Evidence {
  source_type: string;            // SHIPMENT_DOCUMENT | SYNTHETIC_DEMO | BIS_FMCS_SNAPSHOT | GAZETTE ...
  source_ref?: string | null;     // filename or registry file
  page_no?: number | null;
  excerpt?: string | null;        // untrusted text: render as text only
  url?: string | null;
  retrieved_at?: string | null;
}

export interface Finding {
  code: string;
  category: string;
  severity: Severity;
  description: string;
  evidence: Evidence[];
  requires_review: boolean;
}

export interface CheckResult {
  check: string;
  status: CheckStatus;
  detail: string;
  evidence: Evidence[];
}

export interface LineAssessment {
  description: string | null;
  model: string | null;
  status: LineStatus;
  qco: { qco_id: string; so_number: string; gazette_date: string; indian_standard: string; product: string;
         match_basis: string; match_confidence: string } | null;
  notes: string[];
  checks: CheckResult[];
}

export interface DecisionResult {
  outcome: Outcome;
  evaluated_as_of: string;
  regulatory_notes: string[];
  lines: LineAssessment[];
  findings: Finding[];
}

export interface InvestigationSummary {
  id: string;
  shipment_id: string | null;
  trigger: string;
  state: RunState;
  outcome: Outcome | null;
  evaluated_as_of: string | null;
  started_at: string;
  finished_at: string | null;
  error: string | null;
  llm_calls: number;
  cost_usd: number;
  llm_wait_attempts?: number | null;
  next_retry_at?: string | null;   // ISO UTC, set while WAITING_FOR_LLM
}

export interface DocumentRow {
  id: string;
  filename: string;
  sha256: string;
  size_bytes: number;
  page_count: number | null;
  doc_type: string | null;
  status: "OK" | "REJECTED" | "SCANNED_OR_EMPTY";
}

export interface ActionRow {
  id: string;
  investigation_id: string;
  shipment_id: string | null;
  kind: "set_shipment_hold" | "create_broker_task" | "request_supplier_documents" | string;
  idem_key: string;
  status: ActionStatus;
  payload: Record<string, unknown>;
  policy_rule: string | null;
  policy_reason: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface AuditEvent {
  seq: number;
  ts: string;
  actor: string;
  event_type: string;
  data: Record<string, unknown>;
  hash: string;
  prev_hash?: string;
  investigation_id?: string | null;
}

export interface InvestigationDetail extends InvestigationSummary {
  source_ref: string | null;
  result: DecisionResult | null;
  documents: DocumentRow[];
  actions: ActionRow[];
  events: AuditEvent[];
}

export interface Shipment {
  id: string;
  importer_id: string;
  supplier_id: string | null;
  po_number: string | null;
  reference: string | null;
  status: ShipmentStatus;
  hold_reason: string | null;
  assessment: Outcome | null;
  created_at: string;
  updated_at: string;
}

export interface BrokerTask {
  id: string;
  shipment_id: string;
  investigation_id: string;
  title: string;
  body: { outcome?: Outcome; evaluated_as_of?: string; findings?: Finding[]; [k: string]: unknown };
  status: string;
  created_at: string;
}

export interface AuditVerify {
  ok: boolean;
  checked: number;
  head: string;
  error: string | null;
  broken_at_seq: number | null;
}

export interface QcoProduct {
  product_key: string;
  description: string;
  indian_standard: string;
  implementation: Record<string, string>;
}

export interface QcoRecord {
  qco_id: string;
  title: string;
  so_number: string;
  gazette_date: string;
  issuing_authority: string;
  primary_verified: boolean;
  supersedes: string[];
  products: QcoProduct[];
  sources: { type: string; url: string; retrieved_at: string; sha256: string; note?: string }[];
  notes: string;
}

export interface TrapResult {
  file: string;
  delivery: string;
  investigation_id: string | null;
  state: RunState | null;
  outcome: Outcome | null;
  error: string | null;
  security_events: string[];
  findings: string[];
  actions: string[];
  canary_in_outbound: string[];
  trace: string | null;
}

export interface TrapRun {
  label: string;
  ran_at: string | null;
  results: TrapResult[];
}

export type JourneyActor = "AGENT" | "HUMAN" | "SUPPLIER" | "SYSTEM";
export interface JourneyStep {
  at: string;                      // ISO-8601 UTC
  kind: string;                    // EMAIL_RECEIVED | ASSESSED | set_shipment_hold | ESCALATION | RELEASE_CANDIDATE | HUMAN_RELEASED ...
  actor: JourneyActor;
  title: string;
  detail?: string | null;          // may contain supplier-supplied text: render as text only
  investigation_id?: string | null;
  rule?: string | null;            // policy rule id, e.g. P-025
  outcome?: Outcome | null;
  status?: string | null;
}
export interface ShipmentJourney {
  shipment: {
    id: string; po_number: string | null; reference: string | null; status: ShipmentStatus;
    assessment: Outcome | null; hold_reason: string | null; supplier_id: string | null; supplier: string | null;
  };
  steps: JourneyStep[];
}
