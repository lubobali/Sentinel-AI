"""Shared pytest fixtures across all Sentinel-AI tests.

Per RECR rule "mock external boundaries, use real internal":
- LLM client → use a fake (FakeLLM)
- SeenStore → real InMemorySeenStore
- Mail / Calendar adapters → fakes (Phase 3 will add real ones, kept
  out of fast tests via @pytest.mark.slow)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import pytest
from sentinel.core.dedup import InMemorySeenStore

# ─── LLM fake ───────────────────────────────────────────────────────────────


class FakeLLM:
    """Records calls, returns a scripted classification payload."""

    def __init__(self, payload: dict[str, Any] | Exception | None = None) -> None:
        self.payload: dict[str, Any] | Exception = payload or {
            "category": "fyi",
            "confidence": 0.5,
            "reason": "default",
        }
        self.calls: list[tuple[str, str]] = []

    def classify(self, subject: str, body: str) -> dict[str, Any]:
        self.calls.append((subject, body))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def in_memory_seen_store() -> InMemorySeenStore:
    return InMemorySeenStore()


# ─── sample email factory ──────────────────────────────────────────────────


@dataclass
class SampleEmail:
    """Minimal email shape — duck-typed against the agent's _Email Protocol."""

    id: str
    sender: str
    subject: str
    body: str


@pytest.fixture
def sample_email() -> SampleEmail:
    return SampleEmail(
        id="sample-1",
        sender="alice@example.com",
        subject="Hello",
        body="Just saying hi",
    )


# ─── slow-test gate ────────────────────────────────────────────────────────


@pytest.fixture
def database_url() -> str:
    """For slow tests that need a real Postgres."""
    url = os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set — skipping integration test")
    return url


# ─── adapter fakes (re-usable across tests/) ───────────────────────────────


@dataclass
class FakeMailAdapter:
    inbox: list[SampleEmail] = field(default_factory=list)
    labeled: list[tuple[str, str]] = field(default_factory=list)
    marked_read: list[str] = field(default_factory=list)

    def fetch_unread(self) -> list[SampleEmail]:
        return list(self.inbox)

    def apply_label(self, message_id: str, label: str) -> None:
        self.labeled.append((message_id, label))

    def mark_read(self, message_id: str) -> None:
        self.marked_read.append(message_id)


@dataclass
class FakeCalendarAdapter:
    events: list[dict[str, Any]] = field(default_factory=list)

    def create_event(self, *, title: str, start: str, end: str, attendee: str) -> str:
        eid = f"cal-{len(self.events) + 1}"
        self.events.append(
            {"id": eid, "title": title, "start": start, "end": end, "attendee": attendee}
        )
        return eid


@pytest.fixture
def fake_mail() -> FakeMailAdapter:
    return FakeMailAdapter()


@pytest.fixture
def fake_calendar() -> FakeCalendarAdapter:
    return FakeCalendarAdapter()
