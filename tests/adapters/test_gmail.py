"""Tests for sentinel.adapters.gmail — written BEFORE the impl (RECR-R).

Mocks the google-api-python-client at the service level. Real-Gmail
integration test lives in tests/adapters/test_gmail_integration.py
behind @pytest.mark.slow.

Critical safety property: GmailClient must NEVER expose `delete` or
`send` methods. Verified by introspection.
"""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import MagicMock

import pytest
from sentinel.adapters import gmail

# ─── helpers ────────────────────────────────────────────────────────────────


def _b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii")


def _gmail_message(
    *,
    msg_id: str,
    sender: str,
    subject: str,
    body: str,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """Mimic the shape Gmail API users.messages.get returns."""
    return {
        "id": msg_id,
        "labelIds": labels or ["UNREAD", "INBOX"],
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": subject},
            ],
            "body": {"data": _b64(body)},
            "mimeType": "text/plain",
        },
    }


@pytest.fixture
def fake_service() -> MagicMock:
    """A MagicMock standing in for the googleapiclient discovery service."""
    return MagicMock(name="gmail_service")


def _stub_messages(service: MagicMock, list_ids: list[str], msgs: list[dict]) -> None:
    """Wire fake_service so .users().messages().list/get return scripted data."""
    list_call = service.users.return_value.messages.return_value.list
    list_call.return_value.execute.return_value = {"messages": [{"id": i} for i in list_ids]}
    get_call = service.users.return_value.messages.return_value.get

    def get_side_effect(userId: str, id: str, format: str = "full") -> MagicMock:
        result = MagicMock()
        result.execute.return_value = next(m for m in msgs if m["id"] == id)
        return result

    get_call.side_effect = get_side_effect


# ─── safety: forbidden methods must NOT exist ──────────────────────────────


@pytest.mark.fast
def test_gmail_client_has_no_send_method() -> None:
    """Defense in depth: this adapter must NEVER be capable of sending mail."""
    assert not hasattr(gmail.GmailClient, "send")
    assert not hasattr(gmail.GmailClient, "send_email")
    assert not hasattr(gmail.GmailClient, "send_message")


@pytest.mark.fast
def test_gmail_client_has_no_delete_method() -> None:
    """Defense in depth: this adapter must NEVER be capable of deleting mail."""
    assert not hasattr(gmail.GmailClient, "delete")
    assert not hasattr(gmail.GmailClient, "delete_message")
    assert not hasattr(gmail.GmailClient, "trash")


@pytest.mark.fast
def test_gmail_oauth_scopes_are_minimal_and_safe() -> None:
    """Scopes must be limited to read + modify labels. No send, no delete."""
    scopes = gmail.SCOPES
    assert any("gmail.readonly" in s or "gmail.modify" in s for s in scopes)
    for s in scopes:
        assert "gmail.send" not in s
        assert "gmail.compose" not in s
        # gmail.modify allows labels but not actual delete; we accept it.
        # Reject explicit-delete / permission scopes.
        assert "mail.google.com/" not in s  # full mailbox access
        assert "gmail.settings.basic" not in s


# ─── fetch_unread ──────────────────────────────────────────────────────────


@pytest.mark.fast
def test_fetch_unread_returns_email_objects(fake_service: MagicMock) -> None:
    msgs = [
        _gmail_message(
            msg_id="m1",
            sender="alice@example.com",
            subject="Hi",
            body="Hello there",
        ),
    ]
    _stub_messages(fake_service, ["m1"], msgs)

    client = gmail.GmailClient.from_service(fake_service)
    result = client.fetch_unread()

    assert len(result) == 1
    e = result[0]
    assert e.id == "m1"
    assert e.sender == "alice@example.com"
    assert e.subject == "Hi"
    assert e.body == "Hello there"


@pytest.mark.fast
def test_fetch_unread_uses_unread_label_filter(fake_service: MagicMock) -> None:
    """fetch_unread must query labelIds=UNREAD — not pull every message."""
    _stub_messages(fake_service, [], [])
    client = gmail.GmailClient.from_service(fake_service)
    client.fetch_unread()

    list_call = fake_service.users.return_value.messages.return_value.list
    list_call.assert_called_once()
    kwargs = list_call.call_args.kwargs
    assert "UNREAD" in kwargs.get("labelIds", [])


@pytest.mark.fast
def test_fetch_unread_strips_name_from_sender(fake_service: MagicMock) -> None:
    """Gmail returns 'Bob Smith <bob@example.com>' — we want just the address."""
    msgs = [
        _gmail_message(
            msg_id="m1",
            sender="Bob Smith <bob@example.com>",
            subject="Hi",
            body="Hello",
        ),
    ]
    _stub_messages(fake_service, ["m1"], msgs)
    client = gmail.GmailClient.from_service(fake_service)
    result = client.fetch_unread()
    assert result[0].sender == "bob@example.com"


