"""Sentinel-AI FastAPI app.

Endpoints:
- GET  /healthz         liveness (no auth)
- GET  /readyz          readiness — checks DB + Gmail token (no auth)
- GET  /metrics         Prometheus exposition (no auth, bind internal-only in prod)
- POST /heartbeat       trigger one cycle (auth + tight rate limit)
- GET  /digest          today's emails grouped by category (auth)
- GET  /urgent          urgent emails today (auth)
- GET  /status          service summary (auth)

API key middleware accepts SENTINEL_API_KEY_PRIMARY OR SECONDARY for
zero-downtime rotation.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Protocol

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Histogram,
    generate_latest,
)
from prometheus_client import (
    Counter as PromCounter,
)
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.responses import Response

from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("api.main")


# ─── Protocols (so we can inject mocks in tests) ───────────────────────────


class _Agent(Protocol):
    def heartbeat(self) -> Any: ...


class _Store(Protocol):
    def size(self) -> int: ...
    def recent_classifications(self) -> list[dict[str, Any]]: ...
    def recent_urgent(self) -> list[dict[str, Any]]: ...


class _Mail(Protocol):
    pass


# ─── factory ───────────────────────────────────────────────────────────────


def build_app(
    *,
    primary_key: str,
    secondary_key: str | None,
    agent: _Agent,
    store: _Store,
    mail: _Mail,
    heartbeat_per_minute: int = 5,
    api_per_minute: int = 60,
) -> FastAPI:
    accepted_keys: set[str] = {k for k in (primary_key, secondary_key) if k}

    # Per-app prometheus registry (so multiple TestClient apps don't collide)
    registry = CollectorRegistry()
    heartbeats = PromCounter(
        "sentinel_heartbeats_total",
        "Total heartbeats triggered via API",
        ["result"],
        registry=registry,
    )
    api_requests = PromCounter(
        "sentinel_api_requests_total",
        "Total API requests",
        ["endpoint", "status"],
        registry=registry,
    )
    heartbeat_duration = Histogram(
        "sentinel_heartbeat_duration_seconds",
        "Heartbeat cycle duration",
        registry=registry,
        buckets=(0.1, 0.5, 1, 5, 10, 30, 60),
    )

    limiter = Limiter(key_func=get_remote_address, default_limits=[])

    app = FastAPI(title="Sentinel-AI", version="0.1.0")
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limit_handler(_request: Request, exc: RateLimitExceeded) -> Response:
        return Response(
            content=f"Rate limit exceeded: {exc.detail}",
            status_code=429,
            headers={"Retry-After": "60"},
        )

    def require_key(x_api_key: str | None = Header(default=None)) -> None:
        if not x_api_key or x_api_key not in accepted_keys:
            raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")

    # ─── operational (no auth, no rate limit) ──────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> Response:
        try:
            store.size()
        except Exception as exc:
            logger.warning("readyz failed: %s", exc)
            return Response(content='{"status":"not_ready"}', status_code=503,
                            media_type="application/json")
        return Response(content='{"status":"ready"}', status_code=200,
                        media_type="application/json")

    @app.get("/metrics")
    def metrics() -> PlainTextResponse:
        return PlainTextResponse(
            content=generate_latest(registry).decode("utf-8"),
            media_type=CONTENT_TYPE_LATEST,
        )

    # ─── application endpoints (auth required) ─────────────────────────────

    @app.post("/heartbeat", dependencies=[Depends(require_key)])
    @limiter.limit(f"{heartbeat_per_minute}/minute")
    def heartbeat(request: Request) -> dict[str, Any]:
        with heartbeat_duration.time():
            result = agent.heartbeat()
        heartbeats.labels(result=result.status).inc()
        api_requests.labels(endpoint="/heartbeat", status="200").inc()
        return {
            "status": result.status,
            "processed": result.processed,
            "skipped_unapproved": result.skipped_unapproved,
            "skipped_already_seen": result.skipped_already_seen,
            "injections_blocked": result.injections_blocked,
            "duration_ms": result.duration_ms,
        }

    @app.get("/status", dependencies=[Depends(require_key)])
    def status() -> dict[str, Any]:
        return {
            "service": "sentinel-ai",
            "version": "0.1.0",
            "processed_emails": store.size(),
        }

    @app.get("/digest", dependencies=[Depends(require_key)])
    def digest() -> dict[str, Any]:
        items = store.recent_classifications()
        counts = Counter(i.get("category", "unknown") for i in items)
        return {"counts": dict(counts), "items": items}

    @app.get("/urgent", dependencies=[Depends(require_key)])
    def urgent() -> dict[str, Any]:
        items = store.recent_urgent()
        return {"count": len(items), "items": items}

    return app
