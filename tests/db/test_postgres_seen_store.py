"""Integration tests for sentinel.db.store.PostgresSeenStore.

Marked @pytest.mark.slow because they require a real Postgres at
DATABASE_URL. Run via:  pytest -m slow

These tests verify the durable counterpart to InMemorySeenStore
satisfies the same SeenStore Protocol — written BEFORE the impl
(RECR-R).
"""

from __future__ import annotations

import os
import uuid

import pytest
from sentinel.core.dedup import SeenStore
from sentinel.db.store import PostgresSeenStore, init_schema

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set — start sentinel-postgres-dev first")
    return url


@pytest.fixture(scope="module", autouse=True)
def _schema(database_url: str) -> None:
    """One-time: ensure schema is applied to the test database."""
    init_schema(database_url)


@pytest.fixture
def store(database_url: str):
    """Fresh store per test. Engine disposed at teardown to avoid warnings."""
    s = PostgresSeenStore(database_url)
    try:
        yield s
    finally:
        s.close()


def _ns() -> str:
    """Unique id prefix per test, so tests can't pollute each other."""
    return f"test-{uuid.uuid4().hex[:8]}-"


# ─── protocol ───────────────────────────────────────────────────────────────


def test_satisfies_seen_store_protocol(store: PostgresSeenStore) -> None:
    s: SeenStore = store
    assert hasattr(s, "is_seen")
    assert hasattr(s, "mark_seen")
    assert hasattr(s, "filter_unseen")
    assert hasattr(s, "size")


# ─── happy path ─────────────────────────────────────────────────────────────


def test_unseen_id_returns_false(store: PostgresSeenStore) -> None:
    mid = _ns() + "e1"
    assert store.is_seen(mid) is False


def test_marked_id_is_seen(store: PostgresSeenStore) -> None:
    mid = _ns() + "e1"
    store.mark_seen(mid)
    assert store.is_seen(mid) is True


def test_other_ids_remain_unseen(store: PostgresSeenStore) -> None:
    n = _ns()
    store.mark_seen(n + "e1")
    assert store.is_seen(n + "e2") is False


def test_mark_seen_is_idempotent(store: PostgresSeenStore) -> None:
    mid = _ns() + "dup"
    store.mark_seen(mid)
    store.mark_seen(mid)
    store.mark_seen(mid)
    assert store.is_seen(mid) is True


def test_filter_unseen_returns_only_new(store: PostgresSeenStore) -> None:
    n = _ns()
    store.mark_seen(n + "e1")
    new_ids = store.filter_unseen([n + "e1", n + "e2", n + "e3"])
    assert new_ids == [n + "e2", n + "e3"]


def test_filter_unseen_drops_duplicate_inputs(store: PostgresSeenStore) -> None:
    n = _ns()
    new_ids = store.filter_unseen([n + "e1", n + "e1", n + "e2"])
    assert new_ids == [n + "e1", n + "e2"]


# ─── persistence across instances (the whole reason we have a DB) ──────────


def test_persists_across_instances(database_url: str) -> None:
    n = _ns()
    with PostgresSeenStore(database_url) as s1:
        s1.mark_seen(n + "x")
    # New instance — same DB
    with PostgresSeenStore(database_url) as s2:
        assert s2.is_seen(n + "x") is True


# ─── retention prune (bounded growth — Phase 1 grader feedback) ────────────


def test_prune_older_than_drops_old_rows(store: PostgresSeenStore) -> None:
    """The DB version is bounded by a retention window (days), not max_size."""
    n = _ns()
    store.mark_seen(n + "old")
    # prune anything with processed_at older than now-0 (i.e. everything)
    deleted = store.prune_older_than_days(0)
    assert deleted >= 1
    assert store.is_seen(n + "old") is False


def test_prune_keeps_recent_rows(store: PostgresSeenStore) -> None:
    n = _ns()
    store.mark_seen(n + "fresh")
    store.prune_older_than_days(7)  # keep last 7 days
    # Fresh row should NOT be deleted
    assert store.is_seen(n + "fresh") is True
