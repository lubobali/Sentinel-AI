<!--
Thanks for the PR. Please complete this template — it doubles as the
release-note source. CI will refuse to merge if the checklist is not
satisfied.
-->

## Summary

<!-- One paragraph: what changes, and *why*. The diff is the *what*. -->

## Type of change

- [ ] Bug fix (non-breaking)
- [ ] New feature (non-breaking)
- [ ] Breaking change (existing behavior changes)
- [ ] Documentation only
- [ ] Build, CI, or tooling

## Linked issues

<!-- Use "Closes #123" / "Refs #456". Leave blank if none. -->

## How was this tested?

<!--
Describe the testing you did beyond running the suite. If you added
hypothesis fuzz, list the property. If you ran against a real Gmail
inbox, say so (and confirm no PII landed in the diff).
-->

## Safety review (required if this PR touches `sentinel/safety/`, `sentinel/adapters/gmail.py`, `sentinel/adapters/calendar.py`, or adds a new outbound capability)

- [ ] No new outbound capability (no `send`, no `delete`, no widened OAuth scope), **or** the new capability is documented in the PR description and `SECURITY.md`.
- [ ] Allowlist enforcement is unchanged or strengthened.
- [ ] Injection guard still runs before any LLM call on this code path.
- [ ] Idempotency: any new processing path is recorded in the seen-store before side effects.
- [ ] Fail-closed: every new branch that consumes LLM output handles malformed JSON by labeling `Sentinel-Needs-Review`.

## Checklist

- [ ] `pytest` passes locally.
- [ ] `ruff format --check .` and `ruff check .` pass.
- [ ] `mypy --strict sentinel/` passes.
- [ ] `bandit -ll -r sentinel/` shows no new findings.
- [ ] `pip-audit` shows no new advisories (or they are mitigated in this PR).
- [ ] New or changed env vars are reflected in `.env.example` and the README config table.
- [ ] `docs/ARCHITECTURE.md` and `docs/RUNBOOK.md` updated if the runtime contract changed.
- [ ] `CHANGELOG.md` `Unreleased` section updated.
- [ ] Commit messages follow Conventional Commits (`feat:`, `fix:`, `docs:`, …).

## Screenshots / logs (optional)

<!-- For UI-adjacent or log-format changes, paste before/after. -->