@pytest.mark.fast
def test_fetch_unread_handles_multipart_body(fake_service: MagicMock) -> None:
    """Real Gmail emails often come as multipart/alternative."""
    msg = {
        "id": "mp1",
        "labelIds": ["UNREAD", "INBOX"],
        "payload": {
            "headers": [
                {"name": "From", "value": "alice@example.com"},
                {"name": "Subject", "value": "Multipart"},
            ],
            "mimeType": "multipart/alternative",
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": _b64("plain body text")},
                },
                {
                    "mimeType": "text/html",
                    "body": {"data": _b64("<p>html body</p>")},
                },
            ],
        },
    }
    _stub_messages(fake_service, ["mp1"], [msg])
    client = gmail.GmailClient.from_service(fake_service)
    result = client.fetch_unread()
    assert "plain body text" in result[0].body
    # Prefer plain over html
    assert "<p>" not in result[0].body


@pytest.mark.fast
def test_fetch_unread_empty_inbox_returns_empty_list(fake_service: MagicMock) -> None:
    list_call = fake_service.users.return_value.messages.return_value.list
    list_call.return_value.execute.return_value = {}  # no "messages" key
    client = gmail.GmailClient.from_service(fake_service)
    assert client.fetch_unread() == []


@pytest.mark.fast
def test_fetch_unread_respects_limit(fake_service: MagicMock) -> None:
    msgs = [
        _gmail_message(msg_id=f"m{i}", sender="a@b.com", subject="x", body="x") for i in range(50)
    ]
    _stub_messages(fake_service, [m["id"] for m in msgs], msgs)
    client = gmail.GmailClient.from_service(fake_service)
    result = client.fetch_unread(limit=5)
    assert len(result) <= 5


# ─── apply_label ───────────────────────────────────────────────────────────


@pytest.mark.fast
def test_apply_label_calls_modify_with_addLabelIds(fake_service: MagicMock) -> None:
    # Pretend label "Sentinel/Action" already exists with id Label_42
    labels_list = fake_service.users.return_value.labels.return_value.list
    labels_list.return_value.execute.return_value = {
        "labels": [{"id": "Label_42", "name": "Sentinel/Action"}]
    }
    modify_call = fake_service.users.return_value.messages.return_value.modify
    modify_call.return_value.execute.return_value = {}

    client = gmail.GmailClient.from_service(fake_service)
    client.apply_label("m1", "Sentinel/Action")

    modify_call.assert_called_once()
    body = modify_call.call_args.kwargs["body"]
    assert "Label_42" in body["addLabelIds"]
    # Crucially, never includes UNREAD removal here — that's mark_read's job
    assert "removeLabelIds" not in body or "UNREAD" not in body.get("removeLabelIds", [])


@pytest.mark.fast
def test_apply_label_creates_label_if_missing(fake_service: MagicMock) -> None:
    labels_list = fake_service.users.return_value.labels.return_value.list
    labels_list.return_value.execute.return_value = {"labels": []}  # no label yet
    labels_create = fake_service.users.return_value.labels.return_value.create
    labels_create.return_value.execute.return_value = {
        "id": "Label_99",
        "name": "Sentinel/NewLabel",
    }
    modify_call = fake_service.users.return_value.messages.return_value.modify
    modify_call.return_value.execute.return_value = {}

    client = gmail.GmailClient.from_service(fake_service)
    client.apply_label("m1", "Sentinel/NewLabel")

    labels_create.assert_called_once()
    create_kwargs = labels_create.call_args.kwargs
    assert create_kwargs["body"]["name"] == "Sentinel/NewLabel"


# ─── mark_read ──────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_mark_read_removes_unread_label(fake_service: MagicMock) -> None:
    modify_call = fake_service.users.return_value.messages.return_value.modify
    modify_call.return_value.execute.return_value = {}

    client = gmail.GmailClient.from_service(fake_service)
    client.mark_read("m1")

    modify_call.assert_called_once()
    body = modify_call.call_args.kwargs["body"]
    assert "UNREAD" in body["removeLabelIds"]


@pytest.mark.fast
def test_mark_read_does_not_add_any_labels(fake_service: MagicMock) -> None:
    modify_call = fake_service.users.return_value.messages.return_value.modify
    modify_call.return_value.execute.return_value = {}
    client = gmail.GmailClient.from_service(fake_service)
    client.mark_read("m1")
    body = modify_call.call_args.kwargs["body"]
    assert body.get("addLabelIds", []) == []


# ─── pii hygiene ────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_email_repr_does_not_leak_full_body() -> None:
    """Email object's repr should not dump the full body (could contain PII)."""
    e = gmail.Email(
        id="m1",
        sender="alice@example.com",
        subject="Test",
        body="x" * 5000,
    )
    r = repr(e)
    assert len(r) < 500  # truncated
    assert "x" * 5000 not in r
