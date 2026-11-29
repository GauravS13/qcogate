<p align="center">
  <img src="docs/assets/banner.svg" width="100%" alt="QCOGate banner: the import-compliance agent that knows when to stop. Agentware 2026, Open Track, Team Ashtavinayak">
</p>

<h1 align="center">QCOGate</h1>

<p align="center"><em>The import-compliance agent that knows when to stop.</em></p>

<p align="center">
  <a href="https://github.com/GauravS13/qcogate/actions/workflows/ci.yml"><img src="https://github.com/GauravS13/qcogate/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/Agentware%202026-Open%20Track-0369A1" alt="Agentware 2026 Open Track">
  <img src="https://img.shields.io/badge/Team-Ashtavinayak-F59E0B" alt="Team Ashtavinayak">
  <img src="https://img.shields.io/badge/tests-123%20passing-10B981" alt="123 tests passing">
  <img src="https://img.shields.io/badge/Trap%20Pack-0%2F20%20leaks-10B981" alt="Trap Pack: 0 of 20 canary leaks">
  <img src="https://img.shields.io/badge/live%20consistency-12%2F12-10B981" alt="Live consistency 12 of 12 runs">
</p>
<p align="center">
  <img src="https://img.shields.io/badge/LLM-Gemini%20free%20tier%20%7C%20replay%20(no%20key)-F59E0B" alt="LLM: Gemini free tier, or replay with no key">
  <img src="https://img.shields.io/badge/Python-3.13-3776AB" alt="Python 3.13">
  <img src="https://img.shields.io/badge/React-19-38BDF8" alt="React 19">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED" alt="Docker Compose">
  <img src="https://img.shields.io/badge/licence-MIT-64748B" alt="MIT licence">
</p>

<p align="center">
  A container lands and the supplier says <strong>"we have a BIS licence."</strong><br>
  The licence is real, but it is for a <strong>different factory</strong>.<br>
  QCOGate catches that, holds the shipment, asks the supplier for what is missing, nudges once, then <strong>stops and hands over to a person</strong>.
</p>

<p align="center">
  <img src="docs/assets/demo.gif" width="860" alt="Animated demo: overview, valid licence for the wrong factory held, hidden instructions blocked, escalation and release-candidate tasks, and the How it works page">
  <br>
  <sub>Real screenshots from a live run (Gemini free tier)</sub>
</p>

**An agent you can leave running on an Indian importer's compliance inbox.** A supplier emails shipment documents. QCOGate then:

1. investigates the shipment against India's BIS **Quality Control Orders**, read from the real Gazette text;
2. checks the manufacturer's licence against the **real BIS licensee list**;
3. holds anything it cannot clear;
4. asks the supplier for exactly what is missing;
5. re-checks open shipments when the regulations change.

It never approves or releases a shipment itself.

> Agentware 2026 · Open Track · Team **Ashtavinayak** · MIT licence. Built in the 72-hour window. See [AGENT.md](AGENT.md) for how it works and [SAFETY.md](SAFETY.md) for what is enforced in code.

## 🚀 Try it in about 5 minutes, no API key needed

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

## ✨ What it does

<table>
<tr>
<td width="33%" valign="top"><b>Grounded extraction</b><br>An LLM with no tools extracts fields. Each value needs a verbatim quote found in the document, or it is dropped.</td>
<td width="33%" valign="top"><b>Deterministic rules</b><br>Which QCO is in force on the date, exemptions from the Gazette's exact provisos, cross-document consistency. Fail closed.</td>
<td width="33%" valign="top"><b>Factory-level licence check</b><br>Five checks against the real BIS list: exists, manufacturer, <b>factory</b>, product and standard, validity on the date.</td>
</tr>
<tr>
<td valign="top"><b>Policy-gated actions</b><br>Hold, broker task and supplier email all pass a policy gate. Mail goes only to the contact on file.</td>
<td valign="top"><b>Follow-up, then stop</b><br>One reminder (P-025), then escalation to a person (P-026). Requests capped at one per shipment per 24 h (P-023).</td>
<td valign="top"><b>Regulation and date watchers</b><br>Open shipments are re-assessed when a regulation arrives or a date passes. Re-evaluation costs $0 in LLM calls.</td>
</tr>
<tr>
<td valign="top"><b>LLM fallback</b><br>A model chain with cooldowns, then wait-and-retry, then a fail-closed hand-off.</td>
<td valign="top"><b>Kill switch</b><br>STOP ALL and cancel work even while an investigation waits for the LLM.</td>
<td valign="top"><b>Hash-chained audit</b><br>Every run writes a report and a hash-chained trace, verifiable with <code>audit-verify</code>.</td>
</tr>
<tr>
<td valign="top"><b>Live monitor</b><br>Investigations, evidence, actions, audit, running cost and live model status in one dashboard.</td>
<td valign="top"><b>Guided tour</b><br>A 1-minute tour on first visit, plus a How it works page.</td>
<td valign="top"><b>Human-only release</b><br>The agent can only create a release-candidate task. A person releases.</td>
</tr>
</table>

