from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text

from app.db import worker_engine


@contextmanager
def worker_lock(key: str) -> Iterator[bool]:
    # Workers have their own timers. One process runs a round so they do not pick the same work
    # and repeat the LMS requests. The session lock is released if the process dies and its
    # connection closes. Autocommit keeps a transaction from sitting idle during HTTP calls.
    with worker_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        acquired = conn.scalar(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), {"key": key})
        try:
            yield bool(acquired)
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key})
