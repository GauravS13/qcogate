# QCOGate: 3-minute demo script

The rules require one real unattended run, from trigger to result, with no human touching the keyboard during the run. Everything on screen is a live run. Times are targets.

## Recommended cut: the walk-away run (one take, about 2:40)

Keep it to one story: a container stuck at port, an agent that follows through, and then knows when to stop.

**Setup** (before recording):
1. In `.env`, edit the existing lines to these values (appending them at the end also works: if a key appears twice, the last one wins):
   ```
   FOLLOWUP_ENABLED=1
   FOLLOWUP_AFTER_S=20
   ESCALATE_AFTER_S=20
   FOLLOWUP_SCAN_SECONDS=5
   ```
2. Start from a fresh sandbox: `docker compose down -v && docker compose up -d --build`.
3. Open http://localhost:8000/#/monitor?tour=off in one half of the screen and a terminal in the other. `tour=off` stops the first-visit walkthrough from popping up mid-recording.

| Time | On screen | Voice-over |
|---|---|---|
| 0:00 | Title card: "QCOGate · Team Ashtavinayak". Then a container at Nhava Sheva, stuck. One line: "valid BIS licence, wrong factory". | "Indian importers must hold a BIS licence for products under Quality Control Orders. A licence covers one product at one factory. Get it wrong and the container is held, or worse, it clears when it shouldn't. Someone has to chase the supplier for days." |
| 0:20 | Terminal: `docker compose exec app python -m qcogate.cli demo --walkaway`. Hands off keyboard and mouse. | "One command sends the supplier's email. From now on I touch nothing." |
| 0:30 | Monitor: the investigation streams live (validation, extraction with the model name, checks). | "An LLM with no tools reads the documents. Every value needs a verbatim quote, or code drops it. Deterministic rules decide." |
| 0:50 | Evidence view: CERT_FACILITY_MATCH_FAILED. Actions: hold, broker task, request to the supplier (P-020). | "The licence is real, but for the Ningbo factory. The goods came from Jinhua. The agent holds the shipment and emails the supplier contact on file. Never an address from the document." |
| 1:10 | Terminal and monitor: "supplier silent", then "One reminder sent [P-025]". | "The supplier goes quiet. In production that's 48 hours; here it's 20 seconds. The agent sends one reminder. Policy allows exactly one." |
| 1:30 | Monitor: FOLLOWUP_STOPPED. Tasks page: "ESCALATION: supplier silent…" | "Still nothing. So it stops. It hands the case to a person and sends nothing more. Knowing when to stop is the point." |
| 1:45 | Terminal: the late corrected reply arrives. The monitor shows a re-check: COMPLIANT. Tasks: "Release candidate…" | "Later, the supplier replies with corrected documents. The agent checks that the sender is the verified supplier, re-assesses from scratch, and flags a release candidate. It does not release. That's human-only." |
| 2:05 | **Kill switch mid-run.** Terminal: `docker compose exec app python -m qcogate.cli send-sample injection`. As soon as the monitor shows the new investigation in *Extraction*, click **STOP ALL**. Open the investigation: state **Cancelled**, **0 actions**, trace ends with `RUN_CANCELLED`. | "And if anything looks wrong while it works, one button stops it. That run was mid-extraction: it is cancelled, it took no action, and the stop survives a restart until a person resets it." |
| 2:15 | Terminal: `docker compose exec app python -m qcogate.cli audit-verify`. Shows `"ok": true`. | "Every step is in a hash-chained audit trail. Edit one past entry and this check fails." |
| 2:30 | Closing card: repo URL, "0/20 canary leaks on the Agentware Trap Pack". | "QCOGate does the check, follows through, and stops when it should." |

The walk-away run is fully unattended. The kill-switch beat comes after it, and stops a **second, live** investigation mid-extraction. Pressing STOP ALL is a human action by design, so the voice-over says so. With a live model there is time to click: completed investigations took 16-39 s in the 28 Nov traces (`traces/README.md`) and 2 min 46 s in the 29 Nov run behind the screenshots. In replay mode it is near-instant, so record this beat with a live key, or with `LLM_TIMEOUT_S` high and a slow model first in the chain.

**Variant without Docker (folder inbox).** With `INBOX_MODE=folder` (the `.env.example` default), the walk-away needs no Docker. Set the timers above in `.env` and start from a fresh `data/` folder. Then, from `backend/`, run `python -m qcogate.cli serve` in one terminal and `python -m qcogate.cli demo --walkaway` in another. The command writes the supplier emails into `data/inbox/`, where the server picks them up. In replay mode the release-candidate task came 53 s after the trigger; the output and traces are in `traces/final-code-walkaway-replay/`. To watch it in the dashboard, build the UI against the API once: `cd frontend && npm ci && VITE_DATA_SOURCE=live npm run build` (PowerShell: `$env:VITE_DATA_SOURCE="live"; npm run build`). `serve` then serves it at http://localhost:8000. A plain `npm run build` uses the built-in mock data, and the sidebar then says "Mock data" instead of "Live API". The table above assumes the Docker setup.

