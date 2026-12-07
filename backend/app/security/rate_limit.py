"""Bounded, single-process login admission control."""

from collections import OrderedDict, deque
from dataclasses import dataclass
from threading import Lock
from time import monotonic


@dataclass(eq=False)
class Attempt:
    keys: tuple
    started: float
    failed: bool = False


class LoginRateLimiter:
    def __init__(self, max_attempts: int, window_seconds: int, *, max_keys: int = 4096) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._attempts = OrderedDict()
        self._lock = Lock()

    def reserve(self, address: str, username: str) -> Attempt | None:
        """Reserve attempt slots before expensive password verification."""
        keys = (("pair", address, username), ("account", username), ("address", address))
        limits = (self.max_attempts, self.max_attempts * 4, self.max_attempts * 10)
        with self._lock:
            now = monotonic()
            cutoff = now - self.window_seconds
            while self._attempts:
                key, bucket = next(iter(self._attempts.items()))
                if bucket[-1].started > cutoff:
                    break
                del self._attempts[key]
            if len(self._attempts) + sum(key not in self._attempts for key in keys) > self.max_keys:
                return None
            for key, limit in zip(keys, limits):
                bucket = self._attempts.get(key)
                if bucket is None:
                    continue
                while bucket and bucket[0].started <= cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._attempts[key]
                elif len(bucket) >= limit:
                    return None
            attempt = Attempt(keys, now)
            for key in keys:
                self._attempts.setdefault(key, deque()).append(attempt)
                self._attempts.move_to_end(key)
            return attempt

    def finish(self, attempt: Attempt, *, success: bool) -> None:
        with self._lock:
            if not success:
                attempt.failed = True
                return
            for index, key in enumerate(attempt.keys):
                bucket = self._attempts.get(key)
                if bucket:
                    rest = deque(item for item in bucket if item is not attempt and (index != 0 or not item.failed))
                    if rest:
                        self._attempts[key] = rest
                    else:
                        del self._attempts[key]

    def clear(self) -> None:
        with self._lock:
            self._attempts.clear()
