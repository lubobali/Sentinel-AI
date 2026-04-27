# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `SECURITY.md` with a documented threat model and disclosure policy.
- `CONTRIBUTING.md` with development setup, conventions, and PR checklist.
- GitHub issue and pull-request templates under `.github/`.
- Architecture diagram, fallback-chain code shot, coverage report,
  heartbeat response, and container health screenshots embedded in the
  README.

## [0.1.0] — 2026-04-27

First production-ready release. Deployed to Hetzner against a real
Gmail inbox.

### Added
- **FastAPI surface** — `/healthz`, `/readyz`, `/metrics` (no auth);
  `/heartbeat`, `/digest`, `/urgent`, `/status` (X-API-Key auth, with
  primary/secondary keys for zero-downtime rotation).
- **Gmail adapter** — read + label only. OAuth desktop flow with
  refresh-token persistence at `secrets/token.json`.
- **Calendar adapter** — create-event only. Tentative events for
  detected meeting requests.
- **LLM client** — OpenAI-compatible primary provider, NVIDIA NIM
  fallback, deterministic keyword classifier as last resort. All
  providers behind a `FallbackChain` that always returns
  `needs-review` rather than mis-classifying silently.
- **Safety core**:
  - Sender allowlist enforced at fetch time.
  - Prompt-injection guard with hypothesis-fuzzed pattern set.
  - Idempotent processing via Postgres `processed_emails`.
  - Fail-closed JSON parsing on every LLM response.
- **Observability** — structured JSON logs with trace IDs, Prometheus
  metrics endpoint, sender-PII hashed in all logs.
- **Persistence** — Postgres-backed `SeenStore` with
  `prune_older_than_days` retention.
- **Deployment** — multi-stage Dockerfile (`python:3.13-slim`, non-root
  user, read-only root filesystem), `docker-compose.prod.yml`, service
  bound to `127.0.0.1` for reverse-proxy or Tailscale exposure only.
- **Documentation** — `README.md`, `docs/ARCHITECTURE.md`,
  `docs/RUNBOOK.md`.
- **CI** — GitHub Actions and Forgejo pipelines running ruff, mypy
  --strict, pytest (fast + slow with Postgres), `pip-audit`, coverage
  upload.

### Security
- API key auth with primary/secondary rotation slots.
- Container hardening: non-root, read-only fs, dropped capabilities,
  loopback bind.
- Dependency CVE scanning (`pip-audit`) and SAST (`bandit -ll`) gated
  in CI.
- No `send` or `delete` capability anywhere in the codebase.

## [0.1.0-scaffold] — 2026-04-26

Pre-release scaffold. Phase 2 of the build plan.

### Added
- Project skeleton: `pyproject.toml`, `pre-commit`, Forgejo CI, GitHub
  Actions mirror.
- Five RECR-built core safety modules.
- In-memory and Postgres `SeenStore` implementations.
- Structured JSON logging foundation.

[Unreleased]: https://github.com/lubobali/Sentinel-AI/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/lubobali/Sentinel-AI/compare/v0.1.0-scaffold...v0.1.0
[0.1.0-scaffold]: https://github.com/lubobali/Sentinel-AI/releases/tag/v0.1.0-scaffold
