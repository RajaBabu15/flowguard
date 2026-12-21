package dev.flowguard.inbox;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** One request from a Common Log Format line. Bytes of "-" count as zero. */
record AccessLine(Instant hour, int status, long bytes) {
    private static final Pattern CLF = Pattern.compile(
            "^\\S+ \\S+ \\S+ \\[([^\\]]+)] \"[^\"]*\" (\\d{3}) (\\d+|-)\\s*$");
    private static final DateTimeFormatter TS =
            DateTimeFormatter.ofPattern("dd/MMM/yyyy:HH:mm:ss Z", Locale.ENGLISH);

    static AccessLine parse(String line) {
        Matcher m = CLF.matcher(line);
        if (!m.matches()) {
            throw new IllegalArgumentException("not a common log line");
        }
        Instant hour = OffsetDateTime.parse(m.group(1), TS).toInstant().truncatedTo(ChronoUnit.HOURS);
        long bytes = m.group(3).equals("-") ? 0 : Long.parseLong(m.group(3));
        return new AccessLine(hour, Integer.parseInt(m.group(2)), bytes);
    }
}
