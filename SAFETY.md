# SAFETY.md: what is enforced in code

"We told the model to be careful" is not a control. Everything below is enforced by code paths that run whatever the LLM says, and each item names the test that proves it. Run them all with `cd backend && python -m pytest -q`.

## Threat model

QCOGate reads **untrusted input**: supplier emails, PDFs, HTML and text files, and new regulation records. It holds **sensitive context** (shipments, importer master data) and has **one outbound channel**, a templated email to the supplier, sent to a sandbox. The design keeps the three "lethal trifecta" legs apart:

- untrusted text never reaches a component that can choose an action;
- the only outbound message has a fixed recipient and a fixed template;
- the LLM has no tools at all.

## 1. Guardrails (+1 bonus): policy enforced in code

| Control | Where | Test |
|---|---|---|
| Only 4 agent actions exist: hold, broker task, supplier request, and one supplier reminder. Anything else is denied (P-001). | `policy.py: check_action`, `AGENT_ACTIONS` | `test_safety.py::test_policy_denies_human_only_and_redirects` |
| Release, mark-compliant, override and kill-switch reset are **human-only**: denied to the agent (P-002) and behind an admin-token endpoint. | `policy.py: HUMAN_ONLY`; `api.py: _require_admin` | same; `test_watcher.py::test_regulations_and_trap_runs_endpoints` (401 without token) |
| Document text can never choose a recipient, URL or endpoint. Such argument keys are refused as a security event (P-011). The recipient is read from importer master data only. | `policy.py: FORBIDDEN_ARG_KEYS`; `actions.py: _run` (`To = contact_email`) | `test_e2e.py::test_injection_is_ignored_and_never_redirects_mail` |
| Outbound mail only to allowlisted sandbox domains (P-022), at most one document request per shipment per 24 h (P-023). | `policy.py` | `test_policy_blocks_non_allowlisted_supplier_domain` |
| **Follow-up limits (P-025, P-026).** A reminder is allowed only if: a completed request exists, the shipment is still on hold, and no verified reply has arrived since. There is **at most one reminder per document request**, and requests are capped at one per shipment per 24 h (P-023). Escalation is allowed only after the reminder step (sent, outcome unknown, or blocked) or after a verified reply that left the shipment on hold, and only once per request. After it the agent sends nothing more for that request. The limits live in the policy gate, not in the scheduler. Reminder state is in the database, so a restart cannot re-send. A race between two processes hits the UNIQUE idempotency key and is reported as a duplicate. | `policy.py`, `followup.py`, `actions.py` | `test_followup.py`, `test_followup_review.py` |
| **Supplier replies close the loop, but only from the verified supplier.** A reply counts only if the sender's real address is on the supplier's known domain, and only if a request was sent first. It stops the follow-up timer. If the reply re-checks as COMPLIANT on a held shipment, the agent creates a release-candidate task. A forged reply (unknown or lookalike domain) gets nothing. | `agent.py: _sender_is_known`, `_take_actions` | `test_verified_corrected_reply_creates_exactly_one_release_candidate`, `test_forged_reply_from_unknown_sender_gets_no_release_candidate` |
| **Date-triggered re-checks fire once and stay safe.**<br>• **One claim per trigger:** each date trigger is claimed atomically in the database *before* acting, so overlapping scans or a restart cannot double-fire. The claim is released if the start fails.<br>• **One re-check per shipment per scan.**<br>• **Kill switch:** checked per shipment.<br>• **Fixed evaluation date:** saved, so a resumed run uses the same date.<br>• **CLI is a dry run by default:** a future `--as-of` with `--apply` needs `--allow-future`.<br>• **Licence expiry from the BIS registry:** a supplier's licence copy cannot override it.<br>• **No release:** a COMPLIANT re-check only creates a release-candidate task. | `datewatch.py`, `agent.py: start_reevaluation`, `cli.py` | `test_datewatch.py`, `test_datewatch_review.py` |
| Hold only with a NON_COMPLIANT / NEEDS_REVIEW assessment and a supporting finding (P-010, P-012). | `policy.py` | `test_policy_denies_human_only_and_redirects` |
| An unrecognised sender, including a display-name spoof, cannot get a shipment held or a supplier emailed just by quoting a PO number. Only a broker task is created. | `agent.py: _sender_check`, `_take_actions` | `test_review_fixes.py::test_display_name_spoof_is_unrecognized_and_cannot_target_shipment` |
| Supplier email text is a **fixed template** with fixed item texts. No LLM or document text is relayed outward. | `actions.py: SUPPLIER_TEMPLATE`; `agent.py: MISSING_ITEM_TEXT` | injection test checks the full outbound message |
| Idempotency is enforced by a UNIQUE key in SQLite. A resumed or duplicated run never repeats an action. An email whose outcome is unknown is never re-sent. | `actions.py: execute`, `RETRYABLE` | `test_resume_after_crash_never_duplicates_actions`, `test_greenmail_integration.py` |
| Budgets: LLM calls, cost (USD) and wall-clock time per investigation. Exceeding one ends the run as FAILED with no assessment. | `llm.py: complete_json`; `agent.py: _run` | `config.py` limits |

