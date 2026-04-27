"""Tests for sentinel.core.dedup — written BEFORE the impl (RECR-R)."""

from __future__ import annotations

import pytest
from sentinel.core.dedup import InMemorySeenStore, SeenStore

# ─── Protocol check ─────────────────────────────────────────────────────────


@pytest.mark.fast
def test_in_memory_satisfies_protocol() -> None:
    store: SeenStore = InMemorySeenStore()
    # If this type-checks at runtime, fine. The mypy gate enforces the
    # static contract.
    assert hasattr(store, "is_seen")
    assert hasattr(store, "mark_seen")
    assert hasattr(store, "size")


# ─── InMemorySeenStore ──────────────────────────────────────────────────────


@pytest.mark.fast
def test_unseen_id_returns_false() -> None:
    store = InMemorySeenStore()
    assert store.is_seen("e1") is False


@pytest.mark.fast
def test_marked_id_is_seen() -> None:
    store = InMemorySeenStore()
    store.mark_seen("e1")
    assert store.is_seen("e1") is True


@pytest.mark.fast
def test_other_ids_remain_unseen() -> None:
    store = InMemorySeenStore()
    store.mark_seen("e1")
    assert store.is_seen("e2") is False


@pytest.mark.fast
def test_mark_seen_is_idempotent() -> None:
    store = InMemorySeenStore()
    store.mark_seen("e1")
    store.mark_seen("e1")
    store.mark_seen("e1")
    assert store.is_seen("e1") is True
    assert store.size() == 1


@pytest.mark.fast
def test_size_tracks_unique_ids() -> None:
    store = InMemorySeenStore()
    assert store.size() == 0
    store.mark_seen("e1")
    store.mark_seen("e2")
    store.mark_seen("e3")
    assert store.size() == 3


# ─── max_size cap (bounded growth — Phase 1 grader feedback) ───────────────


@pytest.mark.fast
def test_size_cap_drops_oldest_when_full() -> None:
    """Per Phase 1 grader feedback: processed_ids must be bounded."""
    store = InMemorySeenStore(max_size=3)
    store.mark_seen("e1")
    store.mark_seen("e2")
    store.mark_seen("e3")
    store.mark_seen("e4")  # should evict e1
    assert store.is_seen("e1") is False
    assert store.is_seen("e2") is True
    assert store.is_seen("e3") is True
    assert store.is_seen("e4") is True
    assert store.size() == 3


@pytest.mark.fast
def test_size_cap_default_is_large() -> None:
    """Default cap should be large enough for a day's email volume."""
    store = InMemorySeenStore()
    for i in range(5000):
        store.mark_seen(f"e{i}")
    # All 5000 still tracked (default cap >= 5000)
    assert store.size() == 5000
    assert store.is_seen("e0") is True


@pytest.mark.fast
def test_re_marking_evicted_id_works() -> None:
    """If an id was evicted, re-marking should add it back."""
    store = InMemorySeenStore(max_size=2)
    store.mark_seen("e1")
    store.mark_seen("e2")
    store.mark_seen("e3")  # evicts e1
    assert store.is_seen("e1") is False
    store.mark_seen("e1")  # re-mark
    assert store.is_seen("e1") is True


# ─── filter_unseen helper ──────────────────────────────────────────────────


@pytest.mark.fast
def test_filter_unseen_returns_only_new_ids() -> None:
    store = InMemorySeenStore()
    store.mark_seen("e1")
    new_ids = store.filter_unseen(["e1", "e2", "e3"])
    assert new_ids == ["e2", "e3"]


@pytest.mark.fast
def test_filter_unseen_preserves_input_order() -> None:
    store = InMemorySeenStore()
    new_ids = store.filter_unseen(["e3", "e1", "e2"])
    assert new_ids == ["e3", "e1", "e2"]


@pytest.mark.fast
def test_filter_unseen_empty_input() -> None:
    store = InMemorySeenStore()
    assert store.filter_unseen([]) == []


@pytest.mark.fast
def test_filter_unseen_drops_duplicates_in_input() -> None:
    """If the same id appears twice in the input, return it once."""
    store = InMemorySeenStore()
    new_ids = store.filter_unseen(["e1", "e1", "e2"])
    assert new_ids == ["e1", "e2"]
