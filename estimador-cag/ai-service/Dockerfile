# syntax=docker/dockerfile:1

# ---------- Builder: resuelve dependencias con uv ----------
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY frontend ./frontend

# ---------- Test: dev deps + pytest ----------
FROM builder AS test

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen

# Copia el proyecto completo para poder validar también la estructura
COPY . .

CMD ["uv", "run", "--no-sync", "pytest", "-v"]

# ---------- Runtime: imagen final mínima ----------
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --create-home app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/app /app/app
COPY --from=builder --chown=app:app /app/frontend /app/frontend
# Sesión 6 — ingesta: datos semilla, catálogo y migraciones Alembic.
COPY --chown=app:app data ./data
COPY --chown=app:app evals ./evals
# Sesión 16 — harness de evaluación (golden set + run_eval + dashboard).
COPY --chown=app:app eval ./eval
COPY --chown=app:app alembic ./alembic
COPY --chown=app:app alembic.ini ./alembic.ini
COPY --chown=app:app scripts ./scripts

USER app

EXPOSE 8000 8501

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
