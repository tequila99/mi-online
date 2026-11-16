.PHONY: up down logs contracts contracts-check check check-server check-web

SERVER := cd server &&
WEB := cd web &&

export HOST_UID := $(shell id -u)
export HOST_GID := $(shell id -g)

up:
	mkdir -p data/blobs
	docker compose up -d --build --wait
	@curl -fsS http://localhost:8000/api/health && echo
	@curl -fsS -o /dev/null http://localhost:7880 && echo "livekit: ok"

down:
	docker compose down

logs:
	docker compose logs -f

# Regenerate the API contract and the TypeScript types derived from it (ADR-001 R5).
contracts:
	$(SERVER) uv run python scripts/export_openapi.py
	$(WEB) pnpm run --silent gen:api

# Fails when contracts/openapi.json or web/src/api/schema.d.ts lag behind the server models.
# Regenerates into a temp dir and diffs, so it works regardless of git state.
contracts-check:
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	(cd server && uv run python scripts/export_openapi.py "$$tmp/openapi.json" >/dev/null) || exit 1; \
	(cd web && pnpm exec openapi-typescript "$$tmp/openapi.json" -o "$$tmp/schema.d.ts" --silent) || exit 1; \
	stale=0; \
	diff -u contracts/openapi.json "$$tmp/openapi.json" || stale=1; \
	diff -u web/src/api/schema.d.ts "$$tmp/schema.d.ts" || stale=1; \
	if [ $$stale -ne 0 ]; then echo "contracts are stale: run 'make contracts'" >&2; exit 1; fi; \
	echo "contracts: up to date"

check: check-server contracts-check check-web

check-server:
	$(SERVER) uv run ruff check .
	$(SERVER) uv run ruff format --check .
	$(SERVER) uv run mypy src scripts tests
	$(SERVER) uv run lint-imports
	$(SERVER) uv run pytest -q

check-web:
	$(WEB) pnpm run lint
	$(WEB) pnpm run typecheck
	$(WEB) pnpm run test
