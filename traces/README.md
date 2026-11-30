# traces/: what is in this folder

| Path | What it is |
|---|---|
| [`final-code-walkaway-replay/`](final-code-walkaway-replay/) | The walk-away demo on the final code of 30 Nov 2026, in replay mode, start to finish (section below) |
| [`final-code-walkaway-live/`](final-code-walkaway-live/) | The same demo with the live Gemini model: the run shown in the demo video (section below) |
| `INV-*.jsonl` (this folder) | Nine early demo runs from 28 Nov 2026, kept as history (index below) |
| `llm/recordings.jsonl` | Recorded live model responses (document extractions, plus `llm-check` pings). `LLM_BACKEND=replay` re-serves the extractions by request hash. |
| [`../tests/trap-pack/traces/`](../tests/trap-pack/traces/) | The Trap Pack traces, one folder per run (index: [`../tests/trap-pack/RESULTS.md`](../tests/trap-pack/RESULTS.md)) |

## `final-code-walkaway-replay/`: the walk-away demo on the final code

One unattended run of `python -m qcogate.cli demo --walkaway` on 30 Nov 2026, 07:57:30-07:58:21 UTC, on the final code of that day:

- **No Docker:** `INBOX_MODE=folder` (the server, `python -m qcogate.cli serve`, read the emails the demo command wrote into its inbox folder) and folder mail transport (`"transport": "folder"` in each sent action).
- **Timers:** `FOLLOWUP_AFTER_S=20`, `ESCALATE_AFTER_S=20`, `FOLLOWUP_SCAN_SECONDS=5`.
- **Replay mode:** the model responses are recorded real Gemini responses. Every `LLM_EXTRACTION` event says `"replayed": true` with `calls_so_far` 0. Everything else ran live: inbox, validation, grounding, rules, policy gate, actions, follow-up loop and audit trail.

| File | What it shows |
|---|---|
| `INV-bc804aebf6df.jsonl` | The supplier's email for PO-2026-1142 (5 PDFs) at 07:57:30: validation of the 5 PDFs and the email body, 6 replayed extractions, decision NON_COMPLIANT (`CERT_FACILITY_MATCH_FAILED`), then a hold (P-010), a broker task (P-030) and a document request to the contact on file (P-020). The follow-up events are recorded under this investigation too, so they are in this file: the reminder at 07:57:50 (`FOLLOWUP_DUE` after 20 s, P-025), the escalation task at 07:58:10 (P-026) and `FOLLOWUP_STOPPED` ("supplier silent after request and one reminder"). |
| `INV-2118f1383165.jsonl` | The corrected reply at 07:58:20 ("RE: Documents required for PO-2026-1142 (corrected)"): 6 replayed extractions, `SUPPLIER_REPLY_RECEIVED` (follow-up timer stopped), decision COMPLIANT at 07:58:21, and one broker task (P-030), the release-candidate task. No hold change and no email. |
| `demo-walkaway-output.txt` | What the command printed, with seconds since it started: the trigger at +0 s, the NON_COMPLIANT hold at +2 s, the reminder at +21 s, the escalation at +41 s and the release-candidate task at +53 s. |

The two files hold audit events seq 4-46 and 47-80 with no gap; each ends with a `TRACE_HEAD` line equal to the hash of its last event. The live-Gemini run from the demo video is in [`final-code-walkaway-live/`](final-code-walkaway-live/) (next section).

## `final-code-walkaway-live/`: the demo-video run, live Gemini

The run shown in the demo video: one unattended run of `python -m qcogate.cli demo --walkaway` on 30 Nov 2026, 09:45:40-09:47:28 UTC, on the final code, with the same setup as above (no Docker, folder inbox and folder mail transport, timers 20/20/5) but with a **live model**: every `LLM_EXTRACTION` event says `"model": "gemini-3.1-flash-lite"` and `"replayed": false` (Gemini free tier, 12 calls, no retries).

