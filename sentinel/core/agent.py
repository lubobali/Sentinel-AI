"""Heartbeat orchestrator — ties all the safety modules together.

Pipeline (per heartbeat):
  1. Fetch unread from mail adapter
  2. Drop unapproved senders         (allowlist)
  3. Drop already-processed ids      (dedup)
  4. For each remaining email:
     a. Injection guard — if flagged: label "Sentinel/Blocked", mark seen, continue
     b. Classify (LLM-backed)
     c. Apply category label, +Urgent label if urgent sender
     d. If meeting: create calendar event
     e. Mark email read, mark id seen
  5. Return HeartbeatResult summary

Adapters (mail, calendar) and the classifier are injected — tests use
fakes, production uses Gmail/Google Calendar/real LLM.

DRY_RUN mode: classify and reason about emails but skip ALL outbound
tool calls (no labels, no calendar, no read-marker). Used for safe
debugging in production.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sentinel.core import allowlist as allow_mod
from sentinel.core import injection_guard
from sentinel.core.classify import Classifier
from sentinel.core.dedup import SeenStore
from sentinel.observability import logging as obs_logging

logger = obs_logging.get_logger("agent")

# ─── adapter protocols ──────────────────────────────────────────────────────


class _Email(Protocol):
    id: str
    sender: str
    subject: str
    body: str


class MailAdapter(Protocol):
    def fetch_unread(self) -> list[_Email]: ...
    def apply_label(self, message_id: str, label: str) -> None: ...
    def mark_read(self, message_id: str) -> None: ...


class CalendarAdapter(Protocol):
    def create_event(self, *, title: str, start: str, end: str, attendee: str) -> str: ...


# ─── result type ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class HeartbeatResult:
    status: str
    processed: int
    skipped_unapproved: int
    skipped_already_seen: int
    injections_blocked: int
    duration_ms: float


# ─── orchestrator ───────────────────────────────────────────────────────────


_LABEL_BY_CATEGORY: dict[str, str] = {
    "meeting": "Sentinel-Meeting",
    "action": "Sentinel-Action",
    "fyi": "Sentinel-FYI",
    "needs-review": "Sentinel-Needs-Review",
}
_URGENT_LABEL = "Sentinel-Urgent"
_BLOCKED_LABEL = "Sentinel-Blocked"


class SentinelAgent:
    def __init__(
        self,
        *,
        mail: MailAdapter,
        calendar: CalendarAdapter,
        classifier: Classifier,
        seen_store: SeenStore,
        approved_senders: Sequence[str],
        urgent_senders: Sequence[str],
        dry_run: bool = False,
    ) -> None:
        if not approved_senders:
            raise ValueError("approved_senders must contain at least one address")
        self._mail = mail
        self._calendar = calendar
        self._classifier = classifier
        self._seen = seen_store
        # Urgent senders are trivially approved — merge them in so the user
        # doesn't have to remember to add a CEO to both lists.
        self._approved = list(approved_senders) + [
            u for u in urgent_senders if u not in approved_senders
        ]
        self._urgent = list(urgent_senders)
        self._dry_run = dry_run

    def heartbeat(self) -> HeartbeatResult:
        trace_id = obs_logging.new_trace_id()
        t0 = time.perf_counter()
        logger.info("heartbeat start trace_id=%s dry_run=%s", trace_id, self._dry_run)

        skipped_unapproved = 0
        skipped_seen = 0
        injections_blocked = 0
        processed = 0

        raw_emails = self._mail.fetch_unread()

        # 1) Allowlist + dedup (de-duplicate inputs by id, then drop seen)
        filtered: list[_Email] = []
        seen_in_batch: set[str] = set()
        for e in raw_emails:
            if e.id in seen_in_batch:
                continue
            seen_in_batch.add(e.id)
            if not allow_mod.is_approved(e.sender, self._approved):
                skipped_unapproved += 1
                continue
            if self._seen.is_seen(e.id):
                skipped_seen += 1
                continue
            filtered.append(e)

        # 2) Process each
        for email in filtered:
            try:
                self._process_one(email)
                processed += 1
            except _InjectionRefusedError:
                injections_blocked += 1
            except Exception as exc:
                # Never silently swallow — log and continue
                logger.error("processing failed id=%s: %s", email.id, exc)
            finally:
                self._seen.mark_seen(email.id)

        duration_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "heartbeat end processed=%d skipped_unapproved=%d "
            "skipped_seen=%d injections_blocked=%d duration_ms=%.2f",
            processed,
            skipped_unapproved,
            skipped_seen,
            injections_blocked,
            duration_ms,
        )
        return HeartbeatResult(
            status="HEARTBEAT_OK",
            processed=processed,
            skipped_unapproved=skipped_unapproved,
            skipped_already_seen=skipped_seen,
            injections_blocked=injections_blocked,
            duration_ms=duration_ms,
        )

    # ─── per-email pipeline ────────────────────────────────────────────────

    def _process_one(self, email: _Email) -> None:
        sender_hash = obs_logging.hash_sender(email.sender)
        content = f"{email.subject}\n{email.body or ''}"

        # 1) Injection guard
        flagged, reason = injection_guard.check(content)
        if flagged:
            logger.warning(
                "injection blocked id=%s sender_hash=%s pattern=%s",
                email.id,
                sender_hash,
                reason,
            )
            self._safe_label(email.id, _BLOCKED_LABEL)
            self._safe_mark_read(email.id)
            raise _InjectionRefusedError()

        # 2) Classify
        result = self._classifier.classify(email.subject, email.body or "")
        logger.info(
            "classified id=%s sender_hash=%s category=%s confidence=%.2f",
            email.id,
            sender_hash,
            result.category,
            result.confidence,
        )

        # 3) Label
        category_label = _LABEL_BY_CATEGORY[result.category]
        self._safe_label(email.id, category_label)
        if allow_mod.is_urgent(email.sender, self._urgent):
            self._safe_label(email.id, _URGENT_LABEL)

        # 4) Calendar event for meetings
        if result.category == "meeting":
            self._safe_create_meeting(email)

        # 5) Mark read
        self._safe_mark_read(email.id)

    # ─── DRY_RUN-aware adapter wrappers ────────────────────────────────────

    def _safe_label(self, message_id: str, label: str) -> None:
        if self._dry_run:
            logger.info("[DRY_RUN] would label id=%s label=%s", message_id, label)
            return
        self._mail.apply_label(message_id, label)

    def _safe_mark_read(self, message_id: str) -> None:
        if self._dry_run:
            return
        self._mail.mark_read(message_id)

    def _safe_create_meeting(self, email: _Email) -> None:
        if self._dry_run:
            logger.info("[DRY_RUN] would create event for id=%s", email.id)
            return
        start = (datetime.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        end = start + timedelta(minutes=30)
        self._calendar.create_event(
            title=f"[Sentinel] {email.subject}",
            start=start.isoformat(timespec="minutes"),
            end=end.isoformat(timespec="minutes"),
            attendee=email.sender,
        )


class _InjectionRefusedError(Exception):
    """Raised inside _process_one when injection guard flags an email.
    Caught by heartbeat() to count blockings without aborting the loop."""
