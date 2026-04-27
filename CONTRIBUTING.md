# Contributing to Sentinel-AI

Thanks for the interest. This document explains how to set up a
development environment, the conventions the codebase follows, and what
a mergeable pull request looks like.

If you're reporting a security issue, please follow
[`SECURITY.md`](./SECURITY.md) instead of opening a public issue.

## Table of contents

- [Code of conduct](#code-of-conduct)
- [Quick development setup](#quick-development-setup)
- [Project layout](#project-layout)
- [Build, test, and lint](#build-test-and-lint)
- [Conventions](#conventions)
- [Branching and commits](#branching-and-commits)
- [Pull request checklist](#pull-request-checklist)
- [Release process](#release-process)

## Code of conduct

Be civil. Disagree with the design, never the person. Maintainers may
close issues or PRs that violate this without further discussion.

## Quick development setup

Prerequisites:

- Python **3.13** (the project pins this; earlier versions will fail
  type-checking and may fail at runtime).
- Postgres 16+ available locally (docker is fine — see below).
- An OpenAI-compatible LLM API key for the integration tests
  (optional — most tests mock the LLM boundary).

```bash
git clone https://github.com/lubobali/Sentinel-AI.git
cd Sentinel-AI
python3.13 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # then fill in values
pre-commit install
```

For the Postgres-backed tests:

```bash
docker run -d --name sentinel-postgres-dev \
  -e POSTGRES_USER=sentinel \
  -e POSTGRES_PASSWORD=sentinel \
  -e POSTGRES_DB=sentinel \
  -p 5434:5432 postgres:16-alpine
export DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5434/sentinel'
```

## Project layout

```
sentinel/                  Application package
  api/                     FastAPI routers and the runner entrypoint
  core/                    Pure business logic (no I/O)
  adapters/                Gmail, Calendar, LLM client adapters
  safety/                  Allowlist, injection guard, fail-closed helpers
  db/                      SQLAlchemy models and the seen-store
  obs/                     Structured logging and metrics
tests/                     Mirrors the package layout
docs/                      ARCHITECTURE.md, RUNBOOK.md
scripts/                   One-off operator scripts (smoke_*.py)
```

The `core/` package must remain free of network and disk I/O. If you
need to call out, do it through an `adapters/` module so the test suite
can mock at that boundary.

## Build, test, and lint

These are the same commands CI runs. If they pass locally, CI should
pass.

```bash
pytest                       # full suite
pytest -m fast               # fast unit tests only
pytest --cov=sentinel        # with coverage (gate is 85% on core/)

ruff format .                # auto-format
ruff check .                 # lint
mypy --strict sentinel/      # type-check
bandit -ll -r sentinel/      # security scan (medium+ only)
pip-audit                    # dependency CVE scan
pre-commit run --all-files   # everything pre-commit gates
```

## Conventions

- **RECR loop.** Every new module starts with a failing test, then the
  implementation, then green. We do not commit code that was not
  test-driven.
- **Mock at boundaries only.** Mock the LLM HTTP call, the Gmail API,
  and the Calendar API. Use the real `InMemorySeenStore` and the real
  `injection_guard` in tests — those *are* the units under test.
- **Fail closed.** When in doubt, label `Sentinel-Needs-Review` and
  surface to the operator. Do not guess.
- **No comments that restate the code.** Add a comment only when the
  *why* is non-obvious — a constraint, a workaround, an invariant.
- **Type everything.** `mypy --strict` is the gate. `Any` requires a
  comment explaining why.
- **PII out of logs.** Sender addresses are hashed via
  `obs.logging.hash_sender(addr)` before being logged. Never log a raw
  address.
- **No new outbound capability without security review.** The agent has
  read + label + create-event scopes only. PRs that add `send`,
  `delete`, or `modify` outside that envelope must be flagged in the PR
  description and will get a maintainer-only security review.

## Branching and commits

- Branch from `main`. Branch names follow `feat/short-name`,
  `fix/short-name`, `docs/short-name`, `chore/short-name`,
  `test/short-name`.
- Commit messages follow [Conventional Commits][cc]:

  ```
  feat(api): add /digest endpoint
  fix(safety): close prompt-injection bypass via unicode lookalikes
  test(core): add hypothesis fuzz for triage_decision
  docs(readme): note Postgres 16 requirement
  ```

- One logical change per commit. Squash on merge if the PR has noise.

[cc]: https://www.conventionalcommits.org/

## Pull request checklist

Before requesting review:

- [ ] Tests added or updated for every behavior change.
- [ ] `pytest` passes locally.
- [ ] `ruff check` and `ruff format --check` pass.
- [ ] `mypy --strict sentinel/` passes.
- [ ] `bandit -ll` passes (no new medium+ findings).
- [ ] `pip-audit` passes (or any new advisory has an in-PR mitigation).
- [ ] If you added a new env var, `.env.example` and the README config
      table are updated.
- [ ] If you added new outbound capability, the PR description calls it
      out and `SECURITY.md` is reviewed.
- [ ] If you touched the runtime contract, `docs/ARCHITECTURE.md` and
      (if relevant) `docs/RUNBOOK.md` are updated.
- [ ] PR description explains the *why*, not just the *what*. The diff
      is the *what*.

CI will refuse to merge a PR that fails any of the above.

## Release process

Maintainer checklist for a tagged release:

1. Bump `version` in `pyproject.toml`.
2. Update `CHANGELOG.md` — move the `Unreleased` section under the new
   version heading with today's date.
3. Open a release PR (`chore(release): vX.Y.Z`). Wait for CI green.
4. Squash-merge.
5. Tag: `git tag -s vX.Y.Z -m "vX.Y.Z"` and `git push --tags`.
6. Create a GitHub Release from the tag, pasting the changelog section
   for that version into the body.

## Questions

Open a discussion or a `question` issue. Maintainers triage at least
weekly.
