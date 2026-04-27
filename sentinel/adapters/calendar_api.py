"""Google Calendar adapter — create_event only.

Safety properties:
- No `delete`, `update`, or `patch` method exists. Cannot modify or
  remove existing events. Verified by tests.
- Auto-created events are TENTATIVE so the user must confirm manually.
- sendUpdates="none" — never auto-invites attendees.
- Title is prefixed `[Sentinel]` so manually-created events stay distinct.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("adapters.calendar")

SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/calendar.events",  # NOT the master scope
)


class CalendarClient:
    """Create-only adapter for Google Calendar. NO delete. NO update."""

    def __init__(self, service: Any) -> None:
        self._service = service

    @classmethod
    def from_service(cls, service: Any) -> CalendarClient:
        return cls(service)

    @classmethod
    def from_oauth(
        cls,
        credentials_path: str | Path,
        token_path: str | Path,
    ) -> CalendarClient:
        """Build from OAuth — reuses any existing Gmail token if scopes overlap.

        Note: For a service that uses BOTH gmail and calendar, request both
        scopes at OAuth time and reuse the same token. Here we treat them
        independently for simplicity in unit testing.
        """
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        cred_path = Path(credentials_path)
        tok_path = Path(token_path)

        creds: Credentials | None = None
        if tok_path.exists():
            creds = Credentials.from_authorized_user_file(str(tok_path), list(SCOPES))

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(cred_path), list(SCOPES)
                )
                creds = flow.run_local_server(port=0)
            tok_path.parent.mkdir(parents=True, exist_ok=True)
            tok_path.write_text(creds.to_json())
            os.chmod(tok_path, 0o600)

        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return cls(service)

    def create_event(
        self,
        *,
        title: str,
        start: str,
        end: str,
        attendee: str,
    ) -> str:
        """Create a TENTATIVE event on the user's primary calendar.

        Returns the event id. Never sends invites (sendUpdates=none).
        """
        body = {
            "summary": f"[Sentinel] {title}",
            "start": {"dateTime": start},
            "end": {"dateTime": end},
            "attendees": [{"email": attendee}],
            "status": "tentative",
            "description": (
                "Auto-created by Sentinel-AI from a meeting-request email.\n"
                "Status is tentative — confirm or delete this event manually."
            ),
        }
        result = (
            self._service.events()
            .insert(
                calendarId="primary",
                body=body,
                sendUpdates="none",
            )
            .execute()
        )
        eid = str(result.get("id", ""))
        logger.info("calendar event created id=%s status=tentative", eid)
        return eid
