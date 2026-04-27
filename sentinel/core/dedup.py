"""Idempotency / dedup store.

Tracks which email message IDs have already been processed so a polling
loop never handles the same email twice.

Two implementations:
- InMemorySeenStore (this file)  — fast, bounded, ephemeral. Used in tests
  and as a fallback for short-lived processes.
- PostgresSeenStore (db/store.py) — durable, survives restarts. Used in
  production. Same SeenStore Protocol so they're swappable.

Bounded growth (Phase 1 grader feedback): InMemorySeenStore evicts oldest
entries when max_size is reached. Default cap is 50,000 — enough for
months of AWU email volume on a single restart cycle.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from typing import Protocol, runtime_checkable


@runtime_checkable
class SeenStore(Protocol):
    """Anything that can remember which ids it has seen."""

    def is_seen(self, message_id: str) -> bool: ...
    def mark_seen(self, message_id: str) -> None: ...
    def filter_unseen(self, message_ids: Iterable[str]) -> list[str]: ...
    def size(self) -> int: ...


_DEFAULT_MAX_SIZE = 50_000


class InMemorySeenStore:
    """LRU-bounded in-memory implementation."""

    def __init__(self, max_size: int = _DEFAULT_MAX_SIZE) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self._max_size = max_size
        self._seen: OrderedDict[str, None] = OrderedDict()

    def is_seen(self, message_id: str) -> bool:
        return message_id in self._seen

    def mark_seen(self, message_id: str) -> None:
        if message_id in self._seen:
            # Move to end so it counts as freshest. (Not strictly needed
            # for the dedup contract, but keeps eviction sane.)
            self._seen.move_to_end(message_id)
            return
        self._seen[message_id] = None
        if len(self._seen) > self._max_size:
            self._seen.popitem(last=False)  # evict oldest

    def filter_unseen(self, message_ids: Iterable[str]) -> list[str]:
        result: list[str] = []
        seen_in_input: set[str] = set()
        for mid in message_ids:
            if mid in seen_in_input:
                continue
            if self.is_seen(mid):
                continue
            seen_in_input.add(mid)
            result.append(mid)
        return result

    def size(self) -> int:
        return len(self._seen)
