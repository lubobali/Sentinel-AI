"""Sender allowlist enforcement.

The allowlist is the most important trust boundary in Sentinel-AI.
Every other safety check is best-effort against arbitrary input unless
the sender has been verified up front.

Rules:
- Exact match only (no substring, no domain wildcards).
- Case-insensitive (per RFC 5321 local-part is case-sensitive in theory,
  but in practice every mail provider treats it case-insensitive).
- Whitespace stripped from both sender and allowlist entries.
- Empty senders are always rejected.
"""

from __future__ import annotations

from collections.abc import Sequence


def _normalize(addr: str) -> str:
    return addr.strip().lower()


def is_approved(sender: str, allowlist: Sequence[str]) -> bool:
    s = _normalize(sender)
    if not s:
        return False
    return any(_normalize(a) == s for a in allowlist if a)


def is_urgent(sender: str, urgent_senders: Sequence[str]) -> bool:
    s = _normalize(sender)
    if not s:
        return False
    return any(_normalize(u) == s for u in urgent_senders if u)


def parse_allowlist(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    return [_normalize(part) for part in raw.split(",") if part.strip()]
