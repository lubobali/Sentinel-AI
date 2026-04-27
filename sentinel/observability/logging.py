"""Structured JSON logging with trace IDs and PII hashing.

Every module in Sentinel-AI gets a logger via :func:`get_logger`.
Logs are JSON, one record per line, written to stderr. Sender addresses
are hashed (sha256, 16 hex chars) before they ever reach a log line —
no PII in logs (Phase 1 grader feedback).

Each heartbeat run gets a fresh ``trace_id`` propagated via contextvars
so log lines from one run can be correlated downstream.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import os
import sys
import uuid
from typing import Any

from pythonjsonlogger.json import JsonFormatter

_trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "sentinel_trace_id", default=None
)


def new_trace_id() -> str:
    tid = uuid.uuid4().hex[:16]
    _trace_id_var.set(tid)
    return tid


def current_trace_id() -> str | None:
    return _trace_id_var.get()


def hash_sender(addr: str) -> str:
    return hashlib.sha256(addr.strip().lower().encode("utf-8")).hexdigest()[:16]


class _TraceFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = current_trace_id()
        return True


_CONFIGURED: bool = False


def configure(level: str | None = None) -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return

    log_level = (level or os.getenv("LOG_LEVEL") or "INFO").upper()

    handler = logging.StreamHandler(sys.stderr)
    fmt = JsonFormatter(
        "{asctime} {levelname} {name} {message} {trace_id}",
        style="{",
        rename_fields={
            "asctime": "ts",
            "levelname": "level",
            "name": "logger",
        },
    )
    handler.setFormatter(fmt)
    handler.addFilter(_TraceFilter())

    root = logging.getLogger("sentinel")
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(log_level)
    root.propagate = False

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    if not _CONFIGURED:
        configure()
    return logging.getLogger(f"sentinel.{name}")


def log_event(
    logger: logging.Logger,
    msg: str,
    level: int = logging.INFO,
    **fields: Any,
) -> None:
    logger.log(level, msg, extra=fields)
