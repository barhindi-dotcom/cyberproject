"""Thread-safe limits on new connections and authenticated requests."""

from threading import Lock
from time import monotonic


class RateLimiter:
    MAX_TRACKED_KEYS = 4096
    IDLE_SECONDS = 120

    def __init__(self, burst, per_second):
        self.burst = burst
        self.per_second = per_second
        self._buckets = {}
        self._lock = Lock()
        self._next_cleanup = 0

    def allow(self, key, now=None):
        with self._lock:
            now = monotonic() if now is None else now
            if now >= self._next_cleanup:
                self._buckets = {
                    key: bucket for key, bucket in self._buckets.items()
                    if now - bucket[1] < self.IDLE_SECONDS
                }
                self._next_cleanup = now + 60
            if key not in self._buckets and len(self._buckets) >= self.MAX_TRACKED_KEYS:
                return False
            tokens, previous = self._buckets.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - previous) * self.per_second)
            allowed = tokens >= 1
            if allowed:
                tokens -= 1
            self._buckets[key] = (tokens, now)
            return allowed


class ConnectionLimiter:
    def __init__(self, max_active, burst, per_second):
        self.max_active = max_active
        self._active = {}
        self._lock = Lock()
        self._rate = RateLimiter(burst, per_second)

    def acquire(self, address):
        with self._lock:
            count = self._active.get(address, 0)
            if count >= self.max_active or not self._rate.allow(address):
                return False
            self._active[address] = count + 1
            return True

    def release(self, address):
        with self._lock:
            count = self._active[address]
            if count == 1:
                del self._active[address]
            else:
                self._active[address] = count - 1
