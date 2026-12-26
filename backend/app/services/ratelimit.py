from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindowLimiter:
    """In-memory sliding window rate limiter (per process)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int, float]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                retry_after = max(0.0, hits[0] + window_seconds - now)
                return False, 0, retry_after
            hits.append(now)
            remaining = max(0, limit - len(hits))
            retry_after = max(0.0, hits[0] + window_seconds - now) if hits else 0.0
            return True, remaining, retry_after

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()
