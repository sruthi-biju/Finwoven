"""Login rate limiting: sliding window per account and per client address.

In-process state is enough for the single API process this phase runs (ADR-001); a shared store
would be needed only with several API processes, which needs its own ADR.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class SlidingWindowLimiter:
    max_attempts: int
    window_seconds: float
    _events: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))

    def _prune(self, key: str, now: float) -> deque[float]:
        events = self._events[key]
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        return events

    def retry_after(self, *keys: str, now: float | None = None) -> int:
        """Seconds until a new attempt is allowed for every key (0 = allowed now)."""
        now = time.monotonic() if now is None else now
        wait = 0.0
        for key in keys:
            events = self._prune(key, now)
            if len(events) >= self.max_attempts:
                wait = max(wait, self.window_seconds - (now - events[0]))
        return int(wait) + (1 if wait > int(wait) else 0)

    def hit(self, *keys: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        for key in keys:
            self._prune(key, now).append(now)

    def reset(self, *keys: str) -> None:
        for key in keys:
            self._events.pop(key, None)
