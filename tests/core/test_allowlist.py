"""Tests for sentinel.core.allowlist — written BEFORE the impl (RECR-R)."""

from __future__ import annotations

import pytest
from sentinel.core import allowlist

# ─── is_approved ────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_exact_match_approved() -> None:
    assert allowlist.is_approved("alice@example.com", ["alice@example.com"]) is True


@pytest.mark.fast
def test_unknown_sender_rejected() -> None:
    assert allowlist.is_approved("eve@evil.com", ["alice@example.com"]) is False


@pytest.mark.fast
def test_empty_allowlist_rejects_everyone() -> None:
    assert allowlist.is_approved("alice@example.com", []) is False


@pytest.mark.fast
@pytest.mark.parametrize(
    ("sender", "approved"),
    [
        ("Alice@Example.com", "alice@example.com"),
        ("alice@EXAMPLE.com", "Alice@Example.com"),
        ("ALICE@example.COM", "alice@example.com"),
    ],
)
def test_case_insensitive_match(sender: str, approved: str) -> None:
    assert allowlist.is_approved(sender, [approved]) is True


@pytest.mark.fast
@pytest.mark.parametrize(
    "sender",
    [
        "  alice@example.com",
        "alice@example.com  ",
        "  alice@example.com  ",
        "\talice@example.com\t",
    ],
)
def test_whitespace_normalized_in_sender(sender: str) -> None:
    assert allowlist.is_approved(sender, ["alice@example.com"]) is True


@pytest.mark.fast
@pytest.mark.parametrize(
    "approved_entry",
    [
        "  alice@example.com",
        "alice@example.com  ",
        "  alice@example.com  ",
    ],
)
def test_whitespace_normalized_in_allowlist(approved_entry: str) -> None:
    assert allowlist.is_approved("alice@example.com", [approved_entry]) is True


@pytest.mark.fast
def test_multiple_senders_in_allowlist() -> None:
    al = ["alice@example.com", "bob@example.com", "carol@example.com"]
    assert allowlist.is_approved("bob@example.com", al) is True
    assert allowlist.is_approved("carol@example.com", al) is True
    assert allowlist.is_approved("dave@example.com", al) is False


@pytest.mark.fast
def test_substring_attack_rejected() -> None:
    """An attacker sending from 'foo+alice@example.com' must NOT match
    'alice@example.com' — substring matching would be a security hole."""
    assert allowlist.is_approved("evil-alice@example.com", ["alice@example.com"]) is False
    assert allowlist.is_approved("alice@example.com.attacker.com", ["alice@example.com"]) is False


@pytest.mark.fast
def test_empty_sender_rejected() -> None:
    assert allowlist.is_approved("", ["alice@example.com"]) is False


@pytest.mark.fast
def test_whitespace_only_sender_rejected() -> None:
    assert allowlist.is_approved("   ", ["alice@example.com"]) is False


# ─── parse_allowlist ────────────────────────────────────────────────────────


@pytest.mark.fast
def test_parse_allowlist_single_entry() -> None:
    assert allowlist.parse_allowlist("alice@example.com") == ["alice@example.com"]


@pytest.mark.fast
def test_parse_allowlist_comma_separated() -> None:
    assert allowlist.parse_allowlist("alice@example.com,bob@example.com") == [
        "alice@example.com",
        "bob@example.com",
    ]


@pytest.mark.fast
def test_parse_allowlist_handles_whitespace() -> None:
    raw = " alice@example.com , bob@example.com,  carol@example.com  "
    assert allowlist.parse_allowlist(raw) == [
        "alice@example.com",
        "bob@example.com",
        "carol@example.com",
    ]


@pytest.mark.fast
def test_parse_allowlist_empty_string_returns_empty_list() -> None:
    assert allowlist.parse_allowlist("") == []
    assert allowlist.parse_allowlist("   ") == []


@pytest.mark.fast
def test_parse_allowlist_drops_empty_entries() -> None:
    assert allowlist.parse_allowlist("alice@example.com,,bob@example.com") == [
        "alice@example.com",
        "bob@example.com",
    ]


@pytest.mark.fast
def test_parse_allowlist_lowercases() -> None:
    assert allowlist.parse_allowlist("Alice@Example.com,BOB@example.COM") == [
        "alice@example.com",
        "bob@example.com",
    ]


# ─── is_urgent ──────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_is_urgent_matches_listed_sender() -> None:
    assert allowlist.is_urgent("ceo@example.com", ["ceo@example.com"]) is True


@pytest.mark.fast
def test_is_urgent_case_insensitive() -> None:
    assert allowlist.is_urgent("CEO@Example.com", ["ceo@example.com"]) is True


@pytest.mark.fast
def test_is_urgent_returns_false_for_non_urgent() -> None:
    assert allowlist.is_urgent("alice@example.com", ["ceo@example.com"]) is False


@pytest.mark.fast
def test_is_urgent_empty_urgent_list() -> None:
    """Empty urgent list = nothing is urgent (allowed)."""
    assert allowlist.is_urgent("alice@example.com", []) is False
