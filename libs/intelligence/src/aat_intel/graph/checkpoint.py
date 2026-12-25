"""PostgreSQL checkpointer for the analysis graph (docs/04 §4).

LangGraph stores one checkpoint per graph step in its own tables
(`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`
in the `public` schema). `thread_id` is the graph_run_id, so a crashed run can
be resumed and every step of every run stays auditable.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool


def psycopg_conninfo(database_url: str) -> str:
    """Convert a SQLAlchemy URL (`postgresql+psycopg://...`) to a libpq conninfo string."""
    for prefix in ("postgresql+psycopg://", "postgresql+psycopg2://"):
        if database_url.startswith(prefix):
            return "postgresql://" + database_url[len(prefix) :]
    return database_url


@contextmanager
def postgres_checkpointer(conninfo: str) -> Iterator[PostgresSaver]:
    """Open a small connection pool, run LangGraph's idempotent setup, yield the saver."""
    pool = ConnectionPool(
        conninfo=psycopg_conninfo(conninfo),
        min_size=1,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0},
        open=True,
    )
    try:
        saver = PostgresSaver(cast(Any, pool))
        saver.setup()
        yield saver
    finally:
        pool.close()
