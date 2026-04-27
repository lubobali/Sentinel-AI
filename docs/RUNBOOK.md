# Sentinel-AI Runbook

If it's 3am and Sentinel is down, this document is what you read first.

## What is this service

Sentinel-AI is the inbox triage daemon. One container runs FastAPI on port
8097 (localhost-bound). A second container is its dedicated Postgres on
port 5435. A cron triggers `/heartbeat` every 5 min.

If it's down, **incoming emails will not be classified or labeled** until
it comes back. There is NO data loss — Gmail still has the messages,
Sentinel just hasn't processed them yet. When Sentinel comes back up, the
next heartbeat picks them up.

## Quick health check

```bash
ssh root@<host>
curl http://localhost:8097/healthz                             # liveness
curl http://localhost:8097/readyz                              # DB check
curl -H "X-API-Key: $KEY" http://localhost:8097/status         # auth + summary
docker ps --filter name=sentinel- --format 'table {{.Names}}\t{{.Status}}'
```

Both containers should show `healthy`. Endpoints should return 200.

## Logs

```bash
docker logs --tail 100 -f sentinel-ai-prod
docker logs --tail 100 -f sentinel-postgres-prod
tail -f /var/log/sentinel-heartbeat.log
tail -f /var/log/sentinel-backup.log
```

## Common issues

### Container restart loop

```bash
docker logs sentinel-ai-prod --tail 50
```

Most common causes:
- Missing env var → check `/srv/sentinel-ai/.env` is mode 600 and complete
- DB unreachable → `docker logs sentinel-postgres-prod`
- OAuth token expired with no refresh → see "OAuth refresh" below

### Heartbeat returns 401

API key mismatch. Check `SENTINEL_API_KEY_PRIMARY` in `.env` matches what
the caller is using.

### Heartbeat returns 429

Rate limit (5/min). Either someone is hammering the endpoint, or cron is
firing too fast. Check `crontab -l`.

### `/readyz` returns 503

Postgres is unreachable. Check the Postgres container, then network:

```bash
docker exec sentinel-postgres-prod pg_isready -U sentinel
docker network inspect sentinel-net
```

### Emails not being labeled

1. Check heartbeat is firing: `tail -f /var/log/sentinel-heartbeat.log`
2. Check classifier output: `docker logs sentinel-ai-prod | grep classified`
3. Check the test email is from an allowlist sender. Anything else is
   silently dropped — that's intentional.
4. If a `Sentinel-Needs-Review` label appears, both LLM providers failed.
   Check provider status.

## Standard procedures

### Deploy a new version

```bash
# On dev machine:
rsync -azq --exclude venv --exclude __pycache__ --exclude .git --exclude .env \
  --exclude secrets --exclude tests sentinel/ root@<host>:/srv/sentinel-ai/

# On host:
ssh root@<host>
cd /srv/sentinel-ai
docker compose -f docker-compose.prod.yml build sentinel-ai
docker compose -f docker-compose.prod.yml up -d sentinel-ai

# Verify
sleep 8
curl http://localhost:8097/healthz
curl -H "X-API-Key: $KEY" http://localhost:8097/status
```

If `/readyz` flips to 503 after deploy: roll back (see below).

### Rollback

If a new image is broken:

```bash
docker images sentinel-ai
docker tag sentinel-ai:0.1.0-PREVIOUS sentinel-ai:0.1.0
docker compose -f docker-compose.prod.yml up -d sentinel-ai
```

Versioning convention: tag each release as `sentinel-ai:0.1.0`,
`sentinel-ai:0.2.0`, etc. before overwriting.

### OAuth token refresh

The service refreshes tokens automatically every hour via the saved
`refresh_token`. If refresh fails (e.g. token revoked), the service logs
`Reauthorization required` and stops processing. Recovery:

```bash
# On a machine with a browser (NOT the headless host), regenerate token
cd <local-clone>
./venv/bin/python scripts/smoke_gmail.py
# Browser opens, sign in, grant access
# Copy the new token back to host
scp secrets/token.json root@<host>:/srv/sentinel-ai/secrets/
ssh root@<host> "chown 65532:65532 /srv/sentinel-ai/secrets/token.json && \
                 chmod 600 /srv/sentinel-ai/secrets/token.json && \
                 docker restart sentinel-ai-prod"
```

### API key rotation (zero downtime)

The service accepts both `SENTINEL_API_KEY_PRIMARY` and `_SECONDARY`.

```bash
# 1. Set NEW key as SECONDARY
sed -i 's|^SENTINEL_API_KEY_SECONDARY=.*|SENTINEL_API_KEY_SECONDARY=NEWKEY|' /srv/sentinel-ai/.env
docker compose -f docker-compose.prod.yml up -d sentinel-ai
# 2. Update all callers to use NEWKEY
# 3. Promote SECONDARY -> PRIMARY, clear SECONDARY
sed -i 's|^SENTINEL_API_KEY_PRIMARY=.*|SENTINEL_API_KEY_PRIMARY=NEWKEY|' /srv/sentinel-ai/.env
sed -i 's|^SENTINEL_API_KEY_SECONDARY=.*|SENTINEL_API_KEY_SECONDARY=|' /srv/sentinel-ai/.env
docker compose -f docker-compose.prod.yml up -d sentinel-ai
```

### Database restore drill

Test this every month. Untested backup = no backup.

```bash
# Pick latest backup
LATEST=$(ls -1t /srv/sentinel-ai/backup/sentinel-*.sql.gz | head -1)

# Restore into a scratch DB
docker exec sentinel-postgres-prod psql -U sentinel -c "CREATE DATABASE sentinel_restore;"
gunzip -c "$LATEST" | docker exec -i sentinel-postgres-prod psql -U sentinel -d sentinel_restore

# Verify row counts
docker exec sentinel-postgres-prod psql -U sentinel -d sentinel_restore \
  -c "SELECT COUNT(*) FROM processed_emails;"

# Cleanup
docker exec sentinel-postgres-prod psql -U sentinel -c "DROP DATABASE sentinel_restore;"
```

### Kill switch — disable outbound actions

To pause classification + outbound but keep the service responsive:

```bash
sed -i 's|^DRY_RUN=.*|DRY_RUN=true|' /srv/sentinel-ai/.env
docker compose -f docker-compose.prod.yml up -d sentinel-ai
```

In `DRY_RUN=true`, the agent classifies + logs but does NOT apply labels,
mark read, or create events. Useful for safe debugging.

## TODO

- Wire weekly backup sync to Backblaze B2 (currently local backups only,
  14-day retention). Needs B2 credentials added to `.env`.
- Add Grafana dashboard pulling `/metrics` (JSON template at
  `observability/grafana/sentinel.json`).
- Add alert rule for `last_successful_heartbeat` age > 15 min.
