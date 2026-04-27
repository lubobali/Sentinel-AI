"""Postgres-backed durable SeenStore + audit log.

Same SeenStore Protocol as InMemorySeenStore, so the agent can use
either interchangeably. Production uses Postgres for persistence;
tests can use InMemory for speed.

Bounded growth: production deploys a daily prune job calling
:meth:`PostgresSeenStore.prune_older_than_days(90)` so the table
stays small. Sized for personal-inbox traffic (~50-200 emails/day)
with 3-month retention.
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib import resources
from typing import Any

from sqlalchemy import (
    Engine,
    create_engine,
    text,
)


def _engine(database_url: str) -> Engine:
    return create_engine(database_url, future=True, pool_pre_ping=True)


def init_schema(database_url: str) -> None:
    """Apply schema.sql idempotently. Safe to call on every startup."""
    sql = resources.files("sentinel.db").joinpath("schema.sql").read_text()
    eng = _engine(database_url)
    try:
        with eng.begin() as conn:
            # Split on bare semicolons at statement boundaries; this schema is
            # simple enough that naive splitting works.
            for stmt in (s.strip() for s in sql.split(";")):
                if stmt:
                    conn.execute(text(stmt))
    finally:
        eng.dispose()


class PostgresSeenStore:
    """SeenStore backed by the processed_emails table."""

    def __init__(self, database_url: str) -> None:
        self._engine = _engine(database_url)

    def close(self) -> None:
        """Dispose the engine + close pooled connections. Idempotent."""
        self._engine.dispose()

    def __enter__(self) -> PostgresSeenStore:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ─── SeenStore Protocol ────────────────────────────────────────────────

    def is_seen(self, message_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                text("SELECT 1 FROM processed_emails WHERE message_id = :mid LIMIT 1"),
                {"mid": message_id},
            ).first()
            return row is not None

    def mark_seen(self, message_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO processed_emails (message_id) VALUES (:mid) "
                    "ON CONFLICT (message_id) DO NOTHING"
                ),
                {"mid": message_id},
            )

    def filter_unseen(self, message_ids: Iterable[str]) -> list[str]:
        # Dedup the input first to mirror InMemorySeenStore's contract.
        unique_in_order: list[str] = []
        seen: set[str] = set()
        for mid in message_ids:
            if mid in seen:
                continue
            seen.add(mid)
            unique_in_order.append(mid)
        if not unique_in_order:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                text("SELECT message_id FROM processed_emails WHERE message_id = ANY(:ids)"),
                {"ids": unique_in_order},
            ).all()
        already_seen = {r[0] for r in rows}
        return [mid for mid in unique_in_order if mid not in already_seen]

    def size(self) -> int:
        with self._engine.connect() as conn:
            row = conn.execute(text("SELECT COUNT(*) FROM processed_emails")).one()
            return int(row[0])

    # ─── retention prune ───────────────────────────────────────────────────

    # ─── digest read helpers (used by /digest and /urgent endpoints) ──────

    def recent_classifications(self, hours: int = 24) -> list[dict[str, Any]]:
        """Recent processed emails for the daily digest endpoint."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT message_id, processed_at, sender_hash, category, "
                    "urgent FROM processed_emails "
                    "WHERE processed_at > NOW() - make_interval(hours => :h) "
                    "ORDER BY processed_at DESC LIMIT 200"
                ),
                {"h": hours},
            ).mappings().all()
            return [dict(r) for r in rows]

    def recent_urgent(self, hours: int = 24) -> list[dict[str, Any]]:
        """Recent urgent-flagged emails for the /urgent endpoint."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT message_id, processed_at, sender_hash, category "
                    "FROM processed_emails WHERE urgent IS TRUE "
                    "AND processed_at > NOW() - make_interval(hours => :h) "
                    "ORDER BY processed_at DESC LIMIT 50"
                ),
                {"h": hours},
            ).mappings().all()
            return [dict(r) for r in rows]

    # ─── retention prune ───────────────────────────────────────────────────

    def prune_older_than_days(self, days: int) -> int:
        """Delete rows older than `days`. Returns count deleted.

        Run this on a daily cron in production to keep the table bounded.
        """
        if days < 0:
            raise ValueError("days must be >= 0")
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    "DELETE FROM processed_emails "
                    "WHERE processed_at < NOW() - make_interval(days => :days)"
                ),
                {"days": days},
            )
            return int(result.rowcount or 0)
