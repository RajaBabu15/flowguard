# flowguard

A backend for AI workflows that have to be safe to retry and easy to audit. It takes support tickets in over HTTP, processes each one once, lets a model sort it, and sends anything risky to a person.

What exists:

- `POST /events` with an `Idempotency-Key`: a retried request is stored once.
- A worker with leases, retries with backoff, a dead-letter state and an audit log.
- A model-backed system (local Ollama) whose escalation rule is applied in code, not by the model.
- A review step over HTTP: a person can accept, correct or resolve a decision; the model's original is kept.
- An eval harness with 109 hand-written tickets, a keyword baseline to beat, and a gate that fails when scores drop.

Design is in [docs/design.md](docs/design.md). Cases, results and the error analysis are in [docs/evals.md](docs/evals.md).

- The JVM side of the same retry problem lives in [inbox-consumer](https://github.com/RajaBabu15/inbox-consumer): a Spring Boot Kafka consumer that applies each record once with a transactional inbox table.

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
PYTHONPATH=src .venv/bin/python -m flowguard.evals
PYTHONPATH=src .venv/bin/python -m flowguard.evals --system ollama --model qwen2.5:7b
```

`uvicorn` is not a declared dependency; install it to serve the API with `uvicorn --factory flowguard.api:create_app`.

## Where it stops

- No retrieval or tool use. Reviews exist over HTTP, but there is no screen for reviewers and no assignment of a case to a named agent.
- No default worker command: pass your own store and system to `create_tasks` (see `examples/celery_drill.py`).
- Only a local Ollama provider has been run.
- The cases are small (109 across four files) and labelled by one person.
- SQLite behind one lock suits one process.
- Tests ran on Python 3.15 only; the declared minimum, 3.12, is untested.

## Concurrent queue and synthetic ingestion

Install with `pip install -e '.[dev,postgres]'`. Run `python examples/queue_race.py` for SQLite. Set FLOWGUARD_DSN to a disposable empty PostgreSQL database to exercise both stores. Each invocation inserts records, so use a fresh database each time. Supply a PostgresStore instance to create_app and give each worker a separate connection. Close the store when finished.

PostgreSQL claims use row locks with SKIP LOCKED. Attempt numbers fence stale writers after a reclaim. A disconnect after claiming is simulated by closing the connection. This does not guarantee exactly-once external effects. The benchmark times claim plus completion on 120 events after a locked-head probe, a six-client idempotency race and one lease recovery.

Run `python examples/fhir_replay.py` to reconcile three synthetic FHIR R4 resources against a fixed reference graph. It models immutable local references, duplicates, missing targets and replay. It does not implement clinical validation, version updates or a FHIR server.

The probe holds the oldest ready row for at least 100 ms. PostgreSQL must return the second event while the lock is held. SQLite serializes writers and returns the oldest after release. Output includes the query plan and elapsed claim time, including scheduling and database work. Compare only within the reported local environment. This is a contention demonstration, not a capacity estimate.

## Celery workers on RabbitMQ, history in MongoDB

Install with `pip install -e '.[dev,postgres,celery]'`. `flowguard.tasks.create_tasks` returns a Celery app. Pass its `wake` to `create_app`, and the API sends a message after each new event is committed and the response is sent.

- **PostgreSQL decides, RabbitMQ wakes.** A message carries no work, only "look now". A repeated message finds nothing to claim.
- **Messages may be lost.** A `sweep` task, run by Celery beat, sends new messages for events that are due or whose lease ran out, and never more than are missing from the queue. If the broker is down, the event stays for the sweep.
- **Requests never touch the broker.** One background thread sends the messages from a queue in memory. It drops them when the broker is dead or hangs, because they are only hints.
- **Workers may die.** Late acknowledgement returns the message, the lease returns the event, and the attempt number stops the old worker from writing.
- **MongoDB holds a copy for reading.** One document per event with its steps embedded, because they are few and read together. A copy with fewer steps never replaces one with more.

`examples/celery_drill.py` needs a disposable PostgreSQL database, RabbitMQ and MongoDB. It sends 600 requests for 300 events, drops the first 20 messages and kills one of three workers with SIGKILL.

| Check | Result, six runs on one laptop |
|---|---|
| Events finished exactly once | 300 of 300 |
| Killed worker's event taken over | 1 in five runs; in one the kill landed between events |
| MongoDB history equal to PostgreSQL | 300 of 300 |
| Same drill without the sweep, one run | 13 events never finish |
| Documents read for the 20 newest dead events of 30,000 synthetic ones | 30,000 without the index, 20 with it |

`examples/broker_outage.py` needs the `celery` extra, `uvicorn` and `httpx`, and no server. It posts 500 events, one after another, while the broker is dead and then while it accepts connections and never answers.

| How the message is sent | Broker dead | Broker hangs |
|---|---|---|
| Inside the request (03d2ba2) | 6 s for every request | not measured |
| After the response, on the server's threads (79a2247) | request 41 of 45 waits 6 s | one of 45 waits 4 s |
| From one thread of its own (now) | worst of 500: 8.9 ms | worst of 500: 1.8 ms |

The middle row looked fixed with 30 requests. The server has 40 threads for this work, and each waiting message holds one.

"Once" means one recorded result. A system that calls an outside service can still call it twice when a worker dies after the call. Limits: one machine, a 30 ms stand-in for the model, classic queue on one broker node.

## Active queue index

Run `python examples/queue_plan.py` with FLOWGUARD_DSN and schema creation privileges in a disposable database. It creates and drops a unique schema. The [sample plan](docs/queue-plan.json) contains 11 EXPLAIN ANALYZE measurements per phase, with 30,000 completed events and three pending events, including one scheduled for later. The partial index reduced reported shared buffer hits from 445 to 3 for this query. Removing it restored 445. These warm-cache plans do not measure end-to-end latency or write overhead.

Apply migrations/001_active.up.sql once, in autocommit mode, after the PostgreSQL schema exists. Check pg_index.indisvalid and EXPLAIN before relying on the new index. Use migrations/001_active.down.sql to roll back or remove an invalid build before retrying. Both commands run concurrently outside a transaction. The index favors queues with a small active fraction.

The synthetic reference example commits event, audit entry and outgoing links together. Unresolved references are anti-joined against accepted resources after each reopen. It rejects conflicting versions, wrong target types and non-local references within this subset.

## Retry abuse

`flowguard.abuse.RetryAbuseDetector` watches each client's recent attempts and reports four signals: `no_backoff` (retries after a failure that do not slow down), `key_churn` (the same body under new idempotency keys), `key_mismatch` (one key reused for different bodies) and `burst` (a sliding-window flood). `create_app` runs it in shadow mode: signals are recorded at `GET /abuse/signals` and nothing is rejected. Pass `enforce=True` to answer 429.

Replayed on a real access log of 1,891,707 requests (the July 1995 NASA web server trace, 10,975 of them failures; 4 s on a laptop): with fast retries defined as a gap of at most 3 s, 49 `no_backoff` signals from 32 clients, and one client sending 51 requests in 10 s. Loosening the gap to 10 s gives 103 signals from 81 clients, which mostly catches people refreshing a broken link, so the default is 3 s. The log has no idempotency keys, so `key_churn` and `key_mismatch` are exercised through the API only:

```bash
python examples/replay_http_log.py access_log --burst-limit 50 --max-gap 3
```

The thresholds were chosen by reading that one log. They are a starting point, not tuned on labelled abuse.
