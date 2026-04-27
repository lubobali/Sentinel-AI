"""One-shot Gmail OAuth + smoke test.

First run:
- Opens browser → user grants access → token saved to secrets/token.json
Subsequent runs:
- Reuses cached token, no browser needed.

Output (PII-safe):
- Number of unread emails fetched
- For each: id (last 8 chars), sender hash, subject (first 60 chars)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sentinel.adapters.gmail import GmailClient  # noqa: E402
from sentinel.observability import logging as obs_logging  # noqa: E402

obs_logging.configure(level="INFO")
log = obs_logging.get_logger("smoke")
obs_logging.new_trace_id()

SECRETS = ROOT / "secrets"
CRED = SECRETS / "credentials.json"
TOKEN = SECRETS / "token.json"


def main() -> int:
    if not CRED.exists():
        log.error("credentials.json not found at %s", CRED)
        return 1

    log.info("starting OAuth flow (browser opens if no token cached)")
    client = GmailClient.from_oauth(CRED, TOKEN)

    log.info("fetching unread (limit=10) ...")
    emails = client.fetch_unread(limit=10)
    log.info("fetched count=%d", len(emails))

    for e in emails:
        sender_hash = obs_logging.hash_sender(e.sender)
        log.info(
            "email id=...%s sender_hash=%s subject=%s body_len=%d",
            e.id[-8:], sender_hash, e.subject[:60], len(e.body),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