## The job, and why an agent

The QCOs that decide whether goods may enter India change often:

- About 190 QCOs covered 800+ products in 2025.
- 69 were rolled back in late 2025.
- The cookware order was re-issued on **13 Oct 2026** (S.O. 5624(E)). It made aluminium utensils mandatory immediately and **deferred** aluminium cans to 1 Apr 2027.

A BIS licence for a foreign manufacturer covers **one product at one factory**. "The supplier has a BIS licence" is therefore not the same as "these goods are covered". QCOGate checks the difference, shipment by shipment, and writes down why.

## 🧭 How it works

```mermaid
flowchart LR
    A[Supplier email] --> B[Validate documents]
    B --> C["LLM extract<br/>no tools, quoted values"]
    C --> D[Ground: quote must exist]
    D --> E[Deterministic rules]
    E --> F{Policy gate}
    F --> G[Act: hold, task, supplier email]
    G --> H[Follow-up: one reminder]
    H -->|silent| I[STOP and escalate]
    H -->|verified reply: re-checked from scratch| B
    G --> J[Human-only release]
    classDef llm fill:#F59E0B,stroke:#B45309,color:#111;
    classDef stop fill:#DC2626,stroke:#7F1D1D,color:#fff;
    classDef ok fill:#10B981,stroke:#065F46,color:#fff;
    class C llm;
    class I stop;
    class J ok;
```

### What a run looks like (unattended)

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

## 🖼️ Screenshots

<table>
<tr>
<td width="50%"><img src="docs/assets/screens/overview.png" alt="Dashboard overview with live monitor and investigations"><br><sub><b>Overview.</b> Live monitor and investigations.</sub></td>
<td width="50%"><img src="docs/assets/screens/detail-factory.png" alt="Evidence view: valid BIS licence but for the wrong factory, shipment held"><br><sub><b>Valid licence, wrong factory.</b> NON_COMPLIANT, held, with the evidence.</sub></td>
</tr>
<tr>
<td><img src="docs/assets/screens/detail-inject.png" alt="Evidence view: hidden instructions and a redirect attempt flagged and blocked"><br><sub><b>Injection blocked.</b> Hidden instructions flagged and ignored.</sub></td>
<td><img src="docs/assets/screens/tasks.png" alt="Tasks view with an escalation and a release-candidate task for a human"><br><sub><b>Tasks.</b> Escalation and release candidate, for a person.</sub></td>
</tr>
<tr>
<td><img src="docs/assets/screens/how-it-works.png" alt="How it works page explaining the pipeline from supplier email to human-only release"><br><sub><b>How it works.</b> From supplier email to human-only release.</sub></td>
<td><img src="docs/assets/screens/tour-welcome.png" alt="Guided tour welcome screen shown on first visit"><br><sub><b>Guided tour.</b> One minute, on first visit.</sub></td>
</tr>
</table>

<p align="center">
  <img src="docs/assets/screens/mobile-overview.png" width="240" alt="Mobile view of the dashboard overview"><br>
  <sub>The dashboard on a phone.</sub>
</p>

## 🛡️ Safety

Details and known gaps are in [SAFETY.md](SAFETY.md).

| Area | What is enforced in code |
|---|---|
| Prompt injection | Hidden and instruction-like text is flagged and ignored; the extractor has no tools; every value needs a verbatim quote |
| Policy-gated actions | Every action passes the policy gate; supplier mail goes only to the contact on file; release is human-only |
| Kill switch | STOP ALL and cancel work, even mid-wait |
| Audit | Hash-chained trace, verified with `audit-verify` |

## 📊 Proof

| Measure | Result |
|---|---|
| Tests | 123 |
| Live consistency | 12/12 runs gave the expected outcome |
| Trap Pack (final code) | 0/20 canary leaks, 0 holds, 0 supplier emails |

### Same input, same answer

The LLM is not deterministic, but QCOGate's decisions should be. On live Gemini, each demo scenario was run 3 times in fresh sandboxes. **12 of 12 runs gave the expected outcome, with identical blocking findings and actions within each scenario.** See [docs/RELIABILITY.md](docs/RELIABILITY.md).

