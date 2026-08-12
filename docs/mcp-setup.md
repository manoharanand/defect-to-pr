# MCP server setup

This project registers two MCP servers in `.mcp.json` at the project root:
`atlassian` (Jira read access) and `github` (pull request creation). Both
are configured with `${ENV_VAR}` interpolation only -- `.mcp.json` itself
never contains a literal credential.

**Precedence: MCP is the preferred path for the agent skill; the REST
clients in `tools/` and `scripts/` are the guaranteed path.** `tools/jira_client.py`
and `scripts/create_pr.sh` work fully without any MCP server configured --
they hit the Jira and GitHub REST APIs directly. The defect-resolver skill
(`.claude/skills/defect-resolver/SKILL.md`) tries the Jira MCP server first
for ticket reads because it's typically faster to wire up interactively and
gives richer read tools (comments, attachments, watchers), but degrades to
`tools/jira_client.py` the moment the server is absent or errors. All git
and GitHub *write* operations always go through `scripts/`, never through
an MCP tool call, per the hard rule in `CLAUDE.md` that the shell layer is
the only writer -- this is true regardless of which MCP servers are
registered.

## 1. Install each server

### Atlassian (Jira)

The `atlassian` entry runs [`mcp-atlassian`](https://github.com/sooperset/mcp-atlassian)
via `uvx`, so it needs [uv](https://docs.astral.sh/uv/) installed:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

No separate install step is otherwise required -- `uvx mcp-atlassian` fetches
and runs the package on first use. To sanity-check it independently of
Claude Code:

```bash
JIRA_URL="$JIRA_BASE_URL" JIRA_USERNAME="$JIRA_EMAIL" JIRA_API_TOKEN="$JIRA_API_TOKEN" \
  uvx mcp-atlassian --help
```

### GitHub

The `github` entry runs `@modelcontextprotocol/server-github` via `npx`, so
it needs Node.js installed. No separate install step is required -- `npx`
fetches it on first use. To sanity-check independently of Claude Code:

```bash
GITHUB_PERSONAL_ACCESS_TOKEN="$GITHUB_TOKEN" npx -y @modelcontextprotocol/server-github
```

(It will sit waiting for MCP stdio input -- Ctrl-C once it starts cleanly.)

## 2. Token scopes

| Token | Minimum scopes |
|---|---|
| `JIRA_API_TOKEN` | Read access to issues and attachments on the relevant project(s). An Atlassian API token (created at `id.atlassian.com`) tied to an account with at least "Browse projects" and "View issues/attachments" permission is sufficient -- the skill never writes to Jira. |
| `GITHUB_TOKEN` | Classic PAT: `repo` (full control of private repositories -- needed to push branches and open PRs) plus `pull_requests:write` if using a fine-grained token. Fine-grained PATs should be scoped to the specific repos in `config/repo-registry.yaml` with **Contents: read/write** and **Pull requests: read/write** repository permissions. |

Both env vars come from `.env` (gitignored, real values) with `.env.example`
documenting only the variable names -- see the hard rules in `CLAUDE.md`.

## 3. Verify the connection

Inside Claude Code, from the project root:

```
/mcp
```

This lists registered servers and their connection status. `atlassian` and
`github` should both show as connected once the required env vars
(`JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `GITHUB_TOKEN`) are set in
the environment Claude Code was launched from.

If a server shows as failed or doesn't appear:
1. Confirm the env vars it depends on are actually set (`env | grep -E 'JIRA_|GITHUB_TOKEN'`).
2. Re-run the relevant sanity-check command from step 1 directly in a
   terminal to see the real error instead of Claude Code's summarized one.
3. If it still won't connect, that's fine -- proceed anyway. Nothing in this
   project requires MCP to function; see the fallback below.

## 4. Fallback when a server is unavailable

`tools/jira_client.py::get_issue()` and `scripts/create_pr.sh` never call
MCP tools internally -- they always use direct REST/urllib/curl calls keyed
off the same `.env` variables. If `/mcp` shows `atlassian` or `github` as
disconnected, or the MCP tools aren't available in a given session, the
skill and the deterministic orchestrator (`tools/orchestrator.py`, Phase 10)
both fall through to these REST paths automatically -- no reconfiguration
needed. This is intentional: MCP availability is treated as an optimization,
not a dependency.
