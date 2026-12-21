"""Measure an active-only index in a fresh schema. No application rows are changed."""
import json
import os
import statistics
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from flowguard.postgres import PostgresStore

ROOT = Path(__file__).resolve().parents[1]


def probe(queue):
    times = []
    for _ in range(11):
        with queue._transaction():
            plan = queue._execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + queue._ready_query(),
                                  (10, 10)).fetchone()[0][0]
            selected = queue._execute(queue._ready_query(), (10, 10)).fetchone()
            assert selected[0] == "oldest"
        times.append(plan["Execution Time"])
    return {"median_ms": statistics.median(times), "samples_ms": times,
            "buffers_hit": plan["Plan"]["Shared Hit Blocks"], "plan": plan["Plan"]}


def exercise(dsn):
    schema = "bench_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            scoped = psycopg.conninfo.make_conninfo(dsn, options=f"-csearch_path={schema}")
            queue = PostgresStore(scoped)
            try:
                queue._db.execute("""
                    INSERT INTO events (idempotency_key,event_id,payload_hash,payload,status)
                    SELECT i::text,i::text,'synthetic','{}','done' FROM generate_series(1,30000) i
                """)
                queue._db.execute("""
                    INSERT INTO events (idempotency_key,event_id,payload_hash,payload,status,not_before)
                    VALUES ('future','future','synthetic','{}','pending',20),
                           ('oldest','oldest','synthetic','{}','pending',0),
                           ('newer','newer','synthetic','{}','pending',0)
                """)
                queue._db.execute("ANALYZE events")
                output = {"baseline": probe(queue)}
                for step in ("up", "down"):
                    query = (ROOT / f"migrations/001_active.{step}.sql").read_text()
                    queue._db.execute(query)
                    output[step] = probe(queue)
                assert "flowguard_active_order" in json.dumps(output["up"]["plan"])
                assert "flowguard_active_order" not in json.dumps(output["down"]["plan"])
                print(json.dumps(output, indent=2))
            finally:
                queue.close()
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    exercise(os.environ["FLOWGUARD_DSN"])
