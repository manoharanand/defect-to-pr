#!/usr/bin/env bash
# Stages tracked modifications plus explicitly passed new files, commits
# with the defect id prefixed onto the message, and pushes --set-upstream.
# Refuses to commit a diff touching more than max_files_changed files, or
# touching a blast-radius-denylisted path unless explicitly allowlisted.
# In non-live modes, the push is printed instead of executed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

usage() {
  cat <<EOF
Usage: $(basename "$0") --repo <name> --defect <ID> --message <msg> [--add <path>]... [--allow <path>]... [--max-files <n>]

  --repo       repo name; must already be cloned under \$WORKSPACE_DIR
  --defect     defect id, e.g. DEF-1234; prefixed onto the commit message as [<ID>]
  --message    commit message body
  --add        explicit new/untracked file to stage; repeatable
  --allow      path allowed to bypass the blast-radius denylist for this run; repeatable
  --max-files  refuse to commit if the staged diff touches more than this many
               files (default: \$MAX_FILES_CHANGED env var, or 10)

Pushes with --set-upstream only when RESOLVER_MODE=live; otherwise prints
the exact push command it would have run.
EOF
}

repo="" defect="" message="" max_files="${MAX_FILES_CHANGED:-10}"
add_files=()
allow_paths=()

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:-}"; shift 2 ;;
    --defect) defect="${2:-}"; shift 2 ;;
    --message) message="${2:-}"; shift 2 ;;
    --add) add_files+=("${2:-}"); shift 2 ;;
    --allow) allow_paths+=("${2:-}"); shift 2 ;;
    --max-files) max_files="${2:-}"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$repo" ] || die "--repo is required"
[ -n "$defect" ] || die "--defect is required"
[ -n "$message" ] || die "--message is required"
validate_safe_name "$repo" "--repo"
validate_safe_name "$defect" "--defect"

WORKSPACE_DIR="${WORKSPACE_DIR:-./workspace}"
target="${WORKSPACE_DIR%/}/${repo}"
[ -d "${target}/.git" ] || die "repo not cloned at ${target}; run clone_repo.sh first"

current_branch="$(git -C "$target" rev-parse --abbrev-ref HEAD)"
default_branch="$(git -C "$target" remote show origin 2>/dev/null | awk '/HEAD branch/ {print $NF}')"
if [ -n "$default_branch" ] && [ "$current_branch" = "$default_branch" ]; then
  die "refusing to commit directly on the default branch (${default_branch}) in ${target}; create a bugfix branch first"
fi

git -C "$target" add -u

for f in ${add_files[@]+"${add_files[@]}"}; do
  git -C "$target" add -- "$f"
done

changed="$(git -C "$target" diff --cached --name-only | wc -l | tr -d ' ')"
if [ "$changed" -eq 0 ]; then
  die "nothing staged to commit in ${repo} (no tracked modifications and no --add files)"
fi

staged_files=()
while IFS= read -r f; do
  staged_files+=("$f")
done < <(git -C "$target" diff --cached --name-only)

set +e
denylist_output="$(PYTHONPATH="$PROJECT_ROOT" python3 -m tools.blast_radius \
  --files ${staged_files[@]+"${staged_files[@]}"} \
  --allow ${allow_paths[@]+"${allow_paths[@]}"})"
denylist_exit=$?
set -e
if [ "$denylist_exit" -ne 0 ]; then
  git -C "$target" reset -q
  log_err "blast-radius denylist violation(s) in ${repo}:"
  echo "$denylist_output" >&2
  die "refusing to commit -- these paths need --allow <path> if this change is intentional"
fi

if [ "$changed" -gt "$max_files" ]; then
  git -C "$target" reset -q
  die "staged diff touches ${changed} file(s), exceeding max_files_changed=${max_files}; narrow the change"
fi

full_message="[${defect}] ${message}"
git -C "$target" commit -q -m "$full_message"
audit "$defect" "commit_push" "committed ${changed} file(s) on ${current_branch} in ${repo}: ${message}"
log_info "committed ${changed} file(s) on ${current_branch} in ${repo}"

if [ "${RESOLVER_MODE:-mock}" = "live" ]; then
  git -C "$target" push --set-upstream origin "$current_branch"
  audit "$defect" "commit_push" "pushed ${current_branch} in ${repo}"
  log_info "pushed ${current_branch} to origin"
else
  log_info "[RESOLVER_MODE=${RESOLVER_MODE:-mock}] would run: git -C ${target} push --set-upstream origin ${current_branch}"
  audit "$defect" "commit_push" "push skipped (mode=${RESOLVER_MODE:-mock}) for ${current_branch} in ${repo}"
fi
