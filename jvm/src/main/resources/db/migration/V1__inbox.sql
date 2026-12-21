-- One row per event already applied. The business write and this insert share one transaction.
CREATE TABLE inbox (
    event_id     text PRIMARY KEY,
    topic        text        NOT NULL,
    kafka_part   int         NOT NULL,
    kafka_offset bigint      NOT NULL,
    applied_at   timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE hourly_traffic (
    hour     timestamptz NOT NULL,
    status   int         NOT NULL,
    requests bigint      NOT NULL,
    bytes    bigint      NOT NULL,
    PRIMARY KEY (hour, status)
);
