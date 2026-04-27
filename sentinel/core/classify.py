"""Email triage classifier.

The Classifier delegates to an LLM client (Protocol). Real LLM clients
(OpenAI-compatible proxy, NVIDIA NIM) are implemented in Phase 4. Tests here
use scripted fakes — we test the PIPELINE, not LLM output.

Categories (closed set):
- meeting       — calendar event needed
- action        — recipient must do something
- fyi           — informational, no action required
- needs-review  — fail-closed sentinel: classifier couldn't decide

The keyword classifier (classify_keyword_only) is the LAST-resort
fallback when both LLM providers are down. Same logic as the homework
fix.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("classify")

VALID_CATEGORIES: frozenset[str] = frozenset({"meeting", "action", "fyi", "needs-review"})


@dataclass(frozen=True)
class Classification:
    category: str
    confidence: float
    reason: str

    def __post_init__(self) -> None:
        if self.category not in VALID_CATEGORIES:
            raise ValueError(
                f"category must be one of {sorted(VALID_CATEGORIES)}, got {self.category!r}"
            )
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be in [0, 1], got {self.confidence}")


class LLMClient(Protocol):
    """Anything that can classify an email subject+body."""

    def classify(self, subject: str, body: str) -> Mapping[str, Any]: ...


_NEEDS_REVIEW = Classification(
    category="needs-review",
    confidence=0.0,
    reason="classifier failed — defaulting to needs-review (fail-closed)",
)


class Classifier:
    """LLM-backed classifier with fail-closed defaults."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def classify(self, subject: str, body: str) -> Classification:
        try:
            raw = self._llm.classify(subject, body)
        except Exception as exc:
            logger.error("LLM classify raised: %s", exc)
            return Classification(
                category="needs-review",
                confidence=0.0,
                reason=f"llm error: {type(exc).__name__}",
            )

        try:
            category = str(raw["category"])
            confidence = float(raw["confidence"])
            reason = str(raw["reason"])
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("LLM returned malformed payload: %s", exc)
            return _NEEDS_REVIEW

        if category not in VALID_CATEGORIES or category == "needs-review":
            logger.warning("LLM returned invalid category=%r — fail closed", category)
            return _NEEDS_REVIEW

        try:
            return Classification(category=category, confidence=confidence, reason=reason)
        except ValueError as exc:
            logger.warning("Classification ctor rejected payload: %s", exc)
            return _NEEDS_REVIEW


# ─── keyword fallback (last-resort, no LLM) ─────────────────────────────────

_MEETING_KEYWORDS: tuple[str, ...] = (
    "meeting",
    "schedule",
    "reschedule",
    "calendar invite",
    "book a time",
    "set up a call",
    "30 min",
    "30 minutes",
    "book 30",
    "book a meeting",
    "schedule a call",
)

_ACTION_KEYWORDS: tuple[str, ...] = (
    "please remind",
    "please send",
    "please submit",
    "please review",
    "please complete",
    "please fix",
    "please file",
    "action required",
    "deadline",
    "asap",
    "needs your attention",
    "remind me",
)


def classify_keyword_only(subject: str, body: str) -> str:
    content = f"{subject}\n{body}".lower()
    if any(k in content for k in _MEETING_KEYWORDS):
        return "meeting"
    if any(k in content for k in _ACTION_KEYWORDS):
        return "action"
    return "fyi"
