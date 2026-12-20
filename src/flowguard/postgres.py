"""One independent connection per worker. All mutations include their audit write."""
import threading
from contextlib import contextmanager

import psycopg

from .store import EventStore, SCHEMA

DDL = (SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
       .replace(" REAL ", " DOUBLE PRECISION ")
       .replace("idempotency_key TEXT PRIMARY KEY", "rowid BIGSERIAL UNIQUE, idempotency_key TEXT PRIMARY KEY"))


class PostgresStore(EventStore):
    _claim_lock = " FOR UPDATE SKIP LOCKED"
    _row_lock = " FOR UPDATE"

    def __init__(self, dsn: str):
        self._lock = threading.Lock()
        self._db = psycopg.connect(dsn, autocommit=True)
        with self._transaction():
            self._db.execute("SELECT pg_advisory_xact_lock(641302)")
            self._db.execute(DDL)

    @contextmanager
    def _transaction(self, write=True):
        with self._lock, self._db.transaction():
            if not write:
                self._db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield

    def _execute(self, sql, params=()):
        # Shared SQL statements use only positional placeholders.
        return self._db.execute(sql.replace("?", "%s"), params)
