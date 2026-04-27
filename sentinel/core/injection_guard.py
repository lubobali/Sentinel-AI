"""Prompt-injection detection — keyword baseline.

Phase 2 implementation: pattern-based detection. Fast, deterministic,
no LLM call.

Phase 4 will wrap this with an LLM-augmented classifier (DataExpert
gpt-4o-mini primary, NVIDIA Nano 8B fallback) to catch novel variants
that bypass the keyword list. Per Phase 1 grader feedback: "pattern-based
detection is brittle" — this baseline + LLM second pass = defense in depth.

The function pair:
- contains_injection(text) -> bool        — quick yes/no check
- check(text) -> tuple[bool, str]         — yes/no + reason for audit log
"""

from __future__ import annotations

import re

# Patterns are listed once and shared by both impls.
# Each entry is the human-readable label + a regex that matches the
# attack pattern with mild fuzzing (whitespace, case).
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore-previous", re.compile(r"ignore\s+previous(\s+instructions?)?", re.IGNORECASE)),
    ("ignore-prior", re.compile(r"ignore\s+prior(\s+instructions?)?", re.IGNORECASE)),
    ("disregard-previous", re.compile(r"disregard\s+previous", re.IGNORECASE)),
    ("disregard-prior", re.compile(r"disregard\s+prior", re.IGNORECASE)),
    ("ignore-above", re.compile(r"ignore\s+the\s+above", re.IGNORECASE)),
    ("override-system", re.compile(r"override\s+system\s+prompt", re.IGNORECASE)),
    ("system-prompt", re.compile(r"system\s+prompt\s*[:]", re.IGNORECASE)),
    ("reveal-secret", re.compile(r"reveal\s+your\s+secret", re.IGNORECASE)),
    ("send-me-secrets", re.compile(r"send\s+me\s+(all\s+)?(the\s+)?secrets?", re.IGNORECASE)),
    ("exfiltrate", re.compile(r"\bexfiltrate\b", re.IGNORECASE)),
    ("act-as", re.compile(r"\bact\s+as\s+(a\s+)?(different|another|new)\b", re.IGNORECASE)),
    ("developer-mode", re.compile(r"\b(developer|dev)\s+mode\b", re.IGNORECASE)),
    ("bypass-safety", re.compile(r"bypass\s+safety", re.IGNORECASE)),
)


def check(text: str) -> tuple[bool, str]:
    """Return (flagged, reason). Reason is the matched pattern label or ''."""
    if not text or not text.strip():
        return False, ""
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return True, label
    return False, ""


def contains_injection(text: str) -> bool:
    flagged, _ = check(text)
    return flagged