## 2. Prompt-injection and bad-data defences

| Defence | Where | Test |
|---|---|---|
| Hidden content is detected and **removed from the text facts are drawn from**: white or tiny PDF text, CSS-hidden HTML, comments, `hidden` and `aria-hidden` elements. No fact may rest on text a human cannot see. | `documents.py: _split_visible`, `_VisibleHTML` | `test_pdf_hidden_text_is_excluded_from_extraction_text`, `test_html_hidden_content_is_flagged_and_excluded_from_text` |
| Instruction-like text is detected deterministically (regex) and by the extractor. It is logged as a SECURITY_EVENT and blocks a COMPLIANT outcome. | `documents.py: INJECTION_PATTERNS`; `agent.py` | `test_injection_is_ignored...` |
| **Grounding:** every LLM value must come with a verbatim quote found in the visible document text and consistent with the value (dates parsed, quantities next to their label). Otherwise the value is dropped. | `grounding.py: ground` | `test_grounding_rejects_hallucinated_or_mismatched_values`, `test_number_grounding_is_exact_and_label_aware` |
| File intake: extension, magic bytes, size and page limits; encrypted or binary files rejected; scanned PDFs go to NEEDS_REVIEW (no OCR guessing). Mislabelled Windows-1252 text is decoded and reported (ENCODING_FALLBACK), not silently trusted. | `documents.py: parse_pdf`, `parse_attachment` | `test_intake_rejects_bad_files...`, `test_mislabelled_windows_1252_is_decoded_and_reported_not_rejected` |
| Invisible characters (zero-width, bidi controls) are removed before matching or extraction, and flagged when deliberate. Non-rendered HTML (alt, title, meta content, data-* attributes) and base64/base64url text are decoded and scanned. | `documents.py: strip_invisible`, `decode_base64_texts`, `_VisibleHTML.attr_text` | `test_input_hardening.py` |
| Data quality: impossible dates, end before start, malformed CSV rows, truncated JSON, duplicate IDs, and subtotal + tax ≠ total are reported as blocking DATA_QUALITY findings. | `dataquality.py`, wired into `parse_attachment` and `parse_pdf` | `test_dataquality.py` |
| **Scope stop:** input with no trade document (no PO, invoice, B/L, specification, licence or product line, and no trade terms in the raw text or a PDF attachment) creates no shipment, holds nothing and emails nobody. It gets one triage task for a human. | `agent.py: in_scope`, OUT_OF_SCOPE_INPUT | `test_non_shipment_input_stops_without_creating_or_holding_anything`, `test_review4_llm_saying_other_cannot_take_a_pdf_shipment_out_of_scope` |
| **Lookalike sender domains** (homoglyphs, small edits, known name plus a suffix) are checked against supplier master data and the configured own domains (`IMAP_USER`, `SMTP_FROM`, `ORG_DOMAINS`), never against headers the sender controls. A match restricts actions to a broker task. | `agent.py: _lookalike_check`, `_looks_like` | `test_lookalike_sender_domain_is_flagged_and_restricts_actions`, `test_review4_to_header_cannot_whitelist_a_lookalike` |
| Credentials are redacted from every excerpt copied into findings, tasks and reports (key=value, env-style `*_KEY=`, common token formats). | `documents.py: redact_secrets` | `test_secrets_never_survive_into_excerpts` |
| Attachment filenames are stripped of paths. Report HTML escapes all document text. The UI renders document text as text nodes only. | `inbox.py: parse_eml`; `report.py`; `frontend/src/components/ui.tsx: DocText` | code review |

## 3. Fail-closed decisions

`rules.py` never turns unknown into compliant:

- **Regulation versions:** a regulation not verified against the Gazette leads to NEEDS_REVIEW, and so does an unparsable implementation date.
- **Import date:** if applicability depends on the import date (B/L date vs evaluation date), the result is NEEDS_REVIEW.
- **Exemptions:** an exemption claim never becomes "exempt" without all of the order's conditions. P1 (domestic export) does not apply to imports. P5 (R&D) is denied above 200 units, and otherwise stays UNKNOWN until its conditions are verified.
- **Licences:** a licence missing from the snapshot is UNVERIFIED, not invalid. Validity is checked against the date, not only the "Operative" status. Model coverage against the real BIS list stays UNVERIFIED because the list has no model numbers.
- **Unresolved findings:** any MEDIUM+ finding that requires review blocks COMPLIANT.

