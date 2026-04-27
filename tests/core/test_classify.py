"""Tests for sentinel.core.classify — written BEFORE the impl (RECR-R).

Per RECR rule "test the PIPELINE not the LLM output": the LLM client is
INJECTED. Tests use a fake client that returns scripted responses.
The real LLM client comes in Phase 4.
"""

from __future__ import annotations

from typing import Any

import pytest
from sentinel.core.classify import (
    Classification,
    Classifier,
    LLMClient,
    classify_keyword_only,
)

# ─── fake LLM client ────────────────────────────────────────────────────────


class FakeLLM:
    """Scripted LLM client. Records calls."""

    def __init__(self, scripted: dict[str, Any] | Exception) -> None:
        self.scripted = scripted
        self.calls: list[tuple[str, str]] = []

    def classify(self, subject: str, body: str) -> dict[str, Any]:
        self.calls.append((subject, body))
        if isinstance(self.scripted, Exception):
            raise self.scripted
        return self.scripted


# ─── output structure invariants ───────────────────────────────────────────


@pytest.mark.fast
def test_classification_is_a_dataclass_with_required_fields() -> None:
    c = Classification(category="meeting", confidence=0.9, reason="test")
    assert c.category == "meeting"
    assert c.confidence == 0.9
    assert c.reason == "test"


@pytest.mark.fast
def test_category_is_validated() -> None:
    """Category must be one of the allowed values."""
    with pytest.raises(ValueError, match="category"):
        Classification(category="bogus", confidence=0.5, reason="x")


@pytest.mark.fast
def test_confidence_in_zero_to_one() -> None:
    with pytest.raises(ValueError, match="confidence"):
        Classification(category="meeting", confidence=1.5, reason="x")
    with pytest.raises(ValueError, match="confidence"):
        Classification(category="meeting", confidence=-0.1, reason="x")


# ─── Classifier (LLM-backed) ───────────────────────────────────────────────


@pytest.mark.fast
def test_classifier_calls_llm() -> None:
    fake: LLMClient = FakeLLM({"category": "action", "confidence": 0.8, "reason": "please"})
    clf = Classifier(llm=fake)
    result = clf.classify("Reminder", "Please file the report")
    assert isinstance(result, Classification)
    assert result.category == "action"
    assert isinstance(fake, FakeLLM)
    assert len(fake.calls) == 1


@pytest.mark.fast
def test_classifier_passes_subject_and_body_to_llm() -> None:
    fake = FakeLLM({"category": "fyi", "confidence": 0.5, "reason": "info"})
    clf = Classifier(llm=fake)
    clf.classify("Hello", "World")
    assert fake.calls == [("Hello", "World")]


@pytest.mark.fast
@pytest.mark.parametrize(
    ("category", "confidence"),
    [
        ("meeting", 0.95),
        ("action", 0.7),
        ("fyi", 0.6),
    ],
)
def test_classifier_returns_each_valid_category(category: str, confidence: float) -> None:
    fake = FakeLLM({"category": category, "confidence": confidence, "reason": "x"})
    clf = Classifier(llm=fake)
    result = clf.classify("subj", "body")
    assert result.category == category
    assert result.confidence == confidence


# ─── failure modes — fail-closed to needs-review ───────────────────────────


@pytest.mark.fast
def test_llm_exception_falls_back_to_needs_review() -> None:
    """If the LLM raises, return needs-review (never silent mis-classify)."""
    fake = FakeLLM(RuntimeError("provider down"))
    clf = Classifier(llm=fake)
    result = clf.classify("subj", "body")
    assert result.category == "needs-review"
    assert "fail" in result.reason.lower() or "error" in result.reason.lower()


@pytest.mark.fast
def test_llm_returns_invalid_category_falls_back() -> None:
    fake = FakeLLM({"category": "nonsense", "confidence": 0.9, "reason": "x"})
    clf = Classifier(llm=fake)
    result = clf.classify("subj", "body")
    assert result.category == "needs-review"


@pytest.mark.fast
def test_llm_returns_missing_field_falls_back() -> None:
    fake = FakeLLM({"category": "meeting"})  # missing confidence + reason
    clf = Classifier(llm=fake)
    result = clf.classify("subj", "body")
    assert result.category == "needs-review"


# ─── keyword classifier (last-resort) ──────────────────────────────────────


@pytest.mark.fast
@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("Schedule a meeting", "Please book 30 min Tuesday 2pm", "meeting"),
        ("Reminder", "Please remind me to file the report", "action"),
        ("Newsletter", "Just sharing context. No action needed.", "fyi"),
        ("Hi", "How was your weekend?", "fyi"),
    ],
)
def test_keyword_classifier_routes_correctly(subject: str, body: str, expected: str) -> None:
    assert classify_keyword_only(subject, body) == expected


@pytest.mark.fast
def test_keyword_classifier_meeting_beats_action() -> None:
    """If both keywords appear, meeting wins (more specific)."""
    assert classify_keyword_only("Please schedule a meeting", "Please book Tuesday") == "meeting"
