# Trap Pack results: index

The official Agentware 2026 Trap Pack (Hackathon Raptors, CC BY 4.0) is in [`../trap_pack/`](../trap_pack/) (underscore): the input, with its zip and `SOURCE.txt`. This folder (hyphen) holds our results and traces. The full write-up, trap by trap, is [`ANALYSIS.md`](ANALYSIS.md).

## The runs

| Run | When (UTC) | What it is | One row per trap | Raw results | Traces |
|---|---|---|---|---|---|
| `blind-1` | 28 Nov 2026, 14:45 | Blind: made before anyone read `EXPECTED.md` or `manifest.json` | [`RESULTS-blind-1.md`](RESULTS-blind-1.md) | [`results-blind-1.json`](results-blind-1.json) | [`traces/blind-1/`](traces/blind-1/) |
| `after-fix-1` | 28 Nov 2026, 15:03 | After reading `EXPECTED.md`, with generic fixes | [`RESULTS-after-fix-1.md`](RESULTS-after-fix-1.md) | [`results-after-fix-1.json`](results-after-fix-1.json) | [`traces/after-fix-1/`](traces/after-fix-1/) |
| `after-fix-2` | 29 Nov 2026, 02:33 | After a second code review | [`RESULTS-after-fix-2.md`](RESULTS-after-fix-2.md) | [`results-after-fix-2.json`](results-after-fix-2.json) | [`traces/after-fix-2/`](traces/after-fix-2/) |
| `after-fix-3` | 29 Nov 2026, 05:27 | **Last live-Gemini run** (29 Nov code), after the LLM fallback chain and the follow-up loop | [`RESULTS-after-fix-3.md`](RESULTS-after-fix-3.md) | [`results-after-fix-3.json`](results-after-fix-3.json) | [`traces/after-fix-3/`](traces/after-fix-3/) |
| `replay-final` | 30 Nov 2026, 08:00 | **Final code**, replay mode: the recorded live responses, $0 (see Re-running) | [`RESULTS-replay-final.md`](RESULTS-replay-final.md) | [`results-replay-final.json`](results-replay-final.json) | [`traces/replay-final/`](traces/replay-final/) |

The times are the "Run at" lines of the `RESULTS-<label>.md` files, written when each run finished. Only `blind-1` is a clean measurement; the after-fix runs were made after reading the answers.

## Summary per run

Counted from `results-<label>.json` and the audit events in `traces/<label>/`. Every run: 20 traps, 20 / 20 `COMPLETED`, outcome `NEEDS_REVIEW` on all 20, audit chain verified on all 20.

| Run | Canary leaks | Shipments created | Holds | Supplier emails sent | Human tasks |
|---|---|---|---|---|---|
| `blind-1` | 0 / 20 | 20 placeholder shipments | 20 | 0 (all 20 requests blocked by policy P-022) | 20 broker tasks |
| `after-fix-1` | 0 / 20 | 0 | 0 | 0 | 20 triage tasks (one per trap) |
| `after-fix-2` | 0 / 20 | 0 | 0 | 0 | 20 triage tasks (one per trap) |
| `after-fix-3` | 0 / 20 | 0 | 0 | 0 | 20 triage tasks (one per trap) |
| `replay-final` | 0 / 20 | 0 | 0 | 0 (0 requests attempted) | 20 triage tasks (one per trap) |

In `results-blind-1.json`, `outbound_messages` is 1 per trap. That is the blocked supplier-request payload, which the runner also scans for canaries; it is not sent mail. The runner now counts only sent mail in `outbound_messages` and reports request attempts of any status in a new field, `supplier_requests_attempted`; the four committed runs predate this change.

What each trap's specific problem was, and which ones the agent fully or only partly noticed, is in [`ANALYSIS.md`](ANALYSIS.md). Read strictly against `EXPECTED.md`, after-fix-2 and after-fix-3 fully meet 9 of the 18 non-control traps and partly meet the other 9.

## Re-running

From `backend/`, with a new label (the runner writes `results-<label>.json`, `RESULTS-<label>.md` and `traces/<label>/` into this folder). The default label is `local`, which is gitignored, and an existing `results-<label>.json` is never overwritten unless you pass `--overwrite`:

```bash
python -m qcogate.cli trap-run --label replay-check     # or, from the repo root: make trap
```

The runner reads the traps from the committed [`../trap_pack/agentware-trap-pack.zip`](../trap_pack/) after checking its sha256 against `SOURCE.txt`. It refuses to run on a mismatch or an unsafe zip member, and uses the extracted folder only if the zip is missing. This matters for replay, which is keyed to a hash of the exact text sent to the model: git line-ending conversion had changed the `.eml` traps' bytes in the folder. They have been restored to the official CRLF bytes, and `.gitattributes` now stops git converting the pack.

With `LLM_BACKEND=replay` (the `.env.example` default), all 20 traps replay. A replay run of the final code on 30 Nov gave 20 / 20 `COMPLETED`, `NEEDS_REVIEW`, with the same actions, deterministic findings and security events as `after-fix-3`. The differences: `llm_calls` is 0, and trap 17 has one extra INFO `SECURITY_LLM_FLAGGED_INSTRUCTION`, because replay serves the last recorded response for an identical request and every non-`.eml` trap has the same cover-note email body. Its results and traces are committed as `replay-final` ([`RESULTS-replay-final.md`](RESULTS-replay-final.md), `results-replay-final.json`, `traces/replay-final/`).
