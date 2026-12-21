package dev.flowguard.inbox;

import java.io.BufferedReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringSerializer;

/**
 * Sends the first N lines of an access log, as many times as asked. A line's event id is its line number,
 * so every pass redelivers the same ids, as a relay does after a crash.
 * Usage: java -cp app.jar dev.flowguard.inbox.Replay LOG TOPIC LINES PASSES
 */
public class Replay {
    public static void main(String[] a) throws Exception {
        Path log = Path.of(a[0]);
        String topic = a[1];
        long lines = Long.parseLong(a[2]);
        int passes = Integer.parseInt(a[3]);
        try (var p = new KafkaProducer<String, String>(Map.of(
                "bootstrap.servers", "localhost:9092", "acks", "all", "enable.idempotence", "true",
                "linger.ms", "20", "batch.size", "65536"), new StringSerializer(), new StringSerializer())) {
            for (int pass = 0; pass < passes; pass++) {
                try (BufferedReader r = Files.newBufferedReader(log, StandardCharsets.ISO_8859_1)) {
                    String s;
                    for (long n = 1; n <= lines && (s = r.readLine()) != null; n++) {
                        var rec = new ProducerRecord<String, String>(topic, null, "nasa95:" + n, s);
                        rec.headers().add("event-id", ("nasa95:" + n).getBytes(StandardCharsets.UTF_8));
                        p.send(rec);
                    }
                }
                p.flush();
                System.out.println("pass " + (pass + 1) + " sent " + lines + " lines");
            }
        }
    }
}
