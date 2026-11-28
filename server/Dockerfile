# syntax=docker/dockerfile:1.7
# Two images from one file: `api` (API and report worker, the default) and `agent` (voice agent).
FROM python:3.12-slim AS base-builder
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app


FROM base-builder AS api-builder
# Dependencies first (cached layer), then the project itself. No `agent` extra: API only.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable


FROM base-builder AS agent-builder
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project --extra agent
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --extra agent


FROM python:3.12-slim AS agent
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/blobs && chown app:app /data/blobs
COPY --from=agent-builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/app/.cache/huggingface
WORKDIR /app
USER app
# VAD and turn detector models are baked in: the agent never downloads them at runtime.
RUN python -m mockint.bootstrap.agent_worker download-files
ENV HF_HUB_OFFLINE=1
# The agents SDK serves its health check on 8081.
HEALTHCHECK --interval=15s --timeout=3s --start-period=60s --retries=5 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8081/', timeout=2).status == 200 else 1)"]
CMD ["python", "-m", "mockint.bootstrap.agent_worker", "start"]


# Last stage, so a plain `docker build ./server` still produces the API image.
FROM python:3.12-slim AS api
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/blobs && chown app:app /data/blobs
COPY --from=api-builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app alembic ./alembic
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).status == 200 else 1)"]
CMD ["uvicorn", "--factory", "mockint.bootstrap.api_app:create_app", "--host", "0.0.0.0", "--port", "8000"]
