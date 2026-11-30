"""Small-process login limiter with a replaceable interface."""

from __future__ import annotations

from collections import defaultdict, deque
from threading import RLock
from time import monotonic


class LoginRateLimiter:
    """Bounded in-memory limiter for the current single-process deployment."""

    def __init__(self, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = RLock()

    def _prune(self, key: str, now: float) -> deque[float]:
        attempts = self._attempts[key]
        cutoff = now - self.window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        return attempts

    def allowed(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, monotonic())) < self.max_attempts

    def record_failure(self, key: str) -> None:
        with self._lock:
            attempts = self._prune(key, monotonic())
            attempts.append(monotonic())

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._attempts.clear()
