"""Rate limits: a token bucket per API key. Each key may spend `per_minute` requests a minute with a
burst of the same size; a refused request gets the seconds until the next token for Retry-After."""
import threading


class RateLimiter:
    def __init__(self, per_minute, clock):
        self.per_minute, self.clock, self.buckets, self.lock = per_minute, clock, {}, threading.Lock()

    def take(self, key):
        """Returns (allowed, retry_after_seconds)."""
        rate = self.per_minute() if callable(self.per_minute) else self.per_minute
        now = self.clock()
        with self.lock:
            tokens, last = self.buckets.get(key, (float(rate), now))
            tokens = min(float(rate), tokens + (now - last) * rate / 60.0)
            if tokens >= 1:
                self.buckets[key] = (tokens - 1, now)
                return True, 0
            self.buckets[key] = (tokens, now)
            return False, max(1, int((1 - tokens) * 60.0 / rate + 0.999))
