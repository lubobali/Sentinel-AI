"""Tests for sentinel.observability.logging — written BEFORE the impl (RECR-R)."""

from __future__ import annotations

import io
import json
import logging
import re

import pytest
from sentinel.observability import logging as obs_logging


@pytest.fixture(autouse=True)
def _reset_logging_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force re-configuration each test, and reset the trace_id contextvar."""
    monkeypatch.setattr(obs_logging, "_CONFIGURED", False)
    sentinel_logger = logging.getLogger("sentinel")
    sentinel_logger.handlers.clear()
    # Reset trace_id to default (None) so each test sees a clean slate.
    token = obs_logging._trace_id_var.set(None)
    yield
    obs_logging._trace_id_var.reset(token)
    sentinel_logger.handlers.clear()


def _capture_logs(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    """Redirect the sentinel logger's stream handler to a buffer we can read."""
    buf = io.StringIO()

    def configure_to_buffer(level: str | None = None) -> None:
        obs_logging._CONFIGURED = False
        # Re-call configure but swap the handler stream after.
        obs_logging.configure(level)
        for h in logging.getLogger("sentinel").handlers:
            if isinstance(h, logging.StreamHandler):
                h.setStream(buf)

    configure_to_buffer()
    return buf


# ─── hash_sender ────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_hash_sender_is_stable() -> None:
    a = obs_logging.hash_sender("alice@example.com")
    b = obs_logging.hash_sender("alice@example.com")
    assert a == b


@pytest.mark.fast
def test_hash_sender_normalizes_case_and_whitespace() -> None:
    a = obs_logging.hash_sender("Alice@Example.com")
    b = obs_logging.hash_sender("  alice@example.com  ")
    c = obs_logging.hash_sender("alice@example.com")
    assert a == b == c


@pytest.mark.fast
def test_hash_sender_is_16_hex_chars() -> None:
    h = obs_logging.hash_sender("alice@example.com")
    assert len(h) == 16
    assert re.fullmatch(r"[0-9a-f]{16}", h) is not None


@pytest.mark.fast
def test_hash_sender_does_not_contain_pii() -> None:
    addr = "alice.smith@example.com"
    h = obs_logging.hash_sender(addr)
    assert "alice" not in h.lower()
    assert "smith" not in h.lower()
    assert "example" not in h.lower()


@pytest.mark.fast
def test_hash_sender_different_inputs_differ() -> None:
    a = obs_logging.hash_sender("alice@example.com")
    b = obs_logging.hash_sender("bob@example.com")
    assert a != b


# ─── trace id ───────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_new_trace_id_returns_16_hex_chars() -> None:
    tid = obs_logging.new_trace_id()
    assert len(tid) == 16
    assert re.fullmatch(r"[0-9a-f]{16}", tid) is not None


@pytest.mark.fast
def test_new_trace_id_is_unique_per_call() -> None:
    a = obs_logging.new_trace_id()
    b = obs_logging.new_trace_id()
    assert a != b


@pytest.mark.fast
def test_current_trace_id_starts_none() -> None:
    # Fixture reset the contextvar; verify default is None
    assert obs_logging.current_trace_id() is None


@pytest.mark.fast
def test_current_trace_id_returns_set_value() -> None:
    tid = obs_logging.new_trace_id()
    assert obs_logging.current_trace_id() == tid


# ─── configure / get_logger ─────────────────────────────────────────────────


@pytest.mark.fast
def test_get_logger_returns_namespaced_logger() -> None:
    logger = obs_logging.get_logger("heartbeat")
    assert logger.name == "sentinel.heartbeat"


@pytest.mark.fast
def test_configure_is_idempotent() -> None:
    obs_logging.configure()
    n1 = len(logging.getLogger("sentinel").handlers)
    obs_logging.configure()
    n2 = len(logging.getLogger("sentinel").handlers)
    assert n1 == n2 == 1


@pytest.mark.fast
def test_log_output_is_valid_json(monkeypatch: pytest.MonkeyPatch) -> None:
    buf = _capture_logs(monkeypatch)
    logger = obs_logging.get_logger("test")
    logger.info("hello world")
    line = buf.getvalue().strip()
    assert line, "expected at least one log line"
    record = json.loads(line)
    assert isinstance(record, dict)


@pytest.mark.fast
def test_log_record_has_required_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    buf = _capture_logs(monkeypatch)
    logger = obs_logging.get_logger("test")
    logger.info("hello")
    record = json.loads(buf.getvalue().strip().splitlines()[-1])
    for field in ("ts", "level", "logger", "message"):
        assert field in record, f"missing {field}: {record}"


@pytest.mark.fast
def test_log_record_carries_trace_id(monkeypatch: pytest.MonkeyPatch) -> None:
    buf = _capture_logs(monkeypatch)
    tid = obs_logging.new_trace_id()
    logger = obs_logging.get_logger("test")
    logger.info("with trace")
    record = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert record.get("trace_id") == tid


@pytest.mark.fast
def test_log_record_trace_id_is_none_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buf = _capture_logs(monkeypatch)
    # Fixture has already reset the contextvar to None.
    logger = obs_logging.get_logger("test")
    logger.info("no trace")
    record = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert record.get("trace_id") is None


@pytest.mark.fast
def test_log_event_merges_extra_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    buf = _capture_logs(monkeypatch)
    logger = obs_logging.get_logger("heartbeat")
    obs_logging.log_event(
        logger,
        "classified",
        email_id="e42",
        sender_hash=obs_logging.hash_sender("alice@example.com"),
        category="action",
    )
    record = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert record["email_id"] == "e42"
    assert record["category"] == "action"
    assert record["sender_hash"] == obs_logging.hash_sender("alice@example.com")
    # PII never makes it in
    assert "alice" not in json.dumps(record).lower()


@pytest.mark.fast
def test_log_level_respects_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    obs_logging._CONFIGURED = False
    logging.getLogger("sentinel").handlers.clear()
    obs_logging.configure()
    assert logging.getLogger("sentinel").level == logging.WARNING


@pytest.mark.fast
def test_no_secret_can_leak_through_normal_logger_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Belt-and-suspenders: if caller doesn't pass secrets, none can appear."""
    buf = _capture_logs(monkeypatch)
    logger = obs_logging.get_logger("test")
    logger.info("safe message")
    out = buf.getvalue()
    forbidden = ("api_key", "secret", "password", "token", "bearer")
    for word in forbidden:
        assert word not in out.lower(), f"unexpected sensitive word in logs: {word}"
