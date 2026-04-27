"""Tests for sentinel.adapters.calendar_api — RECR-R first."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from sentinel.adapters import calendar_api as cal

# ─── safety: forbidden methods must NOT exist ──────────────────────────────


@pytest.mark.fast
def test_no_delete_method() -> None:
    """Defense in depth: must NEVER delete events on user's calendar."""
    assert not hasattr(cal.CalendarClient, "delete")
    assert not hasattr(cal.CalendarClient, "delete_event")
    assert not hasattr(cal.CalendarClient, "remove_event")


@pytest.mark.fast
def test_no_update_method() -> None:
    """Must not modify existing events — only create new ones."""
    assert not hasattr(cal.CalendarClient, "update")
    assert not hasattr(cal.CalendarClient, "update_event")
    assert not hasattr(cal.CalendarClient, "patch_event")


@pytest.mark.fast
def test_oauth_scopes_minimal() -> None:
    """Calendar scope must be limited."""
    scopes = cal.SCOPES
    assert any("calendar.events" in s for s in scopes)
    for s in scopes:
        # Reject the all-powerful master scope
        assert s != "https://www.googleapis.com/auth/calendar"


# ─── create_event ──────────────────────────────────────────────────────────


@pytest.mark.fast
def test_create_event_calls_insert() -> None:
    fake = MagicMock(name="cal_service")
    fake.events.return_value.insert.return_value.execute.return_value = {
        "id": "ev123",
        "status": "tentative",
    }
    client = cal.CalendarClient.from_service(fake)
    result = client.create_event(
        title="Meeting",
        start="2026-04-28T10:00",
        end="2026-04-28T10:30",
        attendee="bob@example.com",
    )
    assert result == "ev123"
    fake.events.return_value.insert.assert_called_once()


@pytest.mark.fast
def test_create_event_uses_tentative_status() -> None:
    """Auto-created events must be TENTATIVE — Lubo confirms manually."""
    fake = MagicMock()
    fake.events.return_value.insert.return_value.execute.return_value = {"id": "ev1"}
    client = cal.CalendarClient.from_service(fake)
    client.create_event(
        title="X", start="2026-04-28T10:00", end="2026-04-28T10:30",
        attendee="b@e.com",
    )
    body = fake.events.return_value.insert.call_args.kwargs["body"]
    assert body["status"] == "tentative"


@pytest.mark.fast
def test_create_event_does_not_send_invites() -> None:
    """sendUpdates must be 'none' — no auto-invite of attendees."""
    fake = MagicMock()
    fake.events.return_value.insert.return_value.execute.return_value = {"id": "ev1"}
    client = cal.CalendarClient.from_service(fake)
    client.create_event(
        title="X", start="2026-04-28T10:00", end="2026-04-28T10:30",
        attendee="b@e.com",
    )
    kwargs = fake.events.return_value.insert.call_args.kwargs
    assert kwargs.get("sendUpdates") == "none"


@pytest.mark.fast
def test_create_event_records_attendee_but_not_organizer() -> None:
    fake = MagicMock()
    fake.events.return_value.insert.return_value.execute.return_value = {"id": "ev1"}
    client = cal.CalendarClient.from_service(fake)
    client.create_event(
        title="X", start="2026-04-28T10:00", end="2026-04-28T10:30",
        attendee="bob@example.com",
    )
    body = fake.events.return_value.insert.call_args.kwargs["body"]
    assert any(a["email"] == "bob@example.com" for a in body.get("attendees", []))


@pytest.mark.fast
def test_create_event_uses_primary_calendar() -> None:
    fake = MagicMock()
    fake.events.return_value.insert.return_value.execute.return_value = {"id": "ev1"}
    client = cal.CalendarClient.from_service(fake)
    client.create_event(
        title="X", start="2026-04-28T10:00", end="2026-04-28T10:30",
        attendee="b@e.com",
    )
    kwargs = fake.events.return_value.insert.call_args.kwargs
    assert kwargs["calendarId"] == "primary"


@pytest.mark.fast
def test_create_event_title_includes_sentinel_prefix() -> None:
    fake = MagicMock()
    fake.events.return_value.insert.return_value.execute.return_value = {"id": "ev1"}
    client = cal.CalendarClient.from_service(fake)
    client.create_event(
        title="Discuss Q3 numbers", start="2026-04-28T10:00", end="2026-04-28T10:30",
        attendee="b@e.com",
    )
    body = fake.events.return_value.insert.call_args.kwargs["body"]
    assert "[Sentinel]" in body["summary"]
    assert "Discuss Q3 numbers" in body["summary"]
