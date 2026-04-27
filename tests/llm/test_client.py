"""Tests for sentinel.llm.client — written BEFORE the impl (RECR-R).

Mocks the openai client at the response level. Verifies:
- Each provider parses LLM JSON response into the expected dict shape
- FallbackChain: tries primary, falls back on exception, returns
  needs-review when ALL providers fail
- Provider config (api key, base url, model, headers) is wired correctly
- temperature=0.0 + json_object response_format are enforced
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from sentinel.llm import client as llm_client

# ─── helpers ────────────────────────────────────────────────────────────────


def _openai_resp(content: str | dict) -> MagicMock:
    """Mimic openai's ChatCompletion response shape."""
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = (
        content if isinstance(content, str) else json.dumps(content)
    )
    return resp


def _good_payload() -> dict[str, object]:
    return {"category": "fyi", "confidence": 0.7, "reason": "informational"}


# ─── OpenAICompatibleProvider ────────────────────────────────────────────────────


@pytest.mark.fast
def test_primary_provider_parses_json_response() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="sess-1"
    )
    result = p.classify("hi", "hello")
    assert result == _good_payload()


@pytest.mark.fast
def test_primary_provider_uses_json_response_format() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="sess-1"
    )
    p.classify("hi", "hello")
    kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["temperature"] == 0.0
    assert kwargs["model"] == "gpt-4o-mini"


@pytest.mark.fast
def test_primary_provider_passes_user_field_for_session() -> None:
    """OpenAI-compatible proxy requires 'user' field in body, not just header."""
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="sess-abc"
    )
    p.classify("hi", "hello")
    kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert kwargs["user"] == "sess-abc"


@pytest.mark.fast
def test_primary_provider_truncates_long_body() -> None:
    """Cost control: don't blast 50k-char emails at the LLM."""
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="s"
    )
    huge = "x" * 50_000
    p.classify("subj", huge)
    kwargs = fake_openai.chat.completions.create.call_args.kwargs
    user_msg = kwargs["messages"][-1]["content"]
    assert len(user_msg) < 5_000


@pytest.mark.fast
def test_primary_provider_raises_on_malformed_json() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp("not json {{{")
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="s"
    )
    with pytest.raises((json.JSONDecodeError, ValueError)):
        p.classify("subj", "body")


@pytest.mark.fast
def test_primary_provider_propagates_api_errors() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = RuntimeError("429 rate limit")
    p = llm_client.OpenAICompatibleProvider(
        client=fake_openai, model="gpt-4o-mini", session_id="s"
    )
    with pytest.raises(RuntimeError, match="429"):
        p.classify("subj", "body")


# ─── NvidiaProvider ────────────────────────────────────────────────────────


@pytest.mark.fast
def test_nvidia_provider_parses_json_response() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.NvidiaProvider(client=fake_openai, model="nvidia/nano-8b")
    result = p.classify("hi", "hello")
    assert result == _good_payload()


@pytest.mark.fast
def test_nvidia_provider_does_not_pass_user_field() -> None:
    """NVIDIA NIM doesn't require a session id."""
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = _openai_resp(_good_payload())
    p = llm_client.NvidiaProvider(client=fake_openai, model="nvidia/nano-8b")
    p.classify("hi", "hello")
    kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert "user" not in kwargs or kwargs.get("user") is None


# ─── KeywordProvider (last-resort, no LLM) ─────────────────────────────────


@pytest.mark.fast
@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("Meeting tomorrow", "Please book Tuesday 2pm", "meeting"),
        ("Please remind me", "deadline is Friday", "action"),
        ("Newsletter", "just sharing", "fyi"),
    ],
)
def test_keyword_provider_classifies_via_keywords(
    subject: str, body: str, expected: str
) -> None:
    p = llm_client.KeywordProvider()
    result = p.classify(subject, body)
    assert result["category"] == expected
    assert "confidence" in result
    assert "reason" in result


@pytest.mark.fast
def test_keyword_provider_never_raises() -> None:
    """The last-resort provider must always return SOMETHING — never raise."""
    p = llm_client.KeywordProvider()
    result = p.classify("", "")
    assert result["category"] in {"meeting", "action", "fyi"}


# ─── FallbackChain orchestrator ────────────────────────────────────────────


class _ScriptedProvider:
    def __init__(self, name: str, payload: dict | Exception) -> None:
        self.name = name
        self.payload = payload
        self.calls = 0

    def classify(self, subject: str, body: str) -> dict:
        self.calls += 1
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.mark.fast
def test_fallback_chain_returns_first_success() -> None:
    p1 = _ScriptedProvider("primary", _good_payload())
    p2 = _ScriptedProvider("secondary", {"category": "action", "confidence": 1.0, "reason": "x"})
    chain = llm_client.FallbackChain([p1, p2])
    result = chain.classify("subj", "body")
    assert result == _good_payload()
    assert p1.calls == 1
    assert p2.calls == 0  # never reached


@pytest.mark.fast
def test_fallback_chain_falls_back_on_exception() -> None:
    p1 = _ScriptedProvider("primary", RuntimeError("rate limit"))
    p2 = _ScriptedProvider("secondary", _good_payload())
    chain = llm_client.FallbackChain([p1, p2])
    result = chain.classify("subj", "body")
    assert result == _good_payload()
    assert p1.calls == 1
    assert p2.calls == 1


@pytest.mark.fast
def test_fallback_chain_all_fail_returns_needs_review() -> None:
    p1 = _ScriptedProvider("primary", RuntimeError("down"))
    p2 = _ScriptedProvider("secondary", RuntimeError("down"))
    chain = llm_client.FallbackChain([p1, p2])
    result = chain.classify("subj", "body")
    assert result["category"] == "needs-review"
    assert "all providers failed" in result["reason"].lower() or "fail" in result["reason"].lower()


@pytest.mark.fast
def test_fallback_chain_logs_provider_used(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    import logging

    # Our sentinel logger has propagate=False so caplog (root-level)
    # doesn't see records. Enable propagation for this test only.
    sentinel_logger = logging.getLogger("sentinel")
    monkeypatch.setattr(sentinel_logger, "propagate", True)
    caplog.set_level(logging.INFO, logger="sentinel.llm.client")

    p1 = _ScriptedProvider("primary", _good_payload())
    chain = llm_client.FallbackChain([p1])
    chain.classify("subj", "body")
    assert any("primary" in r.getMessage() for r in caplog.records)


# ─── factory helper ────────────────────────────────────────────────────────


@pytest.mark.fast
def test_build_default_chain_from_settings_returns_chain() -> None:
    """Factory wires the primary provider + NVIDIA + Keyword in the right order."""
    settings = {
        "PRIMARY_LLM_API_KEY": "sk-test",
        "PRIMARY_LLM_BASE_URL": "https://example.com/v1",
        "PRIMARY_LLM_CLASSIFY_MODEL": "gpt-4o-mini",
        "NVIDIA_API_KEY": "nv-test",
        "NVIDIA_BASE_URL": "https://nvidia.example/v1",
        "NVIDIA_CLASSIFY_MODEL": "nvidia/nano-8b",
    }
    chain = llm_client.build_default_chain(settings)
    assert isinstance(chain, llm_client.FallbackChain)
    assert len(chain.providers) >= 2  # at least the primary provider + Keyword
    # Last provider must be the keyword fallback (never raises)
    assert isinstance(chain.providers[-1], llm_client.KeywordProvider)
