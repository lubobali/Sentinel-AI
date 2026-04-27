"""Live LLM classification smoke — burns first bootcamp tokens.

Steps:
1. Mark the test email (from liubak23@yahoo.com) as unread again
2. Build the LLM chain from .env (DataExpert primary, NVIDIA fallback,
   keyword last)
3. Fetch unread → classify with real LLM → log result
4. Apply Sentinel-<category> label

PII-safe: logs sender_hash, never the address.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from sentinel.adapters.gmail import GmailClient  # noqa: E402
from sentinel.core.classify import Classifier  # noqa: E402
from sentinel.llm.client import build_default_chain  # noqa: E402
from sentinel.observability import logging as obs_logging  # noqa: E402

obs_logging.configure(level="INFO")
log = obs_logging.get_logger("smoke_classify")
obs_logging.new_trace_id()

CRED = ROOT / "secrets" / "credentials.json"
TOKEN = ROOT / "secrets" / "token.json"

LABEL_BY_CATEGORY = {
    "meeting": "Sentinel-Meeting",
    "action": "Sentinel-Action",
    "fyi": "Sentinel-FYI",
    "needs-review": "Sentinel-Needs-Review",
}


def main() -> int:
    gmail = GmailClient.from_oauth(CRED, TOKEN)

    # Re-mark the test email as unread for this run
    resp = (
        gmail._service.users()
        .messages()
        .list(
            userId="me",
            q="from:liubak23@yahoo.com subject:test",
            maxResults=1,
        )
        .execute()
    )
    if resp.get("messages"):
        mid = resp["messages"][0]["id"]
        gmail._service.users().messages().modify(
            userId="me", id=mid, body={"addLabelIds": ["UNREAD"]}
        ).execute()
        log.info("re-marked test email as unread mid=...%s", mid[-8:])
    else:
        log.warning("test email not found — sender liubak23@yahoo.com / subject test")

    settings = {k: os.environ.get(k, "") for k in (
        "DATAEXPERT_API_KEY",
        "DATAEXPERT_BASE_URL",
        "DATAEXPERT_CLASSIFY_MODEL",
        "NVIDIA_API_KEY",
        "NVIDIA_BASE_URL",
        "NVIDIA_CLASSIFY_MODEL",
    )}
    chain = build_default_chain(settings)
    classifier = Classifier(llm=chain)

    log.info(
        "LLM chain built providers=%s",
        [type(p).__name__ for p in chain.providers],
    )

    emails = gmail.fetch_unread(limit=10)
    log.info("fetched=%d unread emails", len(emails))

    for e in emails:
        sender_hash = obs_logging.hash_sender(e.sender)
        log.info(
            "classifying id=...%s sender_hash=%s subject=%s body_len=%d",
            e.id[-8:], sender_hash, e.subject[:60], len(e.body),
        )
        result = classifier.classify(e.subject, e.body)
        log.info(
            "result id=...%s category=%s confidence=%.2f reason=%s",
            e.id[-8:], result.category, result.confidence, result.reason,
        )
        label = LABEL_BY_CATEGORY[result.category]
        gmail.apply_label(e.id, label)
        gmail.mark_read(e.id)
        log.info("labeled id=...%s with %s, marked read", e.id[-8:], label)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
