"""Production entry point: builds the FastAPI app from env + real adapters.

Imported by uvicorn as `sentinel.api.main_runner:app`.

Reads .env, wires real Gmail / Calendar / LLM adapters, real Postgres
SeenStore, real classifier — then calls build_app() to assemble the
FastAPI instance.

For local dev or tests, import and call build_app() directly with
mocks instead of going through this runner.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from sentinel.adapters.gmail import GmailClient  # noqa: E402
from sentinel.api.main import build_app  # noqa: E402
from sentinel.core.agent import SentinelAgent  # noqa: E402
from sentinel.core.allowlist import parse_allowlist  # noqa: E402
from sentinel.core.classify import Classifier  # noqa: E402
from sentinel.db.store import PostgresSeenStore, init_schema  # noqa: E402
from sentinel.llm.client import build_default_chain  # noqa: E402
from sentinel.observability import logging as obs_logging  # noqa: E402

obs_logging.configure(os.getenv("LOG_LEVEL", "INFO"))
log = obs_logging.get_logger("api.runner")


# ─── boot ───────────────────────────────────────────────────────────────────


def _build() -> object:
    db_url = os.environ["DATABASE_URL"]
    init_schema(db_url)
    log.info("schema ready")

    store = PostgresSeenStore(db_url)

    cred_path = Path(os.getenv("GMAIL_CREDENTIALS_PATH", "./secrets/credentials.json"))
    tok_path = Path(os.getenv("GMAIL_TOKEN_PATH", "./secrets/token.json"))
    mail = GmailClient.from_oauth(cred_path, tok_path)
    log.info("gmail adapter ready")

    chain = build_default_chain({k: os.environ.get(k, "") for k in (
        "PRIMARY_LLM_API_KEY",
        "PRIMARY_LLM_BASE_URL",
        "PRIMARY_LLM_CLASSIFY_MODEL",
        "NVIDIA_API_KEY",
        "NVIDIA_BASE_URL",
        "NVIDIA_CLASSIFY_MODEL",
    )})
    classifier = Classifier(llm=chain)
    log.info("classifier ready")

    # Calendar adapter is created lazily — agent only needs it for meeting events
    # For now, pass a no-op so /heartbeat doesn't crash if calendar isn't OAuth'd
    class _NoopCalendar:
        def create_event(self, *, title: str, start: str, end: str, attendee: str) -> str:
            log.warning("calendar not configured — skipping event create")
            return ""

    agent = SentinelAgent(
        mail=mail,  # type: ignore[arg-type]  # GmailClient satisfies MailAdapter at runtime
        calendar=_NoopCalendar(),
        classifier=classifier,
        seen_store=store,
        approved_senders=parse_allowlist(os.environ.get("ALLOWED_SENDERS", "")),
        urgent_senders=parse_allowlist(os.environ.get("URGENT_SENDERS", "")),
        dry_run=os.environ.get("DRY_RUN", "false").lower() == "true",
    )

    primary = os.environ["SENTINEL_API_KEY_PRIMARY"]
    secondary = os.environ.get("SENTINEL_API_KEY_SECONDARY") or None
    return build_app(
        primary_key=primary,
        secondary_key=secondary,
        agent=agent,
        store=store,
        mail=mail,
    )


app = _build()
