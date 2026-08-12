---
name: defect-resolver
description: >-
  Autonomous defect-resolution pipeline: takes a Jira defect ID (or a pasted
  stack trace / bug report), performs root cause analysis over the ticket and
  application logs grounded in a curated fix-pattern knowledge base, and
  drives a fix through to a pull request. Trigger eagerly whenever the user
  mentions a defect or bug ticket ID (e.g. "DEF-1234"), a Jira issue, asks to
  triage a stack trace or crash, asks for root cause analysis, or asks to fix
  and raise a PR for a reported problem -- even if they don't name this
  skill directly.
---

# defect-resolver

Autonomous pipeline from a Jira defect ID to a pull request. Every stage
below is mandatory and runs in order. Stop conditions are not suggestions --
when one is hit, stop, report why, and tell the user exactly what would
unblock it. Never skip a stage to "save time."

## Hard rules (inherited from CLAUDE.md, restated because they bind this skill specifically)

1. Never hardcode a token, credentialed URL, or username. Secrets only ever
   come from environment variables read at call time by `tools/` or
   `scripts/`, never typed or logged by you directly.
2. **All git/GitHub side effects go through `scripts/`.** Never run `git
   push`, `git commit`, or any GitHub API call yourself, inline. If a script
   doesn't exist for what you need, that's a stop condition, not a license
   to improvise with raw `git`/`curl`.
3. Every stage transition appends an audit line:
   `bash -c 'source scripts/lib/common.sh; audit "<ID>" "<event>" "<detail>"'`
   run from the project root. This is how `runs/<ID>/audit.log` stays
   append-only and redacted.
4. Respect `RESOLVER_MODE`. In `mock` and `dry-run`, no network write may
   occur -- `scripts/commit_push.sh` and `scripts/create_pr.sh` already
   enforce this themselves; don't work around it.
5. Never target `main`/`master` as a branch to commit on, or push directly
   to it. Branches are always `bugfix/<DEFECT-ID>-<slug>`, created via
   `scripts/create_branch.sh`.

## Stage 1 -- Ingest

Resolve the defect ID. Prefer the Jira MCP server
(`mcp__atlassian__jira_get_issue`) if connected; otherwise fall back to:

```
python3 -m tools.jira_client --id <DEFECT-ID>
```

Both paths return/should be normalized to the same shape as
`tools.jira_client.get_issue()` -- if using MCP, still map the result into
that shape (id, summary, description, priority, components, labels,
environment, affected_version, comments, attachments, created, reporter) so
downstream stages don't care which backend served it.

Create `runs/<DEFECT-ID>/` (scripts create it automatically on first
`audit` call) and write the first audit line: `event=ingest`.

## Stage 2 -- Guardrail gate (STOP CONDITION)

```
python3 -m tools.sufficiency_check --id <DEFECT-ID>
```

- `verdict == "sufficient"`: proceed to Stage 3.
- `verdict != "sufficient"`: **stop here.** Ask the user the exact
  `question_to_ask` strings from `missing[]`, verbatim, as a numbered list.
  Do not guess a component, do not fabricate a stack trace, do not proceed
  on assumptions. Resume only when the user has answered -- merge their
  answers into the ticket context (as additional description text) and
  re-run the sufficiency check before continuing.

## Stage 3 -- Log correlation

Locate the relevant log source, in this priority order:
1. `ticket.attachments[].path` from Stage 1 (fixtures point straight at a
   file; real attachments may need downloading first).
2. `$LOG_SOURCE_DIR` combined with the incident time window from the
   ticket text.
3. Ask the user for a path if neither of the above resolves to a real file.

```
python3 -m tools.log_parser --file <path> --top 10
```

Also pull exception clusters (full frames, occurrence counts, evidence line
numbers) via `tools.log_parser.extract_exceptions()` -- run this as a small
Python snippet importing the module rather than re-parsing by hand. Scope
to the incident time window (`since`/`until`/`correlation_id` params) when
the ticket gives you enough to narrow it; otherwise use the whole file and
say so.

Audit: `event=log_correlation`, detail = which file and window were used.

## Stage 4 -- Grounding

```
python3 -m tools.kb_retriever --log <path> --text "<ticket summary>"
```

- Non-empty result: these are your grounding patterns. Cite `pattern_id`
  and `matched_signatures` in the RCA.
- **Empty result: say so plainly in the RCA output.** Do not invent a
  pattern or force-fit the nearest one. Every downstream confidence score
  for this defect is capped lower when grounding came up empty -- treat
  root causes as `hypothesis`, not `root_cause`, in Stage 5.

## Stage 5 -- Root cause analysis

Follow `references/rca-playbook.md`. Every claim must cite evidence: a log
line number (from Stage 3), a ticket field (from Stage 1), or a KB pattern
id (from Stage 4). An uncorroborated claim is labeled `hypothesis`, never
`root_cause`.

Write `runs/<DEFECT-ID>/rca.json`:

```json
{
  "defect_id": "DEF-1234",
  "timeline": [{"timestamp": "...", "event": "...", "evidence": "log:69"}],
  "symptom": "...",
  "root_cause": "... or null if not corroborated",
  "hypotheses": [{"statement": "...", "confidence": 0.4, "falsified_by": "..."}],
  "blast_radius": "...",
  "kb_patterns_used": ["null-dereference-on-optional-field"],
  "confidence": 0.0
}
```

Audit: `event=rca_complete`.

## Stage 6 -- Remediation plan (STOP CONDITION)

Emit `runs/<DEFECT-ID>/remediation.json`, validated against
`references/remediation-schema.json` (validate with
`python3 -c "import json,jsonschema; jsonschema.validate(json.load(open('runs/<ID>/remediation.json')), json.load(open('.claude/skills/defect-resolver/references/remediation-schema.json')))"`
if `jsonschema` is available; otherwise hand-check every required field).

**Present the plan to the user and wait for explicit approval before
writing any code.** Do not treat silence or an unrelated follow-up message
as approval. If `require_human_approval_before_pr` is true in
`config/settings.yaml` (it is, by default), this approval gate is not
optional.

Audit: `event=remediation_proposed`.

## Stage 7 -- Repo preparation

```
python3 -m tools.repo_mapper --from-log <path>
```

**STOP CONDITION: if `repos` is empty (everything landed in `unmapped`),
stop.** Report the unmapped frames and ask the user which repository owns
the failing code -- do not guess.

For each repo in the (capped, per `max_repos_per_defect`) ranked list:

```
bash scripts/clone_repo.sh --repo <name> --url <remote_url> --branch <default_branch> --defect <DEFECT-ID>
bash scripts/create_branch.sh --repo <name> --defect <DEFECT-ID> --slug "<short-slug-from-title>"
```

Audit: `event=repo_prepared` per repo (the scripts already audit their own
sub-steps).

## Stage 8 -- Apply changes

Make the smallest correct diff. One logical change per commit. Every fix
gets a regression test that fails on the pre-fix code and passes after --
write and run it against the pre-fix state first to confirm it actually
fails for the reason you think it does.

Edit files directly with your normal file-editing tools inside
`workspace/<repo>/` (this is fine -- Stage 8 editing is not a git/GitHub
side effect; committing it is, and that stays in `scripts/`, per Stage 10).

Before committing, save a preview:

```
git -C workspace/<repo> diff > runs/<DEFECT-ID>/patch.diff
```

**STOP CONDITION: if the diff touches more files than
`max_files_changed`** (`scripts/commit_push.sh` will refuse and unstage
automatically, but check `git -C workspace/<repo> diff --stat` yourself
first so you're not surprised) -- narrow the change or split it into
per-repo remediation items instead of forcing one oversized commit.

## Stage 9 -- Validate

Run the repo's own test/lint commands (detect from what's in the repo --
`pom.xml` implies `mvn -q test`, `package.json` implies `npm test`, etc.).
On failure: fix and retry, up to **two** attempts total.

**STOP CONDITION: still failing after two attempts.** Report the failure
output, do not force a green build, do not weaken the test to make it pass.

Audit: `event=validate_result`, detail = pass/fail and attempt count.

## Stage 10 -- Pull request

Only proceed if Stage 6's approval gate was satisfied.

Render `references/pr-template.md` into `runs/<DEFECT-ID>/pr-body.md`
(fill in every section -- defect link, root cause summary, evidence, what
changed and why, test coverage added, risk and rollback, validation
performed; keep the "AI-assisted" footer verbatim).

```
bash scripts/commit_push.sh --repo <name> --defect <DEFECT-ID> --message "<concise summary>"
bash scripts/create_pr.sh --repo <name> --defect <DEFECT-ID> \
  --head "bugfix/<DEFECT-ID>-<slug>" --base <default_branch> \
  --title "[<DEFECT-ID>] <concise summary>" --body-file runs/<DEFECT-ID>/pr-body.md
```

`create_pr.sh` prints the PR's `html_url` (real or, in mock mode, a fake
one) and already writes its own audit line. Report that URL back to the
user as the final message of the run.

## Hard stops (summary)

Any of these means stop and report, not "work around it":

- **Insufficient ticket context** (Stage 2) -- ask the generated questions.
- **No repo mapping above confidence** (Stage 7, `repos` empty) -- ask which
  repo owns the code.
- **Diff exceeds `max_files_changed`** (Stage 8) -- narrow the change.
- **Any attempt to target `main`/`master`** -- refuse; `create_branch.sh`
  and `create_pr.sh` both already guard this, don't try to bypass it.
- **Validation failing after two attempts** (Stage 9) -- report, don't force.
- **Missing credentials in `live` mode** -- `tools/config.py` fails loudly
  naming every missing var; surface that message verbatim, don't guess a
  value to unblock yourself.
