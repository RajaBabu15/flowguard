"""How long does a client wait when RabbitMQ is dead, or accepts connections and never answers?

Needs the celery extra, uvicorn and httpx. No broker, database server or container: events go to SQLite in memory.
    python examples/broker_outage.py            500 requests, one after another, for each kind of outage
"""
import json
import logging
import socket
import statistics
import threading
import time

import httpx
import uvicorn

from flowguard.api import create_app
from flowguard.store import EventStore
from flowguard.tasks import create_tasks


def silent_broker():
    """Accepts every connection and says nothing. Returns its port and the open sockets, which must stay referenced."""
    server, held = socket.create_server(("127.0.0.1", 0), backlog=512), []
    threading.Thread(target=lambda: [held.append(server.accept()) for _ in iter(int, 1)], daemon=True).start()
    return server.getsockname()[1], held


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def outage(broker_port, requests=500):
    store, port = EventStore(), free_port()
    tasks = create_tasks(f"amqp://guest:guest@127.0.0.1:{broker_port}//", lambda: store, lambda: None)
    server = uvicorn.Server(uvicorn.Config(create_app(store, wake=tasks.wake), port=port, log_level="critical"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    ms = []
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
        for i in range(requests):
            start = time.perf_counter()
            client.post("/events", json={"ticket": i}, headers={"Idempotency-Key": f"key-{i}"}).raise_for_status()
            ms.append(1000 * (time.perf_counter() - start))
    kept = store.ready(time.time())
    server.should_exit = True
    assert kept == requests, f"{requests - kept} events lost"
    return {"requests": requests, "median_ms": round(statistics.median(ms), 1), "worst_ms": round(max(ms), 1), "events_kept_for_sweep": kept}


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    hung, held = silent_broker()
    print(json.dumps({"broker_dead": outage(free_port()), "broker_hung": outage(hung)}, indent=2))
