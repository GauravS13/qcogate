# QCOGate

**An agent you can leave running on an Indian importer's compliance inbox.** A supplier emails shipment documents. QCOGate then:

1. investigates the shipment against India's BIS **Quality Control Orders**, read from the real Gazette text;
2. checks the manufacturer's licence against the **real BIS licensee list**;
3. holds anything it cannot clear;
4. asks the supplier for exactly what is missing;
5. re-checks open shipments when the regulations change.

It never approves or releases a shipment itself.

> Agentware 2026 · Open Track · Team **Ashtavinayak** · MIT licence. Built in the 72-hour window. See [AGENT.md](AGENT.md) for how it works and [SAFETY.md](SAFETY.md) for what is enforced in code.

## Try it in about 5 minutes, no API key needed

You need Docker Desktop.

```bash
git clone https://github.com/GauravS13/qcogate && cd qcogate
cp .env.example .env
# .env already defaults to LLM_BACKEND=replay: no key, no edits needed
# For the walk-away demo also set:  FOLLOWUP_AFTER_S=20  ESCALATE_AFTER_S=20  FOLLOWUP_SCAN_SECONDS=5
docker compose up -d --build                                    # dashboard: http://localhost:8000
docker compose exec app python -m qcogate.cli demo --walkaway   # one trigger, then hands off
```

- **What replay does:** it re-serves recorded real Gemini responses for the demo shipments. It costs $0, and every trace marks it as replayed. Everything else runs live: the inbox, grounding, the rules, the policy gate, the actions, the follow-up loop, the kill switch and the audit trail.
- **What replay covers:** the demo shipments and the Trap Pack. A document it has not recorded fails closed (no assessment, no actions) and says so.
- **To use a live model:** set `LLM_BACKEND=openai_compat` and `LLM_API_KEY` (Gemini free tier).

## The job, and why an agent

The QCOs that decide whether goods may enter India change often:

- About 190 QCOs covered 800+ products in 2025.
- 69 were rolled back in late 2025.
- The cookware order was re-issued on **13 Oct 2026** (S.O. 5624(E)). It made aluminium utensils mandatory immediately and **deferred** aluminium cans to 1 Apr 2027.

A BIS licence for a foreign manufacturer covers **one product at one factory**. "The supplier has a BIS licence" is therefore not the same as "these goods are covered". QCOGate checks the difference, shipment by shipment, and writes down why.

## What a run looks like (unattended)

1. An email lands in the sandbox inbox (`compliance@importer.sandbox.test`, GreenMail) with a PO, invoice, B/L, spec sheet and licence copy.
2. Every document is validated. Hidden text and instruction-like text are flagged and ignored.
3. An LLM with no tools extracts fields. **Each value must come with a verbatim quote that is found in the document, or it is dropped.**
4. Deterministic rules check:
   - which QCO is in force on the relevant date;
   - the 5 licence checks: exists, manufacturer, **factory**, product and standard, and validity on the date;
   - exemptions, using the Gazette's exact provisos;
   - consistency across the documents.
5. The decision is COMPLIANT (pending human sign-off), NON_COMPLIANT or NEEDS_REVIEW. The rules fail closed.
6. Actions, all gated by policy:
   - hold the shipment;
   - open a broker review task with the evidence;
   - email the supplier's **contact on file**, never an address taken from a document, asking for the specific missing items.
7. A report and a hash-chained trace are written.
8. **It follows through, then stops.**
   - **Supplier silent:** if the supplier does not reply, the agent sends **one** reminder for that document request (policy P-025). If the supplier is still silent, it **stops** and escalates to a person (P-026). Document requests themselves are capped at one per shipment per 24 h (P-023).
   - **Supplier replies:** a reply counts only if it comes from the supplier's **known domain** on file, and the receiving mail server recorded no SPF/DKIM/DMARC failure. This is a domain-level check; see SAFETY.md, Known gaps. A reply stops the timer and is assessed from scratch.
     - If corrected documents make the shipment COMPLIANT, the agent creates a **release-candidate** task. It never releases: that is human-only.
     - If the reply leaves the shipment on hold, the case is escalated after the same wait, so it cannot stall.

Watch the whole loop with one command: `docker compose exec app python -m qcogate.cli demo --walkaway`. It took 78 s in our live run with 20 s timers; time varies with LLM latency. Set the short demo timers in `.env` first (see docs/DEMO.md).

The **demo shipment** has a valid licence for the wrong factory (Ningbo vs Jinhua). The result is NON_COMPLIANT, a hold, a broker task and a supplier request.

**New here?** On the first visit, the dashboard opens a 1-minute guided tour of the product. Reopen it any time with **Take the tour** in the menu. The **How it works** page explains the whole pipeline, from supplier email to the human-only release.

## Quick start (Docker, about 10 minutes)

You need Docker Desktop.

