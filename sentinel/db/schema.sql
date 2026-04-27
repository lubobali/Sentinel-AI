-- Sentinel-AI database schema.
-- Apply via sentinel.db.store.init_schema(database_url) — idempotent.

CREATE TABLE IF NOT EXISTS processed_emails (
    message_id      TEXT PRIMARY KEY,
    processed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sender_hash     TEXT,
    category        TEXT,
    urgent          BOOLEAN NOT NULL DEFAULT FALSE,
    gmail_label     TEXT,
    calendar_event  TEXT
);

CREATE INDEX IF NOT EXISTS idx_processed_emails_at
    ON processed_emails (processed_at);

CREATE INDEX IF NOT EXISTS idx_processed_emails_urgent
    ON processed_emails (urgent)
    WHERE urgent;

-- Audit log captures interesting events for after-the-fact review:
-- injections blocked, classifier failures, API key rotation, etc.
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    ts          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    event       TEXT NOT NULL,
    message_id  TEXT,
    sender_hash TEXT,
    detail      JSONB
);

CREATE INDEX IF NOT EXISTS idx_audit_log_ts ON audit_log (ts);
CREATE INDEX IF NOT EXISTS idx_audit_log_event ON audit_log (event);
