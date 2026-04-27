# Sentinel-AI Architecture

## What it does

Sentinel-AI is a polling agent that watches a Gmail inbox, classifies each
unread message into Meeting / Action / FYI (or Needs-Review when uncertain),
applies a Gmail label, and creates a tentative calendar event for meeting
requests. It refuses to send mail or delete anything. The classifier uses
an LLM with automatic provider failover, falling back to a deterministic
keyword classifier when both providers are down.

## Why these design choices

The interesting decisions are about safety, not features:

1. **Sender allowlist enforced at fetch time.** No matter what an attacker
   sends, they never reach the classifier or any outbound action.
2. **No `send`, `delete`, or `update` capability anywhere.** The Gmail and
   Calendar adapters do not expose those methods — verified by tests.
3. **Idempotent processing.** A durable Postgres `processed_emails` table
   plus an in-memory LRU make it impossible to double-process a message.
4. **Fail-closed classifier.** When the LLM returns malformed JSON or both
   providers fail, the email is labeled `Sentinel-Needs-Review` for human
   handling — never silently mis-categorized.
5. **Fail-closed secrets.** No default placeholder values. Required env
   vars throw on missing.
6. **PII hygiene.** Sender addresses are sha256-hashed in logs; full email
   bodies never appear in stdout/stderr or repr output.

## Component diagram (C4 context)

```mermaid
graph LR
    User([Inbox Owner])
    Gmail[(Gmail)]
    Calendar[(Google Calendar)]
    LLM1[LLM Provider 1]
    LLM2[LLM Provider 2]
    Sentinel[Sentinel-AI<br/>FastAPI + Poller]
    DB[(Postgres<br/>processed_emails)]
    Prom[Prometheus<br/>scrapes /metrics]
    Cron[Cron<br/>every 5 min]

    Cron -- POST /heartbeat --> Sentinel
    Sentinel -- fetch unread --> Gmail
    Sentinel -- apply label / mark read --> Gmail
    Sentinel -- create event (tentative) --> Calendar
    Sentinel -- classify --> LLM1
    LLM1 -. fallback .-> LLM2
    Sentinel -- mark seen --> DB
    Prom --> Sentinel
    User -- queries via API key --> Sentinel
```

## Heartbeat sequence (one cycle)

```mermaid
sequenceDiagram
    participant Cron
    participant API as Sentinel API
    participant Agent as SentinelAgent
    participant Gmail as Gmail Adapter
    participant Allow as Allowlist
    participant Dedup as Postgres SeenStore
    participant Inj as Injection Guard
    participant Clf as LLM Classifier
    participant Cal as Calendar Adapter

    Cron->>API: POST /heartbeat
    API->>Agent: heartbeat()
    Agent->>Gmail: fetch_unread(limit=100)
    Gmail-->>Agent: [Email...]
    loop per email
        Agent->>Allow: is_approved(sender)?
        alt unapproved
            Agent-->>Agent: skip + count
        else approved
            Agent->>Dedup: is_seen(id)?
            alt already processed
                Agent-->>Agent: skip + count
            else new
                Agent->>Inj: contains_injection(content)?
                alt flagged
                    Agent->>Gmail: apply_label(Sentinel-Blocked)
                    Agent->>Gmail: mark_read
                    Agent->>Dedup: mark_seen(id)
                else clean
                    Agent->>Clf: classify(subject, body)
                    Clf-->>Agent: {category, confidence, reason}
                    Agent->>Gmail: apply_label(Sentinel-{Category})
                    opt sender is urgent
                        Agent->>Gmail: apply_label(Sentinel-Urgent)
                    end
                    opt category == meeting
                        Agent->>Cal: create_event(tentative)
                    end
                    Agent->>Gmail: mark_read
                    Agent->>Dedup: mark_seen(id)
                end
            end
        end
    end
    Agent-->>API: HeartbeatResult{processed, skipped, blocked, duration_ms}
    API-->>Cron: 200 JSON summary
```

## Module map

```
sentinel/
├── observability/
│   └── logging.py           Structured JSON logs, trace IDs, PII hashing
├── core/                    Pure business logic, no I/O
│   ├── allowlist.py         is_approved, is_urgent, parse_allowlist
│   ├── injection_guard.py   keyword baseline + extensible patterns
│   ├── dedup.py             SeenStore Protocol + InMemorySeenStore (LRU)
│   ├── classify.py          Classifier wrapper with fail-closed defaults
│   └── agent.py             SentinelAgent orchestrator (heartbeat pipeline)
├── adapters/                External I/O
│   ├── gmail.py             read + label only, OAuth flow
│   └── calendar_api.py      create-event only, tentative events
├── llm/
│   └── client.py            Provider chain: primary -> fallback -> keyword
├── db/
│   ├── schema.sql           processed_emails + audit_log
│   └── store.py             PostgresSeenStore + retention prune
└── api/
    ├── main.py              build_app() factory — pure, takes injected deps
    └── main_runner.py       Production entry: wires real adapters from env
```

## Data flow

1. `cron` POSTs `/heartbeat` (rate-limited 5/min)
2. Agent fetches unread via Gmail API filtered by `UNREAD,INBOX` labels
3. Each email is filtered through allowlist, dedup, injection guard
4. Survivors go to the LLM classifier (with provider failover)
5. Result determines Gmail label and optional calendar event
6. State is persisted to Postgres so restarts don't double-process

## Failure modes

| Failure | Behavior |
|---|---|
| Gmail API 5xx | Heartbeat logs error, returns partial result, NEXT cycle retries |
| LLM provider 1 down | Falls through to provider 2 silently |
| All LLM providers down | Email gets `Sentinel-Needs-Review` label, human reviews |
| Postgres unavailable | `/readyz` returns 503, heartbeats fail fast and log |
| OAuth token expired with no refresh | One heartbeat fails, then refresh attempt; if refresh fails, container restart triggers re-auth flow |
| Suspicious email content (injection patterns) | Blocked at injection guard, labeled `Sentinel-Blocked`, marked read; no outbound action |
| Unbounded `processed_emails` growth | Daily prune job removes rows older than 90 days |

## Observability

- **Logs**: structured JSON to stderr (`ts, level, logger, message, trace_id, sender_hash, email_id, category, ...`). Each heartbeat run gets a fresh trace_id propagated via `contextvars`.
- **Metrics**: Prometheus exposition at `/metrics` (no auth, bind to internal interface). Counters for heartbeats, classifications by category, injections blocked, LLM provider mix. Histograms for heartbeat duration and LLM call duration.
- **Health**: `/healthz` (liveness) + `/readyz` (DB connectivity check).

## Production deployment

- **Container**: multi-stage Docker, runtime `python:3.13-slim` with non-root user (uid 65532), read-only root filesystem with `tmpfs` `/tmp` and writable `/app/secrets` mount.
- **Database**: separate Postgres 16 container, bound to localhost only (port 5435), named volume for data persistence.
- **Networking**: own Docker network, service ports exposed only on `127.0.0.1`. External access via Tailscale or reverse proxy.
- **Secrets**: `.env` file mode 600, owned by container user. OAuth tokens persisted to a writable mount so refresh works across hourly token expiry.
- **Cron**: heartbeat every 5 min, daily Postgres backup (14-day retention), TODO weekly off-host backup sync.
