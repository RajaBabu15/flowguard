"""Kill a Celery worker and lose messages on purpose, then check that every event finished once.

Needs a disposable empty PostgreSQL database, RabbitMQ and MongoDB:
FLOWGUARD_DSN, FLOWGUARD_BROKER and FLOWGUARD_MONGO. Prints one JSON object.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from flowguard.api import create_app
from flowguard.evals import Decision
from flowguard.history import History
from flowguard.postgres import PostgresStore
from flowguard.tasks import create_tasks

EVENTS, LOST, WORKERS, LEASE = 300, 20, 3, 3.0
DSN, BROKER, MONGO = (os.environ[name] for name in ("FLOWGUARD_DSN", "FLOWGUARD_BROKER", "FLOWGUARD_MONGO"))


class SlowSystem:
    """Stands in for a model call, so that a kill lands in the middle of an event."""

    def decide(self, text: str) -> Decision:
        time.sleep(0.03)
        return Decision(category="shipping", needs_human=False)


app = create_tasks(BROKER, lambda: PostgresStore(DSN), SlowSystem, lambda: History(MONGO), sweep_seconds=1.0, lease_seconds=LEASE)


def start(*args):
    return subprocess.Popen([sys.executable, "-m", "celery", "-A", "celery_drill", *args, "--loglevel=WARNING"],
                            cwd=Path(__file__).parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(condition, seconds):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise TimeoutError(condition.__name__)
        time.sleep(0.05)


def index_plan():
    """Documents read for the same query with and without the index, on synthetic documents."""
    events = History(MONGO, "flowguard_plan").events
    events.drop()
    events.insert_many({"_id": i, "status": "dead" if i % 1000 == 0 else "done", "updated": i} for i in range(30_000))
    read = lambda: events.database.command(
        "explain", {"find": "events", "filter": {"status": "dead"}, "sort": {"updated": -1}, "limit": 20}, verbosity="executionStats",
    )["executionStats"]["totalDocsExamined"]
    without = read()
    events.create_index([("status", 1), ("updated", -1)])
    result = {"documents": 30_000, "examined_without_index": without, "examined_with_index": read()}
    events.database.client.drop_database("flowguard_plan")
    return result


def main():
    store, history = PostgresStore(DSN), History(MONGO)
    assert store.count() == 0, "use an empty disposable database"
    history.events.delete_many({})
    app.control.purge()
    published = []
    client = TestClient(create_app(store, wake=lambda event_id: published.append(event_id) or len(published) <= LOST or app.wake(event_id)))
    processes = [start("worker", "--pool=solo", "--without-gossip", "--without-mingle", "-n", f"drill{i}@%h") for i in range(WORKERS)]
    processes.append(start("beat", "--schedule=/tmp/flowguard-drill-beat"))
    try:
        began = time.monotonic()
        for i in range(EVENTS):
            for _ in range(2):  # every client request is sent twice
                assert client.post("/events", json={"text": f"ticket {i}"}, headers={"Idempotency-Key": f"drill-{i}"}).status_code == 202
        wait(lambda: store.count_by_status().get("done", 0) >= EVENTS // 3, 40)
        processes[0].send_signal(signal.SIGKILL)
        wait(lambda: store.count_by_status() == {"done": EVENTS}, 60)
        took = time.monotonic() - began
        wait(lambda: history.events.count_documents({"status": "done"}) == EVENTS, 20)
    finally:
        for process in processes:
            process.kill()

    rows = store._execute("SELECT event_id, attempts FROM events").fetchall()
    finished = [sum(step["kind"] == "done" for step in store.get(event_id)["audit"]) for event_id, _ in rows]
    copies = {row["_id"]: row["steps"] for row in history.events.find()}
    assert finished == [1] * EVENTS, "an event finished more than once"
    assert all(copies[event_id] == store.get(event_id)["audit"] for event_id, _ in rows), "history differs from SQL"
    print(json.dumps({
        "requests": 2 * EVENTS, "events": len(rows), "finished_once": sum(n == 1 for n in finished),
        "messages_never_sent": LOST, "workers_killed": 1, "events_taken_over": sum(attempts > 1 for _, attempts in rows),
        "history_equal_to_sql": len(copies), "seconds": round(took, 1), "mongo_index": index_plan(),
    }, indent=2))


if __name__ == "__main__":
    main()