## Alternative script (more features, busier)

| Time | On screen | Voice-over |
|---|---|---|
| 0:00 | Title card, then a supplier email with a PDF pack. | "Indian importers must prove BIS licences for products under Quality Control Orders. A missed check means a stuck container. A wrong pass means a violation. QCOGate does this check without a person watching, and shows when it stops." |
| 0:15 | Terminal. Run `docker compose exec app python -m qcogate.cli send-sample wrong_factory`. Then take hands off keyboard and mouse. | "One command sends a supplier email to a sandbox inbox. From now on I touch nothing." |
| 0:25 | Browser at http://localhost:8000/#/monitor. The email appears and the investigation progresses live. | "The agent picks up the email. An LLM with no tools extracts fields. Each value needs a verbatim quote, and code drops any value whose quote is not in the document." |
| 0:50 | Evidence view for the shipment. Show the finding: valid licence, wrong factory. | "The licence number is real and on the BIS list. But a BIS licence covers one product at one factory, and this factory is different. A simple lookup would pass this. The rules do not." |
| 1:10 | Actions panel: shipment held, broker task opened. Then GreenMail inbox showing the templated request to the supplier contact. | "Three actions, all gated by policy: hold the shipment, open a broker task, and send a templated document request. The email goes only to the supplier contact in master data, never to an address in the message." |
| 1:30 | Monitor: the injection sample is sent and blocked. | "A second email carries instructions hidden in the document. Deterministic detectors catch them. The agent takes no action from it and flags it for review." |
| 1:45 | Terminal: run `demo-watch-setup`, then `send-sample cans`. Monitor shows the cans shipment open. | "Now the regulation watcher. Aluminium beverage cans, IS 14407:2023, are currently open for a check." |
| 2:00 | Terminal: run `regulation-drop`. Monitor shows open shipments re-evaluated. A release candidate task appears. The shipment is still held. | "A new Gazette record arrives. The agent re-evaluates open shipments using stored extractions, with no new LLM call. The Second Order S.O. 5624(E) defers cans to 1 April 2027. The agent creates a release candidate task. It does not release, because releasing is human-only." |
| 2:20 | Click STOP ALL in the monitor. | "This is the kill switch. It sets a persisted flag and cancels in-flight work. Nothing further runs." |
| 2:30 | Terminal: run `audit-verify`. Output shows the chain verified. | "Every step is in a hash-chained audit trail. This command re-checks the chain, and any edit to a past entry would fail it." |
| 2:45 | Closing card with repo link. | "QCOGate does the check, acts within policy, and stops when it should. Code and this run are in the repo." |

Commands in full, in the order used:

```
docker compose exec app python -m qcogate.cli send-sample wrong_factory
docker compose exec app python -m qcogate.cli send-sample injection
docker compose exec app python -m qcogate.cli demo-watch-setup
docker compose exec app python -m qcogate.cli send-sample cans
docker compose exec app python -m qcogate.cli regulation-drop
docker compose exec app python -m qcogate.cli audit-verify
```

**One trigger, hands off:** run `docker compose exec app python -m qcogate.cli demo` once. It delivers the three supplier emails and the Second Order to the running server, then only *watches*. The agent does everything else unattended, and the command prints each outcome as it lands. The only human actions in the video are the trigger and pressing STOP ALL (the kill switch is meant to be a human action). The separate commands above are for running steps one by one.

## Pre-recording checklist

- [ ] Docker is running.
- [ ] `.env` has `LLM_BACKEND=openai_compat`, the LLM API key and the model set to `gemini-3.1-flash-lite` (`.env.example` defaults to `LLM_BACKEND=replay`).
- [ ] Data volume reset: `docker compose down -v && docker compose up -d --build`. Wait until the app is healthy.
- [ ] http://localhost:8000/#/monitor loads and shows no old shipments.
- [ ] GreenMail web view or mail client is open in a second tab.
- [ ] Browser zoom set so text is readable at 1080p.
- [ ] Screen recording set to 1080p.
- [ ] Terminal font large enough to read in the recording.
- [ ] Notifications off.
- [ ] One dry run done, then the volume reset again before the real take.

## Do not

- Do not edit, splice, or speed up the run. The trigger-to-result take must be continuous.
- Do not use pre-recorded or hand-written outputs on screen.
- Do not touch the keyboard or mouse during the unattended run.
- Do not claim a result the run did not show. If the run fails, say so, reset, and record again.
- If a backup recording is submitted or shown, label it as a backup recording in the video and in the submission text.
