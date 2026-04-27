"""Tests for sentinel.api.main — FastAPI app, RECR-R first.

Endpoints:
- GET  /healthz        liveness, no auth
- GET  /readyz         readiness (DB + Gmail token check), no auth
- GET  /metrics        Prometheus, no auth
- POST /heartbeat      trigger one heartbeat cycle, requires X-API-Key
- GET  /digest         today's emails, requires X-API-Key
- GET  /urgent         urgent emails today, requires X-API-Key
- GET  /status         service summary, requires X-API-Key

API key middleware accepts SENTINEL_API_KEY_PRIMARY OR SECONDARY (rotation).
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sentinel.api.main import build_app

PRIMARY = "test-primary-key"
SECONDARY = "test-secondary-key"


@pytest.fixture
def app_deps() -> dict[str, MagicMock]:
    return {
        "agent": MagicMock(name="agent"),
        "store": MagicMock(name="store"),
        "mail": MagicMock(name="mail"),
    }


@pytest.fixture
def client(app_deps: dict[str, MagicMock]) -> Iterator[TestClient]:
    app = build_app(
        primary_key=PRIMARY,
        secondary_key=SECONDARY,
        agent=app_deps["agent"],
        store=app_deps["store"],
        mail=app_deps["mail"],
    )
    with TestClient(app) as c:
        yield c


# ─── liveness / readiness / metrics (no auth) ──────────────────────────────


@pytest.mark.fast
def test_healthz_returns_200(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


@pytest.mark.fast
def test_healthz_does_not_require_auth(client: TestClient) -> None:
    r = client.get("/healthz")  # no X-API-Key header
    assert r.status_code == 200


@pytest.mark.fast
def test_readyz_returns_200_when_deps_ok(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    app_deps["store"].size.return_value = 0
    r = client.get("/readyz")
    assert r.status_code == 200


@pytest.mark.fast
def test_readyz_returns_503_when_store_broken(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    app_deps["store"].size.side_effect = RuntimeError("db down")
    r = client.get("/readyz")
    assert r.status_code == 503


@pytest.mark.fast
def test_metrics_returns_prometheus_text(client: TestClient) -> None:
    r = client.get("/metrics")
    assert r.status_code == 200
    # Prometheus text exposition format
    assert r.headers["content-type"].startswith("text/plain")
    assert "# HELP" in r.text or "# TYPE" in r.text


# ─── auth middleware ───────────────────────────────────────────────────────


@pytest.mark.fast
def test_status_requires_api_key(client: TestClient) -> None:
    r = client.get("/status")
    assert r.status_code == 401


@pytest.mark.fast
def test_status_accepts_primary_key(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    app_deps["store"].size.return_value = 0
    r = client.get("/status", headers={"X-API-Key": PRIMARY})
    assert r.status_code == 200


@pytest.mark.fast
def test_status_accepts_secondary_key(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    """Rotation: both PRIMARY and SECONDARY work simultaneously."""
    app_deps["store"].size.return_value = 0
    r = client.get("/status", headers={"X-API-Key": SECONDARY})
    assert r.status_code == 200


@pytest.mark.fast
def test_wrong_key_rejected(client: TestClient) -> None:
    r = client.get("/status", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


# ─── /heartbeat ────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_heartbeat_calls_agent(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    fake_result = MagicMock()
    fake_result.status = "HEARTBEAT_OK"
    fake_result.processed = 3
    fake_result.skipped_unapproved = 0
    fake_result.skipped_already_seen = 0
    fake_result.injections_blocked = 0
    fake_result.duration_ms = 42.5
    app_deps["agent"].heartbeat.return_value = fake_result

    r = client.post("/heartbeat", headers={"X-API-Key": PRIMARY})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "HEARTBEAT_OK"
    assert body["processed"] == 3
    app_deps["agent"].heartbeat.assert_called_once()


# ─── /status ───────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_status_returns_summary(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    app_deps["store"].size.return_value = 42
    r = client.get("/status", headers={"X-API-Key": PRIMARY})
    body = r.json()
    assert body["service"] == "sentinel-ai"
    assert "processed_emails" in body
    assert body["processed_emails"] == 42


# ─── /digest ───────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_digest_groups_by_category(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    """digest returns counts per category and a flat list of items."""
    # store.recent_classifications returns a list of dicts
    app_deps["store"].recent_classifications.return_value = [
        {"category": "fyi", "subject": "newsletter", "sender_hash": "abc123"},
        {"category": "action", "subject": "expense reminder", "sender_hash": "def456"},
        {"category": "fyi", "subject": "weekly update", "sender_hash": "abc123"},
    ]
    r = client.get("/digest", headers={"X-API-Key": PRIMARY})
    assert r.status_code == 200
    body = r.json()
    assert body["counts"]["fyi"] == 2
    assert body["counts"]["action"] == 1
    assert "items" in body


# ─── /urgent ───────────────────────────────────────────────────────────────


@pytest.mark.fast
def test_urgent_returns_only_urgent_items(
    client: TestClient, app_deps: dict[str, MagicMock]
) -> None:
    app_deps["store"].recent_urgent.return_value = [
        {"sender_hash": "ceo123", "subject": "ASAP", "category": "action"},
    ]
    r = client.get("/urgent", headers={"X-API-Key": PRIMARY})
    body = r.json()
    assert body["count"] == 1
    assert len(body["items"]) == 1


# ─── rate limiting ─────────────────────────────────────────────────────────


@pytest.mark.fast
def test_rate_limit_enforced_on_heartbeat() -> None:
    """POST /heartbeat is throttled hard (5/min)."""
    deps = {
        "agent": MagicMock(),
        "store": MagicMock(),
        "mail": MagicMock(),
    }
    fake_result = MagicMock()
    fake_result.status = "HEARTBEAT_OK"
    fake_result.processed = 0
    fake_result.skipped_unapproved = 0
    fake_result.skipped_already_seen = 0
    fake_result.injections_blocked = 0
    fake_result.duration_ms = 1.0
    deps["agent"].heartbeat.return_value = fake_result
    app = build_app(
        primary_key=PRIMARY,
        secondary_key=SECONDARY,
        agent=deps["agent"],
        store=deps["store"],
        mail=deps["mail"],
        heartbeat_per_minute=2,  # tight limit for the test
    )
    with TestClient(app) as c:
        r1 = c.post("/heartbeat", headers={"X-API-Key": PRIMARY})
        r2 = c.post("/heartbeat", headers={"X-API-Key": PRIMARY})
        r3 = c.post("/heartbeat", headers={"X-API-Key": PRIMARY})  # over limit
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429


@pytest.mark.fast
def test_healthz_is_NOT_rate_limited(client: TestClient) -> None:
    """Operational endpoints must never be throttled (k8s probes etc.)."""
    for _ in range(20):
        r = client.get("/healthz")
        assert r.status_code == 200
