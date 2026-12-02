"""One effective execution per command: requests that carry the same ``Idempotency-Key`` (a double click, a retry
after a dropped connection, two tabs) get the first answer replayed instead of running the action again.

Keys are scoped to the session and the path and kept for ten minutes. A request that arrives while the first one is
still running waits for it and then receives the same answer.
"""
from __future__ import annotations

import threading
import time
from typing import Any

TTL = 600
MAX_KEYS = 500


class Replay:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done: dict[tuple[str, str, str], tuple[float, bytes]] = {}
        self._running: dict[tuple[str, str, str], threading.Lock] = {}

    def lock_for(self, key: tuple[str, str, str]) -> threading.Lock:
        with self._lock:
            return self._running.setdefault(key, threading.Lock())

    def answer(self, key: tuple[str, str, str]) -> bytes | None:
        with self._lock:
            now = time.time()
            self._done = {k: v for k, v in self._done.items() if now - v[0] < TTL}
            hit = self._done.get(key)
            return hit[1] if hit else None

    def remember(self, key: tuple[str, str, str], response: bytes) -> None:
        with self._lock:
            if len(self._done) >= MAX_KEYS:
                self._done.pop(min(self._done, key=lambda k: self._done[k][0]))
            self._done[key] = (time.time(), response)
            self._running.pop(key, None)


REPLAY = Replay()


class Tee:
    """Writes to the client and keeps a copy of the whole answer (status line, headers, body)."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.copy = inner, bytearray()

    def write(self, data: bytes) -> int:
        self.copy += data
        return int(self.inner.write(data))

    def flush(self) -> None:
        self.inner.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)
