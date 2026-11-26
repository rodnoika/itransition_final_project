"""In-memory sliding-window rate limit (one process; enough for a single demo container)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, per_client: int, total: int, window_seconds: float = 3600.0):
        self.per_client = per_client
        self.total = total
        self.window = window_seconds
        self._clients: dict[str, deque[float]] = defaultdict(deque)
        self._all: deque[float] = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - self.window:
            q.popleft()

    def check(self, client: str) -> float | None:
        """Record a request. Returns None if allowed, else seconds until a slot frees up."""
        now = time.monotonic()
        with self._lock:
            mine = self._clients[client]
            self._trim(mine, now)
            self._trim(self._all, now)
            if self.per_client and len(mine) >= self.per_client:
                return mine[0] + self.window - now
            if self.total and len(self._all) >= self.total:
                return self._all[0] + self.window - now
            mine.append(now)
            self._all.append(now)
            if len(self._clients) > 10_000:  # drop idle clients so memory stays bounded
                for key in [k for k, v in self._clients.items() if not v]:
                    del self._clients[key]
            return None
