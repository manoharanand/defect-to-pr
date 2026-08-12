#!/usr/bin/env bash
# Removes workspace clone(s) associated with a defect: any directory under
# $WORKSPACE_DIR whose local branches include one matching
# ${BRANCH_PREFIX}/<defect>-*. --repo restricts to a single repo.
# --keep-branch skips removal entirely, since deleting the clone
# necessarily deletes the local branch living inside it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") --defect <ID> [--repo <name>] [--keep-branch]

  --defect      defect id, e.g. DEF-1234
  --repo        restrict cleanup to a single repo (default: scan all of \$WORKSPACE_DIR)
  --keep-branch skip removal so the local bugfix branch survives
EOF
}

defect="" repo="" keep_branch=false

while [ $# -gt 0 ]; do
  case "$1" in
    --defect) defect="${2:-}"; shift 2 ;;
    --repo) repo="${2:-}"; shift 2 ;;
    --keep-branch) keep_branch=true; shift ;;
    --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$defect" ] || die "--defect is required"
validate_safe_name "$defect" "--defect"
if [ -n "$repo" ]; then
  validate_safe_name "$repo" "--repo"
fi

WORKSPACE_DIR="${WORKSPACE_DIR:-./workspace}"
BRANCH_PREFIX="${BRANCH_PREFIX:-bugfix}"
pattern="${BRANCH_PREFIX}/${defect}-*"

targets=()
if [ -n "$repo" ]; then
  if [ -d "${WORKSPACE_DIR%/}/${repo}/.git" ]; then
    targets+=("$repo")
  fi
elif [ -d "$WORKSPACE_DIR" ]; then
  for entry in "$WORKSPACE_DIR"/*/; do
    [ -d "${entry}.git" ] || continue
    name="$(basename "$entry")"
    if git -C "$entry" branch --list "$pattern" | grep -q .; then
      targets+=("$name")
    fi
  done
fi

if [ "${#targets[@]}" -eq 0 ]; then
  log_info "no workspace clones found for ${defect}"
  audit "$defect" "cleanup" "no workspace clones found to remove"
  exit 0
fi

for name in ${targets[@]+"${targets[@]}"}; do
  target="${WORKSPACE_DIR%/}/${name}"
  if [ "$keep_branch" = true ]; then
    log_info "keeping ${target} (--keep-branch)"
    audit "$defect" "cleanup" "kept workspace clone ${target} (--keep-branch)"
    continue
  fi
  rm -rf "$target"
  log_info "removed ${target}"
  audit "$defect" "cleanup" "removed workspace clone ${target}"
done
