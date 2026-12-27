"""Shared token-bucket rate limiter."""
from __future__ import annotations

import threading
import time


class RateLimiter:
    """Global byte-rate cap shared across every worker thread.

    A limit of 0 disables throttling entirely and costs nothing.
    """

    def __init__(self, bytes_per_sec: int = 0) -> None:
        self._lock = threading.Lock()
        self._rate = max(0, int(bytes_per_sec))
        self._tokens = float(self._rate)
        self._last = time.monotonic()

    def set_rate(self, bytes_per_sec: int) -> None:
        with self._lock:
            self._rate = max(0, int(bytes_per_sec))
            self._tokens = min(self._tokens, float(self._rate))
            self._last = time.monotonic()

    @property
    def rate(self) -> int:
        return self._rate

    def consume(self, amount: int) -> None:
        if self._rate <= 0:
            return
        while amount > 0:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(
                    float(self._rate),
                    self._tokens + (now - self._last) * self._rate,
                )
                self._last = now
                take = min(amount, int(self._tokens))
                if take > 0:
                    self._tokens -= take
                    amount -= take
                    continue
                deficit = min(amount, self._rate) - self._tokens
                wait = max(0.005, deficit / self._rate)
            time.sleep(min(wait, 0.25))
