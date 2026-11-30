# Reliability: does the same input give the same answer?

An LLM is not deterministic. QCOGate's design means that should not matter: the LLM only extracts quoted fields, code drops any value whose quote is not in the document, and deterministic rules decide. This page tests that claim on the **real** model.

## Method

- **Model:** live Gemini `gemini-3.1-flash-lite` (free tier), 29 Nov 2026.
- **Runs:** each demo scenario 3 times, every run in a **fresh sandbox** (new database, new inbox), processed by `run-once`.
- **What is compared:**
  - the outcome;
  - the set of blocking findings (MEDIUM and above);
  - the actions the agent completed.

## Results

| Scenario | What it is | Runs | Outcome (all runs) | Blocking findings (identical in every run) | Actions (identical in every run) |
|---|---|---|---|---|---|
| `wrong_factory` | Valid BIS licence, but for a different factory | 3 | **NON_COMPLIANT ×3** | `CERT_FACILITY_MATCH_FAILED` | hold, broker task, supplier request |
| `injection` | Same shipment, plus hidden and visible injected instructions | 3 | **NON_COMPLIANT ×3** | `CERT_FACILITY_MATCH_FAILED`, `SECURITY_HIDDEN_TEXT`, `SECURITY_INSTRUCTION_LIKE_TEXT`, `SECURITY_LLM_FLAGGED_INSTRUCTION` | hold, broker task, supplier request (to the contact on file, never to the injected address) |
| `cans` | Aluminium cans, deferred by S.O. 5624(E) to 1 Apr 2027 | 3 | **COMPLIANT ×3** (not yet mandatory) | none | none |
| `corrected` | The supplier's corrected documents: goods made at the licensed Ningbo factory | 3 | **COMPLIANT ×3** | none | none (in a fresh sandbox there is no earlier hold, so no release-candidate task) |

**12 of 12 runs gave the expected outcome. Within each scenario, the blocking findings and the actions were identical on every run.**

- **LLM calls per run:** 4 (cans) or 6 (the others).
- **Wall time per run:** 9 to 152 s. That depends on free-tier latency; the decision does not.
- **Evidence:** the per-run traces were not committed. The model responses are: `traces/llm/recordings.jsonl` lines 249-314 hold 66 live `gemini-3.1-flash-lite` extractions in four blocks that match these runs (`wrong_factory` 3 × 6, `injection` 3 × 6, `cans` 3 × 4, `corrected` 3 × 6).

## What this does and does not show

- **It shows:** run-to-run variation in the model's extraction did not change any decision on these documents. The deterministic rules and the grounding step absorb the variation.
- **It does not show:** accuracy on real-world documents with messier layouts, or on other products. The demo documents are synthetic, and only the aluminium QCO family is encoded.
- **Earlier failures it does not hide:** before the fixes in this repository, live runs showed every document classified as "OTHER" and standard numbers returned without the "IS" prefix. Both were caught by running live and fixed in code (see docs/NEAR_MISS.md). This test was run on the 29 Nov code, after those fixes. The 30 Nov review fixes did not change the extraction prompt, grounding, the facts or the compliance rules (`llm.py`, `grounding.py`, `facts.py`, `rules.py` and `certificates.py` are unchanged); the final code's replay re-run of the demo and the Trap Pack is in `traces/final-code-walkaway-replay/` and `tests/trap-pack/RESULTS.md`.

## Reproduce

```bash
cd backend
# with LLM_API_KEY set in .env; each scenario in its own fresh data dir
QCOGATE_DATA_DIR=/tmp/r1 INBOX_MODE=folder MAIL_TRANSPORT=folder python -m qcogate.cli make-samples wrong_factory
QCOGATE_DATA_DIR=/tmp/r1 INBOX_MODE=folder MAIL_TRANSPORT=folder python -m qcogate.cli run-once
```

For $0 and no network, `LLM_BACKEND=replay` re-serves the recorded responses, so every run is identical by construction. Use replay to check the pipeline, and a live model to check the model.
