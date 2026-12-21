"""Retry-abuse signals over a stream of request attempts.

A retry is normal. Abuse is a retry that ignores the failure it answers: it comes back at the same pace, it
dresses the same body in fresh idempotency keys, it reuses one key for different bodies, or it floods. Each
signal looks at one client's recent attempts, so state is small and old entries are dropped. The detector only
reports; the caller decides whether to log (shadow mode) or reject.
"""
from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Attempt:
    client: str
    at: float
    payload: str            # hash of the body, or the URL for a plain HTTP log
    key: str | None = None  # idempotency key, when the client sent one
    failed: bool = False    # the server answered this attempt with an error


@dataclass(frozen=True)
class Signal:
    name: str  # no_backoff | key_churn | key_mismatch | burst
    client: str
    at: float
    detail: str


class _Chain:
    __slots__ = ("last_at", "last_failed", "gaps", "keys", "flagged_backoff", "flagged_churn")

    def __init__(self):
        self.last_at = 0.0
        self.last_failed = False
        self.gaps: list[float] = []
        self.keys: dict[str, float] = {}
        self.flagged_backoff = self.flagged_churn = False


class RetryAbuseDetector:
    def __init__(self, burst_limit=100, burst_window=10.0, retry_window=30.0,
                 retries_to_flag=3, backoff_ratio=1.5, churn_keys=3, max_gap=3.0, sweep_every=50_000):
        self.burst_limit, self.burst_window = burst_limit, burst_window
        self.retry_window, self.retries_to_flag = retry_window, retries_to_flag
        self.backoff_ratio, self.churn_keys, self.max_gap = backoff_ratio, churn_keys, max_gap
        self._sweep_every, self._seen = sweep_every, 0
        self._chains: dict[tuple[str, str], _Chain] = {}
        self._times: dict[str, deque[float]] = defaultdict(deque)
        self._burst_flagged_until: dict[str, float] = {}
        self._key_owner: dict[str, tuple[str, str]] = {}

    def observe(self, a: Attempt) -> list[Signal]:
        self._seen += 1
        if self._seen % self._sweep_every == 0:
            self._sweep(a.at)
        found = []
        found += self._burst(a)
        found += self._key_mismatch(a)
        found += self._chain(a)
        return found

    def _burst(self, a):
        times = self._times[a.client]
        times.append(a.at)
        while times and a.at - times[0] > self.burst_window:
            times.popleft()
        if len(times) > self.burst_limit and a.at >= self._burst_flagged_until.get(a.client, 0.0):
            self._burst_flagged_until[a.client] = a.at + self.burst_window
            return [Signal("burst", a.client, a.at, f"{len(times)} attempts in {self.burst_window:g}s")]
        return []

    def _key_mismatch(self, a):
        if a.key is None:
            return []
        owner = self._key_owner.setdefault(a.key, (a.client, a.payload))
        if owner != (a.client, a.payload):
            return [Signal("key_mismatch", a.client, a.at, f"key {a.key[:16]} reused with a different body")]
        return []

    def _chain(self, a):
        chain = self._chains.setdefault((a.client, a.payload), _Chain())
        found = []
        gap = a.at - chain.last_at
        if chain.last_failed and chain.last_at and gap <= self.retry_window:
            chain.gaps.append(gap)
            if (len(chain.gaps) >= self.retries_to_flag and not chain.flagged_backoff
                    and chain.gaps[-1] <= self.max_gap and chain.gaps[-1] < chain.gaps[-2] * self.backoff_ratio):
                chain.flagged_backoff = True
                shown = ", ".join(f"{g:.1f}" for g in chain.gaps[-self.retries_to_flag:])
                found.append(Signal("no_backoff", a.client, a.at, f"gaps {shown}s do not grow"))
        else:
            chain.gaps, chain.flagged_backoff = [], False
        if a.key is not None:
            chain.keys = {k: t for k, t in chain.keys.items() if a.at - t <= self.retry_window}
            chain.keys[a.key] = a.at
            if len(chain.keys) >= self.churn_keys and not chain.flagged_churn:
                chain.flagged_churn = True
                found.append(Signal("key_churn", a.client, a.at, f"same body under {len(chain.keys)} keys"))
            elif len(chain.keys) < self.churn_keys:
                chain.flagged_churn = False
        chain.last_at, chain.last_failed = a.at, a.failed
        return found

    def _sweep(self, now):
        horizon = max(self.retry_window, self.burst_window) * 2
        self._chains = {k: c for k, c in self._chains.items() if now - c.last_at <= horizon}
        self._times = defaultdict(deque, {c: t for c, t in self._times.items() if t and now - t[-1] <= horizon})
        self._burst_flagged_until = {c: u for c, u in self._burst_flagged_until.items() if u > now}
        live = {c for c, _ in self._chains}
        self._key_owner = {k: o for k, o in self._key_owner.items() if o[0] in live}
