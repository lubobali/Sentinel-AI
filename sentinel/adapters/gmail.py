"""Gmail adapter — read + label only.

Safety properties enforced by design:
- No `send`, `compose`, `delete`, or `trash` method exists. The class
  CANNOT do those operations even if asked. (Verified by tests.)
- OAuth scopes limited to gmail.modify (read + label, no send, no
  full-mailbox access).
- Email.repr is truncated — body content never dumped to logs.

OAuth flow:
1. Load existing token from secrets/token.json if present.
2. If token expired & has refresh_token, refresh silently.
3. If no token at all, run InstalledAppFlow.run_local_server() — opens
   a browser window for the user to grant access ONCE.
4. Save token back to secrets/token.json with mode 600 for next time.
"""

from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("adapters.gmail")

# Minimal scope: read messages + modify labels. NO send. NO full mailbox.
SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.modify",)


@dataclass(frozen=True)
class Email:
    """Sentinel-AI's email shape — duck-typed to the agent's _Email Protocol."""

    id: str
    sender: str
    subject: str
    body: str

    def __repr__(self) -> str:
        # PII hygiene: never dump the whole body in logs / tracebacks.
        return (
            f"Email(id={self.id!r}, sender_hash={obs_logging.hash_sender(self.sender)!r}, "
            f"subject={self.subject[:60]!r}, body_len={len(self.body)})"
        )


# ─── helpers ────────────────────────────────────────────────────────────────


_ANGLE_ADDR = re.compile(r"<\s*([^>]+?)\s*>")


def _extract_address(raw: str) -> str:
    """Pull the bare email out of 'Bob Smith <bob@example.com>' style."""
    m = _ANGLE_ADDR.search(raw)
    if m:
        return m.group(1).strip().lower()
    return raw.strip().lower()


def _decode_b64(data: str) -> str:
    """Gmail uses URL-safe base64 with no padding."""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _extract_body(payload: dict[str, Any]) -> str:
    """Walk MIME tree, prefer text/plain over text/html."""
    if not payload:
        return ""
    mime = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")

    if mime == "text/plain" and body_data:
        return _decode_b64(body_data)

    if mime.startswith("multipart/"):
        parts = payload.get("parts", [])
        # Two passes: prefer text/plain
        for p in parts:
            if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data"):
                return _decode_b64(p["body"]["data"])
        for p in parts:
            extracted = _extract_body(p)
            if extracted:
                return extracted

    if body_data:
        # Last resort: whatever was there (usually HTML)
        return _decode_b64(body_data)
    return ""


def _header(payload: dict[str, Any], name: str) -> str:
    for h in payload.get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return str(h.get("value", ""))
    return ""


# ─── client ─────────────────────────────────────────────────────────────────


class GmailClient:
    """Read + label adapter. NO send. NO delete."""

    def __init__(self, service: Any) -> None:
        self._service = service

    @classmethod
    def from_service(cls, service: Any) -> GmailClient:
        """For tests: skip OAuth, inject a pre-built service mock."""
        return cls(service)

    @classmethod
    def from_oauth(
        cls,
        credentials_path: str | Path,
        token_path: str | Path,
    ) -> GmailClient:
        """Production constructor: handles the OAuth dance + token caching."""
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
                flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), list(SCOPES))
                creds = flow.run_local_server(port=0)
            tok_path.parent.mkdir(parents=True, exist_ok=True)
            tok_path.write_text(creds.to_json())
            os.chmod(tok_path, 0o600)

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return cls(service)

    # ─── public API: read ──────────────────────────────────────────────────

    def fetch_unread(self, limit: int = 100) -> list[Email]:
        list_resp = (
            self._service.users()
            .messages()
            .list(userId="me", labelIds=["UNREAD", "INBOX"], maxResults=limit)
            .execute()
        )
        ids = [m["id"] for m in list_resp.get("messages", [])][:limit]

        emails: list[Email] = []
        for mid in ids:
            full = (
                self._service.users().messages().get(userId="me", id=mid, format="full").execute()
            )
            payload = full.get("payload", {})
            emails.append(
                Email(
                    id=full["id"],
                    sender=_extract_address(_header(payload, "From")),
                    subject=_header(payload, "Subject"),
                    body=_extract_body(payload),
                )
            )
        return emails

    # ─── public API: write (labels only) ───────────────────────────────────

    def apply_label(self, message_id: str, label_name: str) -> None:
        label_id = self._get_or_create_label(label_name)
        self._service.users().messages().modify(
            userId="me",
            id=message_id,
            body={"addLabelIds": [label_id]},
        ).execute()

    def mark_read(self, message_id: str) -> None:
        self._service.users().messages().modify(
            userId="me",
            id=message_id,
            body={"removeLabelIds": ["UNREAD"], "addLabelIds": []},
        ).execute()

    # ─── internal ──────────────────────────────────────────────────────────

    def _get_or_create_label(self, name: str) -> str:
        labels_resp = self._service.users().labels().list(userId="me").execute()
        for lbl in labels_resp.get("labels", []):
            if lbl.get("name") == name:
                return str(lbl["id"])

        created = (
            self._service.users()
            .labels()
            .create(
                userId="me",
                body={
                    "name": name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            )
            .execute()
        )
        return str(created["id"])