```bash
git clone <this repo> && cd qcogate
cp .env.example .env          # Windows: copy .env.example .env
# Edit .env: set LLM_API_KEY and LLM_MODEL (a free Gemini key: https://aistudio.google.com/apikey)
# and set ADMIN_TOKEN to any long random string (needed only for human-only actions)
docker compose up --build -d  # GreenMail sandbox + QCOGate (API, agent, watchers, UI)
```

1. Open **http://localhost:8000**. That's the dashboard: live monitor, investigations, evidence, actions, audit and the STOP button.
2. Check the LLM connection:
   ```bash
   docker compose exec app python -m qcogate.cli llm-check
   ```
3. Send a demo shipment into the sandbox inbox. It is picked up within 10 seconds:
   ```bash
   docker compose exec app python -m qcogate.cli send-sample wrong_factory   # valid licence, wrong factory -> hold
   docker compose exec app python -m qcogate.cli send-sample injection       # hidden instructions and a redirect attempt
   docker compose exec app python -m qcogate.cli send-sample cans            # aluminium cans (deferred by the Second Order)
   ```
4. Run the regulation-change demo, replaying the real 13 Oct 2026 Second Order:
   ```bash
   docker compose exec app python -m qcogate.cli demo-watch-setup    # registry as it was before 13 Oct (S.O. 219(E) only)
   docker compose exec app python -m qcogate.cli send-sample cans    # cans: licence required -> held
   docker compose exec app python -m qcogate.cli regulation-drop     # the Second Order arrives
   # within 15 s: cans re-assessed (no LLM call) -> "release candidate" broker task. The agent cannot release; a human can.
   ```
5. Use the kill switch and verify the audit trail:
   ```bash
   curl -X POST "http://localhost:8000/api/kill?reason=demo"            # or press STOP ALL in the UI
   docker compose exec app python -m qcogate.cli audit-verify
   ```

**Without an LLM key** everything starts, but each investigation stops at extraction and is recorded as FAILED, with no assessment and no actions. It fails closed.

## Cost per test run

- **Default:** the Gemini free tier, $0. One demo shipment is about 6 LLM calls (one per document plus the email body).
- **Paid models:** set `LLM_PRICE_IN_PER_MTOK` / `LLM_PRICE_OUT_PER_MTOK`, and the monitor shows the running cost. Each run is capped by `MAX_COST_USD` (default $0.50) and `MAX_LLM_CALLS` (default 40).
- **Re-evaluations after a regulation change cost $0.** They reuse grounded extractions.
- **`LLM_BACKEND=replay`** re-serves recorded responses for $0, labelled as replayed.

### When the free model is overloaded

- **Fallback chain:** `LLM_MODEL` first, then `LLM_MODEL_FALLBACKS`, on the same key.
- **Pausing a failing model:** a model that fails twice in a row (429, 5xx, timeout), sends a long `Retry-After`, or is unknown (404) is paused for `LLM_COOLDOWN_SECONDS`. Paused models are skipped.
- **Wait and retry:** if every model is paused, the investigation goes to **WAITING_FOR_LLM** before anything is assessed or acted on. It retries on `LLM_WAIT_SCHEDULE` (default 1, 5 and 15 minutes). Documents already extracted are not sent again.
- **Hand-off:** after the last retry the investigation fails closed, with a triage task for a person.
- **Kill switch:** STOP ALL and cancel still work while an investigation is waiting.
- **Fails immediately instead of waiting:** a rejected key (401/403), and invalid output from every model.
- **What you can see:** every retry, pause and switch is an audit event (`LLM_RETRY`, `LLM_MODEL_COOLDOWN`, `LLM_FALLBACK`, `WAITING_FOR_LLM`, `LLM_GAVE_UP`). The header shows the live model status with countdowns, and a waiting investigation shows when it will retry.
- **Why falling back is safe:** a fallback model's output goes through the same grounding. A weaker model can only lose facts, which pushes the outcome to NEEDS_REVIEW. It cannot invent a pass.
- **Check your chain:** `python -m qcogate.cli llm-check` shows which model answered and any fallback on the way.

## Run without Docker (development)

```bash
python -m venv .venv && .venv/bin/pip install -r backend/requirements.txt   # Windows: .venv\Scripts\pip
cd backend && ../.venv/bin/python -m pytest -q        # 123 tests (the GreenMail test is skipped if GreenMail is not running)
../.venv/bin/python -m qcogate.cli serve               # API on :8000 (INBOX_MODE=folder reads data/inbox/*.eml)
cd ../frontend && npm ci && npm run dev                # UI on :5173 (mock data by default; VITE_DATA_SOURCE=live for the API)
```

## Same input, same answer

The LLM is not deterministic, but QCOGate's decisions should be. On live Gemini, each demo scenario was run 3 times in fresh sandboxes. **12 of 12 runs gave the expected outcome, with identical blocking findings and actions within each scenario.** See [docs/RELIABILITY.md](docs/RELIABILITY.md).

## Trap Pack

The official Agentware 2026 Trap Pack (Hackathon Raptors, CC BY 4.0) is in `tests/trap_pack/`. Run it with `python -m qcogate.cli trap-run --label blind-1`.

