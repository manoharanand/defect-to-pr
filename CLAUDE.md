# defect-resolver

## Purpose

An autonomous defect-resolution agent skill that takes a Jira defect ID, performs
root cause analysis over the ticket and application logs, and drives a fix through
to a pull request.

## Hard rules Claude must follow in this repo

1. Never hardcode a token, URL with credentials, or username. All secrets come from
   environment variables, read at call time, never logged.
2. All git/GitHub side effects go through `scripts/`, never through inline
   `git`/`curl` calls in agent reasoning. The shell layer is the only writer.
3. Every run writes an append-only audit trail to `runs/<DEFECT-ID>/audit.log`.
4. Respect `RESOLVER_MODE`. In `mock` and `dry-run`, no network write may occur.
5. Never push to `main`/`master`. Branch names are always `bugfix/<DEFECT-ID>-<slug>`.

## Tech choices

- Python 3.9+ for `tools/` (system Python on the dev machine; no venv)
- bash for `scripts/`
- `pytest` for tests
- `ruff` for lint

## Run modes

Set via `config/settings.yaml` or the `RESOLVER_MODE` env var:

- `mock` — fixtures + local bare git repos, no network at all
- `dry-run` — real Jira reads, no writes anywhere
- `live` — full read/write against real Jira and GitHub

## Status

Phase 2 complete: config/secrets layer (`tools/config.py`, `tools/secrets.py`,
`scripts/lib/common.sh`) implemented and tested.
