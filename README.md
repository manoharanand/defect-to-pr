# defect-resolver

An autonomous defect-resolution agent skill: give it a Jira defect ID, and
it performs root cause analysis over the ticket and application logs
(grounded in a curated fix-pattern knowledge base) and drives a fix
through to a pull request. See [`CLAUDE.md`](CLAUDE.md) for the full
design, hard rules, and run modes.

## Setup (one-time)

```bash
pip3 install -r requirements.txt
```

Copy `.env.example` to `.env` and fill in real values only if you're
promoting past `mock` mode (see [`docs/RUNBOOK.md`](docs/RUNBOOK.md)).
`mock` mode -- the default, and the only mode covered below -- needs no
credentials at all.

## Running the skill

The skill lives at `.claude/skills/defect-resolver/SKILL.md` and is
registered for this project. Inside Claude Code, from the project root,
just ask in plain language and mention a defect ID -- you don't need to
invoke it by name:

```
Fix defect DEF-1234
```

```
Can you triage DEF-9999 and open a PR for it?
```

```
Run the defect-resolver skill on DEF-1234
```

Any phrasing that references a defect/bug ticket ID, a Jira issue, a stack
trace to triage, or asks for root cause analysis triggers it automatically
(see the skill's frontmatter `description` for the exact trigger
conditions). The defect ID **is** the input -- there's no separate config
step; whatever ID you mention in your message is what gets looked up.

The skill will:
1. Resolve the ticket, score it for sufficiency, and **stop to ask you
   specific questions** if it doesn't have enough context (see DEF-9999
   below) -- it won't guess.
2. Correlate logs, ground its analysis against the knowledge base, and
   produce a root cause analysis.
3. Present a remediation plan and **wait for your approval** before
   writing any code.
4. Apply the fix, validate it, and open a PR -- all git/GitHub actions go
   through `scripts/`, never inline.

Everything it produces lands in `runs/<DEFECT-ID>/` (ticket.json,
rca.json, remediation.json, patch.diff, pr-body.md, audit.log, ...).

## Available defect IDs (mock mode fixtures)

In `mock` mode (the default -- no credentials needed), only these two
defect IDs exist, backed by fixture files under `fixtures/jira/`:

| Defect ID | What it is | Expected behavior |
|---|---|---|
| `DEF-1234` | A realistic ticket: NullPointerException in `CheckoutService.applyDiscount` for orders placed before promotions launched. Has repro steps, component, environment, a log attachment. | Sufficiency check passes; the skill proceeds through RCA, finds a knowledge-base match (`null-dereference-on-optional-field`), and produces a remediation plan targeting `payments-service`. |
| `DEF-9999` | A deliberately thin ticket: summary "payment fails sometimes," empty description, no component, no logs. | Sufficiency check fails (score 0/100); the skill stops immediately and asks you targeted questions instead of guessing. |

To try a different ticket, add a new `fixtures/jira/<ID>.json` file
matching the same shape (see `tools/jira_client.py::normalize_issue` for
the fields it reads), and optionally a matching log in `fixtures/logs/`.

## Running without the agent (deterministic, no model in the loop)

For CI or a quick headless check of the plumbing (ingest through repo
prep and a stubbed PR -- no code authored), use the orchestrator directly:

```bash
python3 -m tools.orchestrator --defect DEF-1234 --mode mock
python3 -m tools.orchestrator --defect DEF-1234 --summary   # human-readable timeline of a prior run
```

## Beyond mock mode

Promoting to `dry-run` (real Jira reads) or `live` (the real thing)
requires real credentials and, for `live`, a scratch repo you own for the
first test. Follow [`docs/RUNBOOK.md`](docs/RUNBOOK.md) -- don't skip
rungs.
