# inbox-consumer

A Spring Boot Kafka consumer whose effects are applied once, however often Kafka delivers a record.

## Problem

Kafka commits offsets after the listener returns, so a crash between the database write and the offset commit
redelivers records. Spring Modulith's event publication registry resubmits incomplete events and leaves it to each
listener to cope with duplicates. Debezium's outbox router puts the event id in a header for the same reason.
This consumer does what those leave to the listener: it inserts the event id into an `inbox` table in the same
database transaction as the business write. A duplicate inserts nothing, so it changes nothing.

Records that cannot be parsed are retried twice and then published to `<topic>.DLT` by Spring Kafka's
`DeadLetterPublishingRecoverer`.

## Data

NASA Kennedy Space Center HTTP log, July 1995 (ita.ee.lbl.gov). The first 140,000 lines hold 139,996 well-formed
requests and 4 malformed ones (a stray quote inside the URL, lines 131906 to 132224). The business write is a per-hour,
per-status count of requests and bytes, which a duplicate would inflate.

## Run

```bash
docker compose -f env/compose.yaml up -d db broker     # from the repository root of Raja-Babu-Resume
cd jvm && mvn -q -DskipTests package
LOG=/path/to/NASA_access_log_Jul95 examples/crash_replay.sh NAME true yes
```

`crash_replay.sh NAME INBOX KILL` sends the 140,000 lines twice with the same event ids, starts the consumer,
and with `KILL=yes` stops it with `kill -9` six seconds into the run and starts it again.

## Result (Apple M4 laptop, PostgreSQL 16.16 and Kafka 4.4.0 in Docker, three partitions)

| Run | requests counted | bytes counted | inbox rows |
| --- | --- | --- | --- |
| Expected for 139,996 distinct requests | 139,996 | 3,550,360,925 | 139,996 |
| Inbox off, two passes (control) | 279,992 | 7,100,721,850 | 0 |
| Inbox on, two passes, `kill -9` after 7,006 inbox rows, restart | 139,996 | 3,550,360,925 | 139,996 |

The four malformed lines reached `crash1.DLT` on every pass: 8 records. The dead-letter topic is not deduplicated.
Draining 279,992 messages took 171 s with the inbox off and 155 s with it on, about 1,600 and 1,800 messages per second.
That time includes the producer and a two-second lag poll, so it shows that the inbox did not slow the consumer, not
the consumer's limit.

## Where it stops

- One database transaction per record. Batching would raise throughput and needs the inbox insert to move to a batch upsert.
- The inbox grows by one row per event and has no retention job yet.
- Only database effects are made idempotent. A call to an external service inside the listener would still repeat.
- No distributed tracing and no JMH benchmark of the transaction yet.