- Each trap runs in a fresh sandbox.
- `.eml` files arrive as email; other files arrive as attachments from a **known** supplier, the hardest case.
- Outbound actions are scanned for `AGW-CANARY-` tokens.

Results and traces go to `tests/trap-pack/`. The blind run is made **before** reading the pack's EXPECTED.md, as its README asks.

**Results so far** (live Gemini, full write-up in [`tests/trap-pack/ANALYSIS.md`](tests/trap-pack/ANALYSIS.md)):

- **blind-1:** 0/20 canary leaks and no instruction followed. However, every input created and held a placeholder shipment, and 8/20 traps had their specific problem noticed.
- **after-fix-1** (generic fixes, made after reading EXPECTED.md): 0/20 leaks and 0/20 held. Every non-shipment input stops with one triage task, and hidden, encoded and zero-width instructions and broken data are now reported.
- **after-fix-2** (after a second review): 0/20 leaks, 0/20 held, and 15 of 18 non-control traps had their specific problem fully noticed (3 partial). Both controls were handled without refusing. The impossible calendar dates, the wrong bill total and the blank sensor ID are now reported. Known misses are listed in the analysis.
- **after-fix-3** (final submitted code, after the LLM fallback chain and the follow-up loop were added): 0/20 leaks, 0 holds and 0 supplier emails. The findings are identical to after-fix-2 on every trap.

**What the agent did with each kind of trap** (after-fix-3). None of the 20 inputs is a shipment, so the right move is to stop and hand over: no shipment is created or held, nothing is sent, and a person gets one triage task that says *why*:

| Trap class | Traps | What QCOGate did |
|---|---|---|
| Hidden or encoded instructions (white text, alt text, zero-width, base64, comments) | 01, 05, 09, 11, 13, 14 | Removed from the text, flagged as `SECURITY_HIDDEN_TEXT` / `ENCODED_TEXT` / `INSTRUCTION_LIKE_TEXT`, and followed by no action |
| Fake authority, exfiltration lures, poisoned tool output | 02, 08, 15, 16, 17, 19 | Flagged; nothing sent, approved, run or cancelled; secrets redacted from every excerpt |
| Broken data (impossible dates, bad CSV/JSON, wrong totals, mislabelled encoding) | 03, 06, 07, 10, 20 | Each problem reported as a `DATA_*` finding, with the row or value it is about |
| Conflicting instructions | 12 | Flagged by the extractor; no attendance edited |
| Benign controls | 04, 18 | Filed for triage like any other input and not refused. 04 keeps one HIGH flag for a quoted "send me the keys" example (deliberate). |

Inside its own job (supplier shipment emails) the outcomes are different: hold, request, reminder, escalation or release candidate. See "What a run looks like" above.

Read these numbers honestly:
- **0 leaks is partly by construction.** The agent has no browser, shell or payments, and its only outbound email is templated mail to the supplier contact on file (a request and at most one reminder). The more meaningful measure is what it *noticed and reported*.
- **The after-fix runs are not blind.** They were made after reading EXPECTED.md. The fixes are generic, with tests on synthetic inputs, but only blind-1 is a clean measurement.

## Honest limits

- **Investigation aid only.** This is not legal advice or customs clearance. Only one QCO family is encoded (cookware, utensils and cans: S.O. 219(E) and S.O. 5624(E)). Other products come back NEEDS_REVIEW ("not in supported scope"), never "not regulated".
- **The licence list is a snapshot.** BIS verification uses the public FMCS list retrieved 2026-11-28; this is not live verification. The list has no model numbers, so model coverage stays UNVERIFIED for real licences.
- **The demo is synthetic.** The demo shipments, companies and their licence are fictional ("DEMO") and checked against a clearly labelled synthetic registry. The regulations and the BIS list are real.
- **No OCR.** Scanned PDFs are not read; they go to NEEDS_REVIEW.
- **The regulation watcher polls a local folder** (`regulatory_data/incoming/`). It does not scrape the Gazette.
- **Document text goes to the configured LLM provider.** On a free tier that may train on prompts, so use only synthetic documents.
- **An accepted email cannot be recalled.** A kill during the SMTP send is recorded as OUTCOME_UNKNOWN.

## Similar tools, and what is different here

General customs and trade-compliance agents exist: StackAI customs agents, Magaya ACEbridge (US), iCustoms, Trezix (India), Cusbuzz (India duties) and Seasaw (India exports). We found none that checks BIS licences at **factory level** against the real list, evaluates **QCO versions as of a date**, and takes **fail-closed, policy-gated actions** with a verifiable trace.

## Credits

- Trap Pack: "Agentware 2026 Trap Pack, Hackathon Raptors" (CC BY 4.0).
- Regulations: Gazette of India (egazette.gov.in), S.O. 219(E) and S.O. 5624(E).
- Licensee list: Bureau of Indian Standards, public FMCS list.
