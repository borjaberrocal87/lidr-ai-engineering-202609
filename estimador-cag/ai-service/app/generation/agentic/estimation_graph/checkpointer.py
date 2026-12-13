"""Postgres checkpointer wiring for the estimation graph (Session 13, Level 2).

The graph persists state per ``thread_id`` in the SAME project Postgres that holds
the pgvector embeddings — the checkpointer creates its own tables
(``checkpoints``, ``checkpoint_writes``, ``checkpoint_blobs``) and coexists with
them. No new infrastructure and no Alembic migration.

LangGraph's ``AsyncPostgresSaver`` is built on **psycopg3 (async)**, so it wants a
plain libpq DSN (``postgresql://user:pass@host/db``) — NOT the SQLAlchemy
``postgresql+psycopg://`` / ``+asyncpg`` forms. ``saver_conninfo`` derives it from
the single ``database_url`` by stripping the driver token, mirroring
``_async_database_url`` in ``app/foundation/persistence/database.py``.

Live-session change (Sesión 13): el flujo PAUSA en dos gates humanos y puede
quedarse minutos o días antes de reanudarse. Una conexión única de larga vida
(``from_conn_string`` del pre-ejercicio) puede caer por el servidor o un NAT
durante ese idle, y el resume chocaría con un socket muerto. Respaldamos el saver
con un ``AsyncConnectionPool``: valida/reconecta conexiones al sacarlas, así un
resume días después obtiene una conexión viva. El saver necesita cada conexión en
``autocommit``, con los prepares de servidor apagados y un ``dict_row`` — los
mismos kwargs que fijaba ``from_conn_string``, pasados aquí por el pool.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings, get_settings

log = structlog.get_logger(__name__)

# El AsyncPostgresSaver requiere conexiones con esta forma (espeja from_conn_string).
_CONNECTION_KWARGS: dict[str, Any] = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}
_POOL_MIN_SIZE = 1
_POOL_MAX_SIZE = 10
# El pool reintenta hasta este tope al abrir. Sin Postgres el arranque no debe
# quedarse colgado: falla rápido y el lifespan deja el grafo deshabilitado (503).
# En pytest el tope es aún menor para no penalizar cada fixture.
_OPEN_TIMEOUT = 0.5 if "PYTEST_VERSION" in os.environ else 10.0


def saver_conninfo(settings: Settings | None = None) -> str:
    """Return a plain libpq DSN for ``AsyncPostgresSaver`` from ``database_url``.

    ``postgresql+psycopg://…`` / ``postgresql+asyncpg://…`` → ``postgresql://…``.
    """
    url = (settings or get_settings()).database_url
    if "+psycopg" in url:
        return url.replace("+psycopg", "")
    if "+asyncpg" in url:
        return url.replace("+asyncpg", "")
    return url


@asynccontextmanager
async def open_checkpointer(
    settings: Settings | None = None,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a pooled ``AsyncPostgresSaver`` over the project Postgres and set it up.

    ``setup()`` is idempotent — it creates the checkpointer tables on first run and
    is a no-op afterwards — so calling it on every startup is safe. Use as an async
    context manager (entered in the app lifespan) so the pool is closed on shutdown.
    The pool reconnects dropped connections, so a resume after a long human pause
    always gets a live connection.
    """
    conninfo = saver_conninfo(settings)
    pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]] = AsyncConnectionPool(
        conninfo=conninfo,
        min_size=_POOL_MIN_SIZE,
        max_size=_POOL_MAX_SIZE,
        kwargs=_CONNECTION_KWARGS,
        open=False,
    )
    await pool.open(wait=True, timeout=_OPEN_TIMEOUT)
    try:
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        log.info("graph.checkpointer_ready", pool_max=_POOL_MAX_SIZE)
        yield checkpointer
    finally:
        await pool.close()
