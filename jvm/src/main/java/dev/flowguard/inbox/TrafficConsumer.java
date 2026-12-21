package dev.flowguard.inbox;

import java.nio.charset.StandardCharsets;
import java.sql.Timestamp;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.header.Header;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

@Component
class TrafficConsumer {
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final boolean inbox;

    TrafficConsumer(JdbcTemplate db, TransactionTemplate tx, @Value("${app.inbox.enabled}") boolean inbox) {
        this.db = db;
        this.tx = tx;
        this.inbox = inbox;
    }

    @KafkaListener(topics = "${app.topic}")
    void on(ConsumerRecord<String, String> rec) {
        AccessLine line = AccessLine.parse(rec.value());   // a bad line throws and goes to the dead-letter topic
        tx.executeWithoutResult(status -> {
            if (inbox && !firstDelivery(rec)) {
                return;
            }
            db.update("""
                    INSERT INTO hourly_traffic (hour, status, requests, bytes) VALUES (?, ?, 1, ?)
                    ON CONFLICT (hour, status)
                    DO UPDATE SET requests = hourly_traffic.requests + 1, bytes = hourly_traffic.bytes + EXCLUDED.bytes
                    """, Timestamp.from(line.hour()), line.status(), line.bytes());
        });
    }

    /** True when this event id was not applied before. The row commits or rolls back with the counter update. */
    private boolean firstDelivery(ConsumerRecord<String, String> rec) {
        Header h = rec.headers().lastHeader("event-id");
        if (h == null) {
            throw new IllegalArgumentException("event-id header missing");
        }
        return db.update("""
                INSERT INTO inbox (event_id, topic, kafka_part, kafka_offset) VALUES (?, ?, ?, ?)
                ON CONFLICT (event_id) DO NOTHING
                """, new String(h.value(), StandardCharsets.UTF_8), rec.topic(), rec.partition(), rec.offset()) == 1;
    }
}
