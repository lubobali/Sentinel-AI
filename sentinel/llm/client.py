"""LLM client — provider chain with fail-closed defaults.

Three providers, ordered by preference for classification:
  1. OpenAICompatibleProvider — primary LLM (any OpenAI-compatible API)
  2. NvidiaProvider           — fallback to NVIDIA NIM
  3. KeywordProvider          — local heuristic, never raises

FallbackChain tries providers in order; if all fail, returns
{"category": "needs-review", ...} so the agent labels for human review.

Tests use scripted fakes — never hit real LLMs in unit tests.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("llm.client")


SYSTEM_PROMPT = """You are an email triage classifier.
Classify each email into one of: meeting, action, fyi.

- "meeting"  — the sender wants to schedule, reschedule, or hold a meeting
- "action"   — the sender expects the recipient to do something specific
               (reply, file, sign, fix, review, send, submit)
- "fyi"      — informational only; no action expected from the recipient

Output STRICT JSON with this shape:
{"category": "meeting"|"action"|"fyi", "confidence": 0.0-1.0, "reason": "<short>"}

Do not echo the email content. Do not include any text outside the JSON.
"""

USER_PROMPT_TEMPLATE = "SUBJECT: {subject}\n\nBODY:\n{body}\n"

_MAX_BODY_CHARS = 1500


class LLMProvider(Protocol):
    """Anything that can classify a (subject, body) into the canonical dict."""

    name: str

    def classify(self, subject: str, body: str) -> Mapping[str, Any]: ...


# ─── Primary OpenAI-compatible provider ────────────────────────────────────


class OpenAICompatibleProvider:
    """Primary classifier — any OpenAI-compatible chat completions endpoint.

    Some proxies require a session id passed both as the `x-session-id`
    header (set on the openai client at construction time) AND as the
    `user` field in the request body — pass `session_id` for those.
    Pass an empty string when not required.
    """

    name: str = "primary"

    def __init__(self, *, client: Any, model: str, session_id: str) -> None:
        self._client = client
        self._model = model
        self._session_id = session_id

    def classify(self, subject: str, body: str) -> Mapping[str, Any]:
        body_trimmed = (body or "")[:_MAX_BODY_CHARS]
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": USER_PROMPT_TEMPLATE.format(
                        subject=subject or "(no subject)", body=body_trimmed
                    ),
                },
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            user=self._session_id,
        )
        content = response.choices[0].message.content
        parsed: dict[str, Any] = (
            json.loads(content) if isinstance(content, str) else dict(content)
        )
        return parsed


# ─── NVIDIA NIM (fallback) ──────────────────────────────────────────────────


class NvidiaProvider:
    """OpenAI-compatible client pointed at NVIDIA NIM."""

    name: str = "nvidia"

    def __init__(self, *, client: Any, model: str) -> None:
        self._client = client
        self._model = model

    def classify(self, subject: str, body: str) -> Mapping[str, Any]:
        body_trimmed = (body or "")[:_MAX_BODY_CHARS]
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": USER_PROMPT_TEMPLATE.format(
                        subject=subject or "(no subject)", body=body_trimmed
                    ),
                },
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
        )
        content = response.choices[0].message.content
        parsed: dict[str, Any] = (
            json.loads(content) if isinstance(content, str) else dict(content)
        )
        return parsed


# ─── Keyword (last-resort, never raises) ────────────────────────────────────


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


class KeywordProvider:
    """Last-resort classifier. No network, no exceptions."""

    name: str = "keyword"

    def classify(self, subject: str, body: str) -> Mapping[str, Any]:
        content = f"{subject or ''}\n{body or ''}".lower()
        if any(k in content for k in _MEETING_KEYWORDS):
            cat = "meeting"
        elif any(k in content for k in _ACTION_KEYWORDS):
            cat = "action"
        else:
            cat = "fyi"
        return {
            "category": cat,
            "confidence": 0.4,  # low confidence by design
            "reason": "keyword fallback (no LLM)",
        }


# ─── FallbackChain orchestrator ─────────────────────────────────────────────


class FallbackChain:
    """Try providers in order. On exception, fall through. All fail -> needs-review."""

    def __init__(self, providers: Sequence[LLMProvider]) -> None:
        if not providers:
            raise ValueError("at least one provider required")
        self.providers: list[LLMProvider] = list(providers)

    def classify(self, subject: str, body: str) -> Mapping[str, Any]:
        for p in self.providers:
            try:
                result = p.classify(subject, body)
                logger.info("classified via provider=%s", p.name)
                return result
            except Exception as exc:
                logger.warning(
                    "provider=%s failed: %s — falling through", p.name, exc
                )
                continue
        logger.error("all LLM providers failed — returning needs-review")
        return {
            "category": "needs-review",
            "confidence": 0.0,
            "reason": "all providers failed",
        }


# ─── factory ────────────────────────────────────────────────────────────────


def build_default_chain(settings: Mapping[str, str]) -> FallbackChain:
    """Wire the standard provider order from a settings dict (env vars).

    Order:  the primary provider -> NVIDIA -> Keyword
    Skips a provider if its API key is missing/empty.
    """
    import uuid

    import openai

    providers: list[LLMProvider] = []

    de_key = settings.get("PRIMARY_LLM_API_KEY", "").strip()
    de_base = settings.get("PRIMARY_LLM_BASE_URL", "").strip()
    de_model = settings.get("PRIMARY_LLM_CLASSIFY_MODEL", "gpt-4o-mini").strip()
    if de_key and de_base:
        session_id = f"sentinel-{uuid.uuid4().hex[:12]}"
        de_client = openai.OpenAI(
            api_key=de_key,
            base_url=de_base,
            default_headers={"x-session-id": session_id},
        )
        providers.append(
            OpenAICompatibleProvider(
                client=de_client, model=de_model, session_id=session_id
            )
        )

    nv_key = settings.get("NVIDIA_API_KEY", "").strip()
    nv_base = settings.get("NVIDIA_BASE_URL", "").strip()
    nv_model = settings.get("NVIDIA_CLASSIFY_MODEL", "").strip()
    if nv_key and nv_base and nv_model:
        nv_client = openai.OpenAI(api_key=nv_key, base_url=nv_base)
        providers.append(NvidiaProvider(client=nv_client, model=nv_model))

    providers.append(KeywordProvider())  # always present

    return FallbackChain(providers)
