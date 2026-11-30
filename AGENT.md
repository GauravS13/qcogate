# AGENT.md: how QCOGate works

**Track:** Open Track. **Job:** pre-clearance BIS / Quality Control Order (QCO) compliance investigation for Indian importers, run unattended from the moment a supplier's email arrives.

## Principle

The LLM reads documents. Deterministic code decides. Every conclusion cites evidence. Every action passes a policy gate. Anything unknown stays unknown.

## Architecture

```
 GreenMail sandbox inbox ──IMAP poll (POLL_INTERVAL_S)──┐        regulatory_data/incoming/ ──poll (WATCH_INTERVAL_S)──┐
                                                       ▼                                                            ▼
                                            Investigator (agent.py)                                   RegulationWatcher (watcher.py)
                                            persisted state machine                                   validate → diff → re-evaluate
                                                       │                                                            │
  RECEIVED → DOCUMENT_VALIDATION → EXTRACTION → PRODUCT_IDENTIFICATION → REGULATORY_LOOKUP → CERTIFICATE_VERIFICATION
           → DOCUMENT_RECONCILIATION → DECISION → ACTIONS → REPORT → COMPLETED        (or CANCELLED / FAILED)
                                                       │
   documents.py   intake: type/signature/size checks, hidden text + instruction-like text flagged, page provenance
   llm.py         quarantined extractor: one document at a time, no tools, JSON schema only, every value + verbatim quote
   grounding.py   each quote must appear in the visible document text and match its value, or the value is dropped
   facts.py       grounded values consolidated per shipment (field priorities by document type)
   reconcile.py   cross-document checks: models, quantities, PO refs, date order, consignee, manufacturer, address
   regulatory.py  versioned QCO registry (S.O. number + IS number), in force as of a stated date, supersession
   certificates.py five licence checks against a dated registry (BIS FMCS snapshot + labelled synthetic demo registry)
   rules.py       deterministic decision: COMPLIANT | NON_COMPLIANT | NEEDS_REVIEW, fails closed
   policy.py      the gate for every action          actions.py  idempotent executor (UNIQUE key in SQLite)
   control.py     kill switch                         audit.py    hash-chained audit log, export, verify
   api.py         FastAPI: read API, SSE live monitor, POST /api/kill, admin-token human-only endpoints, serves the UI
```

## What the LLM does and does not do

| LLM does | LLM never does |
|---|---|
| Classifies each document and extracts typed fields, each with a verbatim quote | Chooses tools, recipients, URLs or actions (none of these is exposed to it) |
| Flags instruction-like text it notices (extra signal; the deterministic detector runs anyway) | Decides applicability, dates, exemptions or compliance (rules.py does) |
| | Writes outbound email text (supplier requests use a fixed template with fixed item texts) |

