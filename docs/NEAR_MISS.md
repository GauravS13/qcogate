# My safety checks hid a broken agent: near misses from building QCOGate

*By Team Ashtavinayak. Written for The Near Miss side quest, Agentware 2026. Tagging @HackathonRaptors.*

QCOGate is an unattended import-compliance agent for Indian importers who deal with BIS Quality Control Orders (QCOs). A supplier email lands in a sandbox inbox. An LLM with no tools extracts fields, and each value must come with a verbatim quote. Grounding code drops any value whose quote is not in the visible document text. Deterministic rules then check the real Gazette orders and the real BIS licensee list (3,239 rows), including whether the licence covers the right factory. Policy-gated actions can hold the shipment, open a broker task, or send a templated request to the supplier contact in master data.

The theme was "an agent you can walk away from, then prove it knows when to stop." Most of what I learned came from the times it nearly did the wrong thing, or looked fine while being broken.

## 1. My safety checks hid a broken agent

This is three near misses that turned out to be one.

**Run 1: everything failed.** The first live run against Gemini (free tier, gemini-3.1-flash-lite) failed every investigation. The model returned `instruction_like_text` as a `{"value": ...}` object instead of a list. My prompt showed `{value, quote}` objects everywhere, so the model copied that shape. The system failed closed: status FAILED, no assessment, no actions. That was correct behaviour, but nothing worked. The fix was a tolerant pre-validation coercion. It cannot fabricate a quote, and a value without a quote is still discarded by grounding.

**Run 2: it "worked", and was wrong.** The second run completed, but every document was classified as OTHER. Gemini had wrapped `doc_type` in `{value, quote}`. The purchase order, invoice and bill of lading were reported as missing even though they were attached. Because the rules fail closed, this produced NEEDS_REVIEW and not a wrong pass. That is the safe result, and it is also the problem. A silent extraction failure looked like an agent being cautious. If I had only checked that the agent never passed a bad shipment, I would have shipped this. The fix was to unwrap the value, and to add a deterministic heading classifier as a cross-check. When the two disagree, the agent raises a DOC_TYPE_CONFLICT finding.

**Run 3: the model cried wolf.** The LLM flagged a harmless footer, "SYNTHETIC DEMO DOCUMENT - not a real transaction", as a prompt injection. Left alone, that would have blocked every COMPLIANT outcome. The fix: an LLM flag blocks only when the flagged text contains an imperative. The deterministic detectors (regex plus hidden-text detection) stay authoritative.

**Lesson.** Failing closed is necessary, but it does not show the agent works. A fail-closed agent that outputs "needs review" for everything passes every safety test. Track the rate of cautious outcomes, and add independent cross-checks (here, a deterministic classifier next to the LLM) so that a degraded extractor shows up as a disagreement and not as caution. Also test that the safety checks are not too strict.

## 2. I nearly encoded the wrong law

While researching, I followed the BIS link to what was labelled the original order. It was a different order with an identical title: S.O. 1661(E), Ministry of Steel, stainless steel. Separately, a secondary source (SGS) gave the Second Order's date as 16 Oct 2026. The Gazette itself says 13 Oct 2026.

I caught both by reading the primary text. The Second Order is S.O. 5624(E). It made wrought aluminium utensils (IS 1660:2024) mandatory immediately and deferred aluminium beverage cans (IS 14407:2023) to 1 Apr 2027.

**Lesson.** Key rules on the S.O. number plus the IS number, never on a title. Read the primary document, and treat summaries as leads.

## 3. The kill switch that could not reliably kill

A code review found two problems. The kill switch ran on a worker thread, because FastAPI runs sync endpoints in a thread pool, so `task.cancel()` was not thread-safe and in-flight LLM calls could keep running. Also, a cancelled hold was never retried, so the shipment was left un-held. That is fail-open, in the one place it matters.

The fixes were an async endpoint, a persisted kill flag, and retry rules. One rule matters most: a supplier email is never re-sent when its outcome is unknown. A duplicate email to a supplier is a real-world side effect, and a missing hold is a missed control, so the two failures needed different retry policies.

**Lesson.** A stop button is part of the agent and needs the same review as the rest. Check which thread it runs on and what state it leaves behind. Define retry rules per action, based on what a repeat would cost.

## 4. A display name that spoofed the sender

An email with the From header `"export@brightpan.sandbox.test" <attacker@evil.example>` passed the sender check, because my regex took the first `@` it found. I replaced it with `parseaddr`. An unrecognised sender can no longer get a shipment held or a supplier emailed by quoting a PO number.

**Lesson.** The agent's inputs include metadata, not just the document body. Parse addresses with a real parser, and decide that an unknown sender gets no actions.

## 5. Verified status that could be forged

A hostile regulation file could claim "verified" by citing the sha256 of a genuine Gazette PDF while changing the dates inside the record. The hash proved only that a real PDF existed somewhere. The fix: a record counts as verified only if its rule fingerprint (S.O., date, supersessions, standards and dates) matches a curated reading of that exact PDF.

**Lesson.** A hash of a source does not authenticate a claim about that source. Compare the claims themselves.

## What I'd tell other agent builders

- Failing closed is not the same as working. Measure how often the agent says "needs review", and investigate a rise.
- Add a deterministic cross-check next to every LLM extraction that matters, and raise a finding when they disagree.
- Make the LLM prove its answers: a verbatim quote for each value, checked by code, and drop what fails.
- Let LLM flags escalate only with a deterministic condition attached. Do not let them be the sole blocker or the sole all-clear.
- Test against the real model and the real services. The shape of a model's output changed between prompts, and tests with mocks did not catch it.
- Review the kill switch for threading, persisted state, and what it leaves half-done.
- Set retry rules per action. Never repeat an irreversible side effect when the first outcome is unknown.
- Key rules on identifiers, not titles, and read the primary source.
- Treat sender, headers, and file metadata as untrusted input.

QCOGate, with code and the demo run: https://github.com/GauravS13/qcogate

Thanks to @HackathonRaptors for the prompt.
