"""Exercise a disposable queue. Supply an empty PostgreSQL schema via FLOWGUARD_DSN."""
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from flowguard.store import EventStore, LeaseLost


def exercise(factory):
    store = factory()
    assert store.count() == 0, "use an empty disposable database"
    workers = [factory() for _ in range(6)]
    result = {"category": "shipping", "needs_human": False}
    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        barrier = Barrier(len(workers))

        def submit(db):
            barrier.wait(timeout=10)
            return db.accept("race", {"ticket": 0}, now=1)

        submissions = list(pool.map(submit, workers))
        assert sum(not row.replayed for row in submissions) == 1
        assert len({row.event_id for row in submissions}) == 1
        lost = store.claim(2, 1, 3)
        store.close()  # disconnect before completing
        store = factory()
        replacement = store.claim(4, 1, 3)
        assert replacement.event_id == lost.event_id and replacement.attempt == 2
        try:
            store.complete(lost.event_id, lost.attempt, "done", result, 4)
        except LeaseLost:
            pass
        else:
            raise AssertionError("stale attempt committed")
        store.complete(replacement.event_id, replacement.attempt, "done", result, 4)
        ids = [store.accept(str(i), {"ticket": i}).event_id for i in range(120)]

        def drain(db):
            barrier.wait(timeout=10)
            timings = []
            while True:
                start = time.perf_counter_ns()
                item = db.claim(time.time(), 60, 3)
                if item is None:
                    return timings
                db.complete(item.event_id, item.attempt, "done", result, time.time())
                timings.append((time.perf_counter_ns() - start) / 1e6)

        samples = sorted(t for batch in pool.map(drain, workers) for t in batch)
    assert len(samples) == len(ids)
    for key in [lost.event_id, *ids]:
        row = store.get(key)
        assert row["status"] == "done"
        assert sum(a["kind"] == "done" for a in row["audit"]) == 1
    print(json.dumps(dict(store=type(store).__name__, verified=len(ids)+1,
                          median_ms=samples[60], p99_ms=samples[118])))
    for db in [store, *workers]:
        db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(lambda: EventStore(str(Path(tmp) / "queue.db")))
        if os.getenv("FLOWGUARD_DSN"):
            from flowguard.postgres import PostgresStore
            exercise(lambda: PostgresStore(os.environ["FLOWGUARD_DSN"]))
