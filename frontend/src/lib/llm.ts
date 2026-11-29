import type { AuditEvent, LlmHealth } from "../api";

export type ChipTone = "slate" | "amber" | "red";

/** Local HH:MM for an ISO time. */
export const hhmm = (iso: string | null | undefined): string => {
  if (!iso) return "-";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "-" : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
};

export interface LlmChipStatus { label: string; tone: ChipTone }

/** One place decides what the header chip says, so the chip and the Overview card never disagree. */
export function llmChipStatus(llm: LlmHealth | null | undefined): LlmChipStatus {
  if (!llm || !Array.isArray(llm.models) || !Array.isArray(llm.chain)) return { label: "LLM status unknown", tone: "slate" };
  if (llm.backend === "replay") return { label: "Replay mode", tone: "slate" };
  const primary = llm.models.find((m) => m.name === llm.chain[0]);
  const cooling = llm.models.filter((m) => m.state === "cooling_down");
  if (llm.models.length > 0 && cooling.length === llm.models.length) {
    const times = cooling.map((m) => m.cooldown_until).filter((t): t is string => !!t).sort();
    return { label: `LLM unavailable · retry ${hhmm(times[0])}`, tone: "red" };
  }
  if (primary?.state === "cooling_down" && llm.models.some((m) => m.state === "ok")) return { label: "Primary paused", tone: "amber" };
  if (llm.active_model && llm.active_model !== llm.chain[0]) return { label: `Fallback · ${llm.active_model}`, tone: "amber" };
  return { label: `LLM ok · ${llm.active_model ?? llm.chain[0] ?? "n/a"}`, tone: "slate" };
}

export const maxAttempts = (llm: LlmHealth | null | undefined): number | null =>
  llm?.wait_schedule_s?.length ? llm.wait_schedule_s.length : null;

const str = (v: unknown) => (v == null ? "" : String(v));

/** Friendly one-line label and accent for the LLM fallback events. Null for any other event type. */
export function llmEventLabel(e: AuditEvent): { text: string; tone: "amber" | "red" | "sky" | "slate" } | null {
  const d = e.data as Record<string, unknown>;
  switch (e.event_type) {
    case "LLM_FALLBACK": return { text: `Switched model: ${str(d.from)} → ${str(d.to)} (${str(d.reason)})`, tone: "amber" };
    case "LLM_MODEL_COOLDOWN": return { text: `Model ${str(d.model)} paused until ${hhmm(str(d.until))} (${str(d.failures)} failures)`, tone: "amber" };
    case "LLM_RETRY": return { text: `Retrying model ${str(d.model)} in ${str(d.wait_s)}s (${str(d.reason)})`, tone: "sky" };
    case "LLM_UNAVAILABLE": return { text: `All models busy${Array.isArray(d.models) ? ` (${(d.models as unknown[]).join(", ")})` : ""}: retry after ${str(d.retry_after_s)}s`, tone: "red" };
    case "WAITING_FOR_LLM": return { text: `All models busy: retrying at ${hhmm(str(d.retry_at))} (attempt ${str(d.attempt)}/${str(d.max_attempts)})`, tone: "amber" };
    case "LLM_RETRY_RESUMED": return { text: `Resumed after waiting (attempt ${str(d.attempt)})`, tone: "sky" };
    case "LLM_GAVE_UP": return { text: `Gave up after ${str(d.attempts)} attempts: sent to a person`, tone: "red" };
    // supplier follow-up loop
    case "FOLLOWUP_DUE": return { text: `Supplier silent for ${Math.round(Number(d.waited_s) || 0)}s: one reminder is due (${str(d.rule)})`, tone: "amber" };
    case "SUPPLIER_REPLY_RECEIVED": return { text: `Reply from the verified supplier: follow-up timer stopped, re-assessing`, tone: "sky" };
    case "FOLLOWUP_STOPPED": return { text: `Stopped: ${str(d.reason)}. A person takes it from here.`, tone: "red" };
    // date watcher
    case "DATE_TRIGGER": return { text: d.action === "broker_task_created"
        ? `Licence ${str(d.licence)} expires on ${str(d.date)}: a person was warned`
        : `Date reached (${str(d.kind).replace(/_/g, " ")}, ${str(d.date)}): re-checking from stored documents, no LLM call`,
      tone: "amber" };
    case "LICENCE_EXPIRY_UNKNOWN": return { text: `Licence ${str(d.licence)}: no readable expiry date, so it cannot be watched`, tone: "amber" };
    default: return null;
  }
}

/** Latest "Extracting <file> with <model>…" hint from the newest LLM_EXTRACTION / LLM_FALLBACK event (list is any order). */
export function extractionHint(events: AuditEvent[]): string | null {
  const rel = events.filter((e) => e.event_type === "LLM_EXTRACTION" || e.event_type === "LLM_FALLBACK")
    .sort((a, b) => a.seq - b.seq);
  const last = rel[rel.length - 1];
  if (!last) return null;
  const d = last.data as Record<string, unknown>;
  const lastExt = [...rel].reverse().find((e) => e.event_type === "LLM_EXTRACTION");
  const file = lastExt ? str((lastExt.data as Record<string, unknown>).file) : "";
  const model = last.event_type === "LLM_FALLBACK" ? str(d.to) : str(d.model);
  if (!file && !model) return null;
  return `Extracting ${file || "documents"}${model ? ` with ${model}` : ""}…`;
}
