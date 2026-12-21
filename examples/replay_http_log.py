"""Replay a real web-server access log (Common Log Format) through the retry-abuse detector.

    python examples/replay_http_log.py NASA_access_log_Jul95 [--burst-limit N]

Client = host, body = request line, failed = HTTP status >= 400. A plain log has no idempotency keys, so
this measures the no_backoff and burst signals only; key_churn and key_mismatch need the API (see README).
"""
import argparse
import collections
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from flowguard.abuse import Attempt, RetryAbuseDetector  # noqa: E402

LINE = re.compile(r'^(\S+) \S+ \S+ \[(\d+)/\w+/\d+:(\d+):(\d+):(\d+) [^\]]*\] "(\S+) (\S+)[^"]*" (\d{3})')


def attempts(path):
    for line in open(path, errors="replace"):
        m = LINE.match(line)
        if m:
            host, day, hh, mm, ss, method, url, status = m.groups()
            yield Attempt(host, int(day) * 86400 + int(hh) * 3600 + int(mm) * 60 + int(ss), f"{method} {url}",
                          failed=int(status) >= 400)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--burst-limit", type=int, default=100)
    ap.add_argument("--max-gap", type=float, default=3.0)
    args = ap.parse_args()
    detector = RetryAbuseDetector(burst_limit=args.burst_limit, max_gap=args.max_gap)
    seen = failures = 0
    counts, clients, examples = collections.Counter(), collections.defaultdict(set), {}
    started = time.time()
    for a in attempts(args.log):
        seen += 1
        failures += a.failed
        for s in detector.observe(a):
            counts[s.name] += 1
            clients[s.name].add(s.client)
            examples.setdefault(s.name, s)
    print(f"{seen} requests, {failures} failed, replayed in {time.time() - started:.1f}s")
    for name, n in counts.most_common():
        s = examples[name]
        print(f"{name}: {n} signals from {len(clients[name])} clients, e.g. {s.client}: {s.detail}")


if __name__ == "__main__":
    main()