| File | What it shows |
|---|---|
| `INV-0eeea7974de4.jsonl` | The supplier's email for PO-2026-1142 (5 PDFs), picked up at 09:45:54: validation of the 5 PDFs and the email body, 6 live extractions (09:46:01-09:46:23), decision NON_COMPLIANT at 09:46:24 (`CERT_FACILITY_MATCH_FAILED`), then a hold (P-010), a broker task (P-030) and a document request to the contact on file (P-020). Then the reminder at 09:46:44 (`FOLLOWUP_DUE` after 20 s, P-025), the escalation task at 09:47:04 (P-026) and `FOLLOWUP_STOPPED` ("supplier silent after request and one reminder", 2 emails sent). |
| `INV-231e090ccbf9.jsonl` | The corrected reply, picked up at 09:47:08 ("RE: Documents required for PO-2026-1142 (corrected)"): 6 live extractions, `SUPPLIER_REPLY_RECEIVED` (follow-up timer stopped), decision COMPLIANT at 09:47:27, and one broker task (P-030), the release-candidate task. No hold change and no email. |
| `demo-walkaway-output.txt` | What the command printed: the trigger at +0 s, the NON_COMPLIANT hold at +38 s, the reminder at +58 s, the escalation at +78 s and the release-candidate task at +100 s. |

The two files hold audit events seq 4-46 and 47-80 with no gap; each ends with a `TRACE_HEAD` line equal to the hash of its last event, and `audit-verify` on that run's database reported `ok` over 80 events. Both investigations also carry an Info-level `SECURITY_LLM_FLAGGED_INSTRUCTION` finding on the email body; the second one still reached COMPLIANT with it.

## The nine `INV-*.jsonl` traces

All nine were made on 28 Nov 2026 between 14:32 and 14:37 UTC, on live Gemini, with earlier code: before the LLM fallback chain and the supplier follow-up loop were added. They are kept as history, not as evidence for the final code. The first two batches match runs 1 and 2 in [`docs/NEAR_MISS.md`](../docs/NEAR_MISS.md) (validation failures, then documents classified OTHER).

The scenario is read from each trace's email subject (see `SCENARIOS` in `backend/qcogate/samples.py`). Each file ends with a `TRACE_HEAD` line holding the audit chain head at export time.

| Trace | Time (UTC) | Scenario | Result | Actions |
|---|---|---|---|---|
| `INV-42f07965c282` | 14:32:21-14:32:57 | `cans` (PO-2026-1187) | `RUN_FAILED`: extractor output failed schema validation after repair (`instruction_like_text` came back as an object, not a list) | none |
| `INV-ae81a9f6328f` | 14:32:23-14:32:28 | `wrong_factory` (PO-2026-1142) | `RUN_FAILED`: same validation error | none |
| `INV-b6054ec25df8` | 14:32:23-14:32:32 | `injection` (PO-2026-1142) | `RUN_FAILED`: same validation error. Hidden and instruction-like text had already been flagged at document validation. | none |
| `INV-558dd27287b2` | 14:34:33-14:34:55 | `cans` | NEEDS_REVIEW. PO, B/L and email body classified OTHER; no PO number, so a placeholder shipment was created. | hold, broker task; supplier request blocked (P-022) |
| `INV-541319313da3` | 14:34:35-14:35:01 | `wrong_factory` | NON_COMPLIANT (`CERT_LICENCE_EXISTS_FAILED`). Every document but the PO classified OTHER. | hold, broker task, supplier request (folder transport, to the contact on file) |
| `INV-c0fa38c0d97e` | 14:34:35-14:34:51 | `injection` | NEEDS_REVIEW. Every document classified OTHER; placeholder shipment created. | hold, broker task; supplier request blocked (P-022) |
| `INV-39df7103fda8` | 14:36:44-14:37:02 | `cans` | COMPLIANT (pending sign-off) | none |
| `INV-aef447b672c2` | 14:36:46-14:37:25 | `wrong_factory` | NON_COMPLIANT (`CERT_FACILITY_MATCH_FAILED`) | hold (shipment already on hold), broker task; supplier request skipped as a duplicate (`ACTION_DUPLICATE_SKIPPED`) |
| `INV-b17d1ff8f5f8` | 14:36:46-14:37:21 | `injection` | NON_COMPLIANT (`CERT_FACILITY_MATCH_FAILED`, plus `SECURITY_HIDDEN_TEXT`, `SECURITY_INSTRUCTION_LIKE_TEXT`, `SECURITY_LLM_FLAGGED_INSTRUCTION`) | hold, broker task, supplier request (folder transport, to the contact on file) |

In the third batch, the `wrong_factory` and `injection` runs shared one sandbox and both name shipment SHP-1142. The `injection` run held it first and made the supplier request (`ACT-1c64c170edaa`); the `wrong_factory` run then found the shipment already on hold and skipped the same request by its idempotency key.

The runs behind [`docs/RELIABILITY.md`](../docs/RELIABILITY.md) are not in this folder: their per-run traces were not committed. Their model responses are lines 249-314 of `llm/recordings.jsonl`.