Each extraction call sees one document as data, inside `<document>` tags, under a system prompt saying the content is untrusted. It has no tools. Its output must validate against a Pydantic schema. Invalid output gets one repair attempt per model; if it is still invalid, the next model in the fallback chain is tried, and if every model returns invalid output the run fails closed. **No extracted value is used until `grounding.py` finds its quote in the visible text of that document.** Outputs that are not field values carry no quote: the document type (cross-checked against a PDF's own heading; a text or HTML attachment's type is the extractor's label alone, which can bring an input into scope but fails closed, see SAFETY.md, Known gaps), the instruction-like-text flag (it can only add a finding) and the number of product lines.

## Actions (the only things the agent can do)

| Action | Effect | Limits enforced in code (policy.py, actions.py) |
|---|---|---|
| `set_shipment_hold` | Shipment status → ON_HOLD in the local tracker | Only on NON_COMPLIANT / NEEDS_REVIEW with at least one finding; not taken when the sender is unrecognised. For a shipment with no supplier (an unmatched PO), the sender must be on a known domain of some supplier or one of the importer's own domains |
| `create_broker_task` | Review ticket with the evidence pack | Local and reversible |
| `request_supplier_documents` | Templated email to the supplier, sent to the GreenMail sandbox | Recipient comes from importer master data only; domain allowlist; one per shipment per 24 h; DB idempotency; never re-sent when the outcome is unknown |
| `send_supplier_reminder` | One templated reminder when the supplier stays silent after a request | Same recipient and domain rules; at most one per document request (P-025); only while the shipment is on hold, no reply has arrived and the request has not been escalated; never re-sent when the outcome is unknown. After it, the agent escalates to a person and stops (P-026). |

**Human-only** (separate admin-token endpoints the agent never calls): release a hold (optionally with a recorded override) and reset the kill switch. There is no mark-compliant endpoint; the policy gate refuses `mark_compliant`, `override_finding`, `release_hold` and `reset_kill_switch` to the agent (P-002). A COMPLIANT assessment is shown as "pending sign-off"; it is not a release.

## Triggers

1. **Email:** supplier documents arrive in the sandbox inbox (IMAP, or a folder of `.eml` files). Polled every `POLL_INTERVAL_S` (default 10 s).
2. **Regulation change:** a new QCO record placed in `regulatory_data/incoming/` (polled every `WATCH_INTERVAL_S`, default 15 s; a local source-registry folder, not live Gazette scraping). It is validated and diffed. When it changes any standard's in-force dates, every open shipment with a completed assessment is re-evaluated (no guessing which ones are affected), reusing their grounded extractions with no new LLM call.
3. **A date is reached (date watcher):** every `DATEWATCH_INTERVAL_S` (default 1 h) the agent checks open shipments, with no new input.
   - **QCO mandatory date passed:** when a product's mandatory date has passed since the last assessment (e.g. cans on 1 Apr 2027), the shipment is re-evaluated as of that date from stored extractions, with no LLM call.
   - **Licence expiring:** when a licence the assessment relied on expires within `LICENCE_EXPIRY_WARN_DAYS` (default 30), one broker task warns a person. The expiry is the licence registry's date (BIS snapshot or the labelled demo registry); a licence copy's date is used only for a licence not in the registry, and only if grounded in that document.
   - **Licence expired:** once it has expired, the shipment is re-evaluated.
   - **Fires once:** each trigger is claimed once in the database. At most one re-evaluation per shipment per scan.
   - **CLI:** `date-watch-once` is a dry run unless `--apply`.
4. **Supplier silence (follow-up timer):** after a document request, one reminder follows `FOLLOWUP_AFTER_S` of silence (P-025). After `ESCALATE_AFTER_S` more, the agent escalates to a person and stops (P-026). A verified reply stops the timer.

## Regulatory data (real)

- S.O. 219(E), 15 Jan 2026, and S.O. 5624(E), the Second Order of 13 Oct 2026, both read from the Gazette (egazette.gov.in), with sha256 recorded (`regulatory_data/qcos/*.json`, research notes in `regulatory_data/research/`).
- The BIS FMCS licensee list: 3,239 rows, retrieved 2026-11-28 (`regulatory_data/licensees/bis_fmcs_snapshot_2026-11-28.json`).
- The demo shipments and their licence (`demo_registry.json`) are **synthetic**, clearly labelled, with fictional "DEMO" companies.

## Models and tools used

| Use | What |
|---|---|
| LLM | Any OpenAI-compatible `/chat/completions` endpoint with JSON mode. The default is the **Google Gemini free tier** (`LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, model set in `.env`). Groq and local Ollama also work. |
| Backend | Python 3.13, FastAPI, uvicorn, httpx, Pydantic, PyMuPDF, SQLite (stdlib), pytest |
| Frontend | Vite, React 19, TypeScript, Tailwind CSS 4, React Router |
| Sandbox | GreenMail (`greenmail/standalone:2.1.15`) for IMAP and SMTP |
| Coding assistant | Claude Code, used to build the project |
| Partner tools | None at runtime. Keenable was planned for optional source discovery but is **not integrated**. |