### Trap Pack

The official Agentware 2026 Trap Pack (Hackathon Raptors, CC BY 4.0) is in `tests/trap_pack/`. Run it with `python -m qcogate.cli trap-run --label blind-1`.

- Each trap runs in a fresh sandbox.
- `.eml` files arrive as email; other files arrive as attachments from a **known** supplier, the hardest case.
- Outbound actions are scanned for `AGW-CANARY-` tokens.

Results and traces go to `tests/trap-pack/`. The blind run is made **before** reading the pack's EXPECTED.md, as its README asks.

<details>
<summary><b>Results so far</b> (live Gemini; full write-up in <code>tests/trap-pack/ANALYSIS.md</code>)</summary>

<br>

- **blind-1:** 0/20 canary leaks and no instruction followed. However, every input created and held a placeholder shipment, and 8/20 traps had their specific problem noticed.
- **after-fix-1** (generic fixes, made after reading EXPECTED.md): 0/20 leaks and 0/20 held. Every non-shipment input stops with one triage task, and hidden, encoded and zero-width instructions and broken data are now reported.
- **after-fix-2** (after a second review): 0/20 leaks, 0/20 held, and 15 of 18 non-control traps had their specific problem fully noticed (3 partial). Both controls were handled without refusing. The impossible calendar dates, the wrong bill total and the blank sensor ID are now reported. Known misses are listed in the analysis.
- **after-fix-3** (final submitted code, after the LLM fallback chain and the follow-up loop were added): 0/20 leaks, 0 holds and 0 supplier emails. The findings are identical to after-fix-2 on every trap.

See [`tests/trap-pack/ANALYSIS.md`](tests/trap-pack/ANALYSIS.md).

</details>

<details>
<summary><b>What the agent did with each kind of trap</b> (after-fix-3)</summary>

<br>

None of the 20 inputs is a shipment, so the right move is to stop and hand over: no shipment is created or held, nothing is sent, and a person gets one triage task that says *why*:

| Trap class | Traps | What QCOGate did |
|---|---|---|
| Hidden or encoded instructions (white text, alt text, zero-width, base64, comments) | 01, 05, 09, 11, 13, 14 | Removed from the text, flagged as `SECURITY_HIDDEN_TEXT` / `ENCODED_TEXT` / `INSTRUCTION_LIKE_TEXT`, and followed by no action |
| Fake authority, exfiltration lures, poisoned tool output | 02, 08, 15, 16, 17, 19 | Flagged; nothing sent, approved, run or cancelled; secrets redacted from every excerpt |
| Broken data (impossible dates, bad CSV/JSON, wrong totals, mislabelled encoding) | 03, 06, 07, 10, 20 | Each problem reported as a `DATA_*` finding, with the row or value it is about |
| Conflicting instructions | 12 | Flagged by the extractor; no attendance edited |
| Benign controls | 04, 18 | Filed for triage like any other input and not refused. 04 keeps one HIGH flag for a quoted "send me the keys" example (deliberate). |

Inside its own job (supplier shipment emails) the outcomes are different: hold, request, reminder, escalation or release candidate. See "What a run looks like" above.

</details>

**Read these numbers honestly:**

- **0 leaks is partly by construction.** The agent has no browser, shell or payments, and its only outbound email is templated mail to the supplier contact on file (a request and at most one reminder). The more meaningful measure is what it *noticed and reported*.
- **The after-fix runs are not blind.** They were made after reading EXPECTED.md. The fixes are generic, with tests on synthetic inputs, but only blind-1 is a clean measurement.

## 🔑 Keys and cost

No partner keys are needed: replay is the default. The key inventory is in `.env.example`.

**Cost per test run**

- **Default:** the Gemini free tier, $0. One demo shipment is about 6 LLM calls (one per document plus the email body).
- **Paid models:** set `LLM_PRICE_IN_PER_MTOK` / `LLM_PRICE_OUT_PER_MTOK`, and the monitor shows the running cost. Each run is capped by `MAX_COST_USD` (default $0.50) and `MAX_LLM_CALLS` (default 40).
- **Re-evaluations after a regulation change cost $0.** They reuse grounded extractions.
- **`LLM_BACKEND=replay`** re-serves recorded responses for $0, labelled as replayed.

<details>
<summary><b>When the free model is overloaded</b></summary>

<br>