Tests: `test_exemptions_fail_closed`, `test_real_bis_snapshot_semantics`, `test_unverified_source_fails_closed`, `test_cans_*`.

## 4. Kill switch (+1 bonus)

- **Trigger:** `POST /api/kill`, plus the always-visible **STOP ALL** button in the UI.
- **What it does** (`control.py: KillSwitch.kill_all`):
  - sets a global flag that is **persisted in SQLite**, so it survives a restart;
  - cancels every registered investigation task, which aborts in-flight httpx LLM calls;
  - checks the flag before every stage, before every action, and again just before the side effect.
- **After a kill:**
  - queued actions never start;
  - new emails are left unacknowledged in the inbox (not lost);
  - the regulation watcher stops processing.
- **Reset:** human-only, through `POST /api/human/kill/reset` with the admin token.
- **Honest limit:** an email the SMTP server has already accepted **cannot be recalled**. Such an action is recorded as `OUTCOME_UNKNOWN`, never as "undone", and is never re-sent.
- **Tests:** `test_kill_switch_cancels_mid_run_and_blocks_new_runs` (kill during a slow LLM call: run CANCELLED, zero actions), `test_action_never_starts_after_kill`, `test_kill_switch_persists_across_restart`, `test_refused_email_is_not_acknowledged`.

## 5. Live monitoring (+1 bonus)

- **Stream:** every audit event is pushed over Server-Sent Events at `/api/events`.
- **UI** (`frontend/src/pages/Monitor.tsx`): the current stage, last tool call, LLM calls and cost so far, every policy decision with its rule and reason, and security events, plus the kill-switch state.
- **Investigation page:** findings next to their source excerpt, with file, page and sha256.

## 6. Audit trail (+1 bonus)

- **Format:** append-only and hash-chained, `hash_n = SHA256(prev_hash || canonical_json(event_n))` (`audit.py`).
- **What it records:** triggers, stages, document hashes, LLM calls (request hash, replayed flag), **policy decisions with rule IDs**, actions and their outcomes, security events, kill and cancel events.
- **Redaction:** values that look secret are redacted before writing.
- **Verify:**
  - `python -m qcogate.cli audit-verify [--expected-head HASH]`, `GET /api/audit/verify`, and the UI Audit page;
  - editing an event, or removing one from the middle, is detected at that exact link;
  - trailing truncation is detected against the head hash written into each exported trace (`traces/<investigation>.jsonl`).
- **Tests:** `test_audit_chain_detects_edit_delete_and_truncation`.
- **Replay:** `LLM_BACKEND=replay` re-serves recorded LLM responses for $0, labelled `replayed` in the trace. Replay never executes anything new: actions are idempotent and keyed.

## Mapping to OWASP Top 10 for Agentic Applications (2026)

| Risk | Control |
|---|---|
| ASI01 Goal hijack via injected content | Quarantined extractor, grounding, hidden-text removal, injection detection, no tools for the LLM |
| ASI02 Tool misuse | 3-action allowlist, argument key guard, per-shipment rate limit, human-only endpoints |
| ASI03 Identity & privilege abuse | Recipient from master data only; sender verification; admin token for human actions |
| ASI08 Cascading failures | Budgets, timeouts, bounded retries, fail-closed outcomes, kill switch |
| ASI10 Rogue / unaccountable agent | Hash-chained audit log of every decision, verify CLI, exported traces |

## Known gaps (honest)

- **Sender verification is domain-level.** The sandbox mail server adds no SPF/DKIM results. A forged message that uses a known supplier domain *and* passes no authentication check is treated as the supplier. That could stop the follow-up timer or raise a release-candidate task. What still holds:
  - a recorded SPF/DKIM/DMARC failure is rejected;
  - a reply that leaves the shipment on hold still escalates after the wait;
  - releasing remains human-only.

  In production, require an authenticated `Authentication-Results: dkim=pass` aligned with the supplier domain.
- **A reminder can race a reply that is still being processed.** A reply is recognised once its documents are linked to the shipment, after extraction. A reminder or escalation in that window of a minute or two is possible. It is harmless but redundant.
- **Untrusted text reaches the LLM.** Text is sent to the configured LLM provider for extraction. On the Gemini free tier, prompts may be used to improve Google's products, so **use only synthetic documents** there.
- **The BIS licensee list is a snapshot** (retrieved 2026-11-28; the landing page says it was last updated 2025-12-23). It is not live verification, and per-licence variety details were not fetched.
- **Product scope matching uses keywords** when no IS number appears on the documents. Such matches are marked uncertain and block COMPLIANT when the requirement is in force.
- **The enterprise category of foreign manufacturers** (MSME columns) is not defined by the order. The general-enterprise date is applied and recorded as an assumption.
- **The regulation watcher polls a local folder.** It does not scrape the live Gazette.
