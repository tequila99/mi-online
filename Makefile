.PHONY: up down logs migrate migration contracts contracts-check check check-server check-web \
	agent-download agent-console agent-devices agent-dev agent-start agent-stop dev dev-stop dev-token latency interview-text worker eval-golden web-dev web-build

SERVER := cd server &&
# Agent tooling runs from the repo root so .env and ./data are shared with docker compose.
AGENT := uv run --project server --extra agent
WEB := cd web &&

export HOST_UID := $(shell id -u)
export HOST_GID := $(shell id -g)

up:
	mkdir -p data/blobs
	docker compose up -d --build --wait
	@curl -fsS http://localhost:8000/api/health && echo
	@curl -fsS -o /dev/null http://localhost:7880 && echo "livekit: ok"
	@curl -fsS -o /dev/null http://localhost:8100/health && echo "speaches: ok"

down:
	docker compose down

logs:
	docker compose logs -f

# Apply DB migrations (the api container does it on start). New one: make migration MSG="add x"
migrate:
	$(SERVER) uv run alembic upgrade head

migration:
	$(SERVER) uv run alembic revision --autogenerate -m "$(MSG)"

# Regenerate the API contract and the TypeScript types derived from it (ADR-001 R5).
contracts:
	$(SERVER) uv run --extra agent python scripts/export_openapi.py
	$(WEB) pnpm run --silent gen:api

# Fails when contracts/openapi.json or web/src/api/schema.d.ts lag behind the server models.
# Regenerates into a temp dir and diffs, so it works regardless of git state.
contracts-check:
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	(cd server && uv run --extra agent python scripts/export_openapi.py "$$tmp/openapi.json" >/dev/null) || exit 1; \
	(cd web && pnpm exec openapi-typescript "$$tmp/openapi.json" -o "$$tmp/schema.d.ts" --silent) || exit 1; \
	stale=0; \
	diff -u contracts/openapi.json "$$tmp/openapi.json" || stale=1; \
	diff -u web/src/api/schema.d.ts "$$tmp/schema.d.ts" || stale=1; \
	if [ $$stale -ne 0 ]; then echo "contracts are stale: run 'make contracts'" >&2; exit 1; fi; \
	echo "contracts: up to date"

check: check-server contracts-check check-web

check-server:
	$(SERVER) uv run --extra agent ruff check .
	$(SERVER) uv run --extra agent ruff format --check .
	$(SERVER) uv run --extra agent mypy src scripts tests
	$(SERVER) uv run --extra agent lint-imports
	$(SERVER) uv run --extra agent pytest -q

# --- voice agent (S1) -------------------------------------------------------
# One-off: VAD and turn detector model files.
agent-download:
	$(AGENT) -m mockint.bootstrap.agent_worker download-files

# Talk to the agent from this terminal (needs libportaudio2). --record keeps session.ogg.
# Pick devices by id or name substring: make agent-console MIC="fifine" SPEAKER="fifine"
agent-console:
	$(AGENT) -m mockint.bootstrap.agent_worker console --record \
		$(if $(MIC),--input-device "$(MIC)") $(if $(SPEAKER),--output-device "$(SPEAKER)")

# List audio devices for MIC= / SPEAKER=
agent-devices:
	$(AGENT) -m mockint.bootstrap.agent_worker console --list-devices

# Agent worker joining LiveKit rooms; connect with `make dev-token` + Agents Playground.
agent-dev:
	$(AGENT) -m mockint.bootstrap.agent_worker dev

# Agent in the background: pid in data/agent.pid, log in data/agent.log. Idempotent.
agent-start:
	@mkdir -p data
	@if [ -f data/agent.pid ] && kill -0 $$(cat data/agent.pid) 2>/dev/null; then echo "agent: already running"; else \
		setsid nohup $(AGENT) -m mockint.bootstrap.agent_worker dev >data/agent.log 2>&1 & echo $$! >data/agent.pid; \
		echo "agent: started, log data/agent.log"; fi

agent-stop:
	-@if [ -f data/agent.pid ]; then kill -- -$$(cat data/agent.pid) 2>/dev/null && echo "agent: stopped"; rm -f data/agent.pid; fi

# Everything for a live session in one command: services, voice agent, web client (Ctrl+C stops the web).
dev: up agent-start
	$(WEB) pnpm run dev

dev-stop: agent-stop down

dev-token:
	@$(AGENT) server/scripts/dev_token.py --with-config

# Usage: make latency SESSIONS="data/blobs/sessions/*/events.jsonl"
latency:
	$(AGENT) server/scripts/latency_report.py $(SESSIONS)

# Interviewer in the terminal, no voice: make interview-text ARGS="--minutes 15 --speed 30"
interview-text:
	$(AGENT) server/scripts/text_interview.py $(ARGS)

# Evaluator worker on the host (the compose `worker` service does the same in Docker).
worker:
	uv run --project server mockint-worker

# Evaluator regression on the golden set, with the real models (costs OpenRouter requests).
eval-golden:
	$(AGENT) server/scripts/eval_golden.py $(ARGS)

# Web client with hot reload on http://localhost:9000 (proxies /api to localhost:8000).
web-dev:
	$(WEB) pnpm run dev

web-build:
	$(WEB) pnpm run build

check-web:
	$(WEB) pnpm run lint
	$(WEB) pnpm run typecheck
	$(WEB) pnpm run test