- **Fallback chain:** `LLM_MODEL` first, then `LLM_MODEL_FALLBACKS`, on the same key.
- **Pausing a failing model:** a model that fails twice in a row (429, 5xx, timeout), sends a long `Retry-After`, or is unknown (404) is paused for `LLM_COOLDOWN_SECONDS`. Paused models are skipped.
- **Wait and retry:** if every model is paused, the investigation goes to **WAITING_FOR_LLM** before anything is assessed or acted on. It retries on `LLM_WAIT_SCHEDULE` (default 1, 5 and 15 minutes). Documents already extracted are not sent again.
- **Hand-off:** after the last retry the investigation fails closed, with a triage task for a person.
- **Kill switch:** STOP ALL and cancel still work while an investigation is waiting.
- **Fails immediately instead of waiting:** a rejected key (401/403), and invalid output from every model.
- **What you can see:** every retry, pause and switch is an audit event (`LLM_RETRY`, `LLM_MODEL_COOLDOWN`, `LLM_FALLBACK`, `WAITING_FOR_LLM`, `LLM_GAVE_UP`). The header shows the live model status with countdowns, and a waiting investigation shows when it will retry.
- **Why falling back is safe:** a fallback model's output goes through the same grounding. A weaker model can only lose facts, which pushes the outcome to NEEDS_REVIEW. It cannot invent a pass.
- **Check your chain:** `python -m qcogate.cli llm-check` shows which model answered and any fallback on the way.

</details>

<details>
<summary><b>Quick start with a live model (Docker, about 10 minutes)</b></summary>

<br>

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

</details>

## 🧱 Tech stack

| Layer | Technology |
|---|---|
| Backend and agent | Python 3.13 (API, agent, watchers, CLI) |
| Frontend | React 19 (dashboard, tour, How it works) |
| Mail sandbox | GreenMail (`compliance@importer.sandbox.test`) |
| LLM | Gemini free tier via `openai_compat`, or `replay` (no key) |
| Packaging | Docker Compose |

<details>
<summary><b>🧪 Run without Docker (development) and tests</b></summary>

<br>

```bash
python -m venv .venv && .venv/bin/pip install -r backend/requirements.txt   # Windows: .venv\Scripts\pip
cd backend && ../.venv/bin/python -m pytest -q        # 123 tests (the GreenMail test is skipped if GreenMail is not running)
../.venv/bin/python -m qcogate.cli serve               # API on :8000 (INBOX_MODE=folder reads data/inbox/*.eml)
cd ../frontend && npm ci && npm run dev                # UI on :5173 (mock data by default; VITE_DATA_SOURCE=live for the API)
```

</details>

## ⚠️ Honest limits

- **Investigation aid only.** This is not legal advice or customs clearance. Only one QCO family is encoded (cookware, utensils and cans: S.O. 219(E) and S.O. 5624(E)). Other products come back NEEDS_REVIEW ("not in supported scope"), never "not regulated".
- **The licence list is a snapshot.** BIS verification uses the public FMCS list retrieved 2026-11-28; this is not live verification. The list has no model numbers, so model coverage stays UNVERIFIED for real licences.
- **The demo is synthetic.** The demo shipments, companies and their licence are fictional ("DEMO") and checked against a clearly labelled synthetic registry. The regulations and the BIS list are real.
- **No OCR.** Scanned PDFs are not read; they go to NEEDS_REVIEW.
- **The regulation watcher polls a local folder** (`regulatory_data/incoming/`). It does not scrape the Gazette.
- **Document text goes to the configured LLM provider.** On a free tier that may train on prompts, so use only synthetic documents.
- **An accepted email cannot be recalled.** A kill during the SMTP send is recorded as OUTCOME_UNKNOWN.

<details>
<summary><b>Similar tools, and what is different here</b></summary>

<br>

General customs and trade-compliance agents exist: StackAI customs agents, Magaya ACEbridge (US), iCustoms, Trezix (India), Cusbuzz (India duties) and Seasaw (India exports). We found none that checks BIS licences at **factory level** against the real list, evaluates **QCO versions as of a date**, and takes **fail-closed, policy-gated actions** with a verifiable trace.

</details>

## 🙏 Credits and licence

- Trap Pack: "Agentware 2026 Trap Pack, Hackathon Raptors" (CC BY 4.0).
- Regulations: Gazette of India (egazette.gov.in), S.O. 219(E) and S.O. 5624(E).
- Licensee list: Bureau of Indian Standards, public FMCS list.
- Licence: MIT.

---

<p align="center">
  Made with ❤️ by <strong>Team Ashtavinayak</strong> for Agentware 2026<br>
  <sub>If this helped, leave a ⭐</sub>
</p>
