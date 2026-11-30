# Convenience targets. Python commands assume the venv in .venv (Linux/macOS path; on Windows use
# .venv\Scripts\python.exe, or run the commands from README directly).
PY ?= ../.venv/bin/python

.PHONY: up down reset test demo walkaway replay trap verify

up:            ## build and start GreenMail + QCOGate on http://localhost:8000
	docker compose up -d --build

down:
	docker compose down

reset:         ## wipe the sandbox data volume (demo shipments, investigations, audit trail)
	docker compose down -v && docker compose up -d --build

test:          ## full backend test suite (the GreenMail test skips if GreenMail is not running)
	cd backend && $(PY) -m pytest -q

demo:          ## one trigger, hands off: three shipments and a regulation change, against the running stack
	docker compose exec app python -m qcogate.cli demo

walkaway:      ## hold -> ask -> one reminder -> escalate and stop -> late corrected reply (needs short timers in .env)
	docker compose exec app python -m qcogate.cli demo --walkaway

replay:        ## no key, no network: rerun the demo shipments from recorded LLM responses ($0)
	cd backend && LLM_BACKEND=replay LLM_RECORD_DIR=../traces/llm INBOX_MODE=folder MAIL_TRANSPORT=folder \
		$(PY) -m qcogate.cli make-samples wrong_factory injection cans && \
		LLM_BACKEND=replay LLM_RECORD_DIR=../traces/llm INBOX_MODE=folder MAIL_TRANSPORT=folder \
		$(PY) -m qcogate.cli run-once

trap:          ## run the Agentware Trap Pack with the LLM_BACKEND in .env (replay serves recorded responses, $0)
	cd backend && $(PY) -m qcogate.cli trap-run --label local --delay 4 --overwrite

verify:        ## verify the hash-chained audit trail inside the running stack
	docker compose exec app python -m qcogate.cli audit-verify
