# Runbook: going live

This covers the operational side of running defect-resolver against real
systems: creating tokens, promoting through `mock` → `dry-run` → `live`,
reviewing an AI-authored PR, aborting a run, and rolling back a merged fix.

For MCP-specific setup (as opposed to the REST-fallback tokens covered
here), see [`docs/mcp-setup.md`](mcp-setup.md).

## 1. Token creation and minimum scopes

### Jira: `JIRA_API_TOKEN`

1. Log in as the account defect-resolver should act as (a dedicated bot
   account is strongly preferred over a personal account, so ticket reads
   are attributable and revocable independently of any one person).
2. Create an API token at `id.atlassian.com` → Security → API tokens.
3. The account needs **read-only** access: "Browse projects" and
   "View issues/attachments" on whichever project(s) hold the defects
   you'll point this at. defect-resolver never writes to Jira (no
   transitions, no comments) -- see `tools/jira_client.py`'s docstring,
   which is deliberately read-only.
4. Set `JIRA_BASE_URL` (e.g. `https://yourcompany.atlassian.net`),
   `JIRA_EMAIL` (the bot account's email), and `JIRA_API_TOKEN` in `.env`.

### GitHub: `GITHUB_TOKEN`

1. Prefer a fine-grained PAT scoped to only the repo(s) in
   `config/repo-registry.yaml`, with **Contents: read/write** and
   **Pull requests: read/write** repository permissions. A classic PAT
   with the `repo` scope works too but is broader than necessary.
2. Set `GIT_PROVIDER=github`, `GIT_API_BASE=https://api.github.com`,
   `GIT_OWNER=<org-or-user>`, and `GITHUB_TOKEN` in `.env`.

**Never commit `.env`.** It's gitignored; `.env.example` documents variable
names only. Rotate a token immediately if it's ever pasted into a chat,
issue, or log -- treat any such exposure as a live incident, not a
formality.

## 2. The promotion path: mock → dry-run → live

Each rung exists to catch a different class of mistake before it can do
real damage. Don't skip a rung.

| Rung | What's real | What's stubbed | What it catches |
|---|---|---|---|
| `mock` | nothing external | Jira (fixtures), git remotes (local bare repos), GitHub (fake URL) | logic bugs in the pipeline itself |
| `dry-run` | Jira reads | all writes (git push, GitHub API) | whether ticket ingestion/sufficiency-scoring/log-correlation work against a *real* ticket's actual shape |
| `live` | everything | nothing | the real thing |

```bash
# Rung 1 -- already covered by the test suite; run it again after any
# change to tools/ or scripts/ before promoting further.
pytest -q

# Rung 2 -- reads a real Jira ticket, writes nothing anywhere. Requires
# JIRA_BASE_URL/JIRA_EMAIL/JIRA_API_TOKEN to be set to real values.
RESOLVER_MODE=dry-run python -m tools.orchestrator --defect <REAL-JIRA-ID>

# Rung 2.5 -- preview a full live run (real Jira, real local clone/branch)
# without risking a real GitHub PR. Use this before flipping to live even
# once you're confident -- it costs nothing and catches repo-registry
# misconfiguration (wrong remote_url, wrong default_branch) before Rung 3.
RESOLVER_MODE=live python -m tools.orchestrator --defect <REAL-JIRA-ID> --defect-dry-run

# Rung 3 -- the real thing. Only against a scratch repo you own first (see
# below), never a production service on the first attempt.
RESOLVER_MODE=live GIT_PROVIDER=github python -m tools.orchestrator --defect <REAL-JIRA-ID>
```

At Rung 2, check that:
- `runs/<ID>/ticket.json` reflects the real ticket's fields correctly
  (`tools/jira_client.py::normalize_issue` handles both plain-string and
  ADF-format descriptions -- confirm the one your Jira instance actually
  returns parses into readable text, not a raw ADF dump).
- `runs/<ID>/log-analysis.json` and `kb-matches.json` look sane for a real
  incident, not just the curated fixture log.
- No file under `runs/<ID>/` contains anything token-shaped:
  `bash scripts/scan_secrets.sh runs/<ID>/`.

At Rung 3, the first target **must be a scratch repository you own** --
create an empty throwaway GitHub repo, add it to `config/repo-registry.yaml`
temporarily, and confirm the whole loop (clone → branch → commit → push →
PR) against that before pointing at anything that matters. Delete the
scratch repo's branch/PR afterward; there's no need to keep it.

## 3. What a reviewer should check on an AI-authored PR

Every PR from this pipeline carries the "AI-assisted -- requires human
review" footer (`references/pr-template.md`). Reviewing one is not
optional and not a rubber stamp. Check, in order:

1. **Root cause, against the actual code** -- open the file the PR
   touches and confirm the stated mechanism is real, not just plausible.
   The RCA should cite a specific line/method, not a vague description.
   If it cites a knowledge-base pattern (`kb_patterns_used` in
   `rca.json`), read that pattern's `root_causes` and confirm the
   *preconditions* actually hold here, not just that the log signature
   matched.
2. **Evidence, not assertion** -- every remediation item's `evidence[]`
   should resolve to something real: a log line that says what's claimed,
   a ticket field that exists, a KB pattern that's genuinely on-topic.
3. **Diff size and shape** -- is it the smallest correct change? One
   logical change per commit? If it touches more than a handful of files
   for what should be a narrow fix, ask why (`max_files_changed` should
   have caught anything egregious, but "under the limit" isn't the same
   as "well-scoped").
4. **Test coverage** -- does the added test actually fail on the pre-fix
   code for the stated reason? (Check out the commit before the fix and
   run it, if you're not sure.) A test that passes before and after the
   fix proves nothing.
5. **Risk and rollback** -- read the stated risk level skeptically. Does
   the "low risk" claim hold if you imagine the input space this code
   handles, not just the one failing case in the ticket?
6. **Branch and base** -- confirm `head` is `bugfix/<ID>-*` and `base` is
   the repo's actual default branch, never a direct edit to
   `main`/`master`. `create_branch.sh`/`create_pr.sh` enforce this, but
   verify on the actual PR page too.
7. **Secrets** -- `bash scripts/scan_secrets.sh` was already run against
   `runs/<ID>/` and the pre-commit hook already scanned the diff, but a
   final human look at the PR body and diff costs thirty seconds.

If any of these don't hold up, request changes exactly as you would on a
human's PR -- the "AI-assisted" label describes provenance, not a lower
bar.

## 4. Aborting a run mid-flight

- **Ctrl-C / kill the process.** The per-defect lock
  (`runs/<ID>/.lock`, `tools/lockfile.py`) is held via `flock` on an open
  file descriptor, which the OS releases automatically when the process
  exits -- cleanly or not. You do not need to manually delete `.lock`
  after killing a run; a stale lock only persists if the process is still
  alive (in which case, that's the correct behavior: something else really
  is using that workspace).
- If the run had already cloned/branched before you killed it, the
  workspace clone and branch are left as-is (not automatically cleaned
  up). Either resume by re-running the same command (idempotent -- it'll
  detect and reuse the existing branch) or run
  `bash scripts/cleanup.sh --defect <ID>` to remove the clone entirely.
- If a real `git push` or GitHub API call was interrupted mid-request,
  check the target repo directly before retrying -- a push can complete
  server-side even if the client is killed immediately after. Re-running
  is safe regardless (`create_pr.sh` finds and reuses an existing open PR
  rather than opening a duplicate), but confirm what actually landed.

## 5. Rolling back a merged fix

Every PR body states a rollback plan (usually "revert this PR's merge
commit," per the template); do that unless the PR explicitly says
otherwise (e.g. a change also required a data migration, which needs its
own reversal plan).

```bash
# If the PR was merged as a merge commit:
git revert -m 1 <merge-commit-sha>

# If it was squash-merged (single commit on the base branch):
git revert <squash-commit-sha>
```

Push the revert through the same review process as any other change --
don't force-push over the merge. If the original fix's regression test is
still valuable (i.e. the underlying defect is still real, just this
particular fix was wrong), keep the test and only revert the
implementation, then re-open the defect for a corrected fix.
