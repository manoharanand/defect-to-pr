#!/usr/bin/env bash
# Clones <url> into $WORKSPACE_DIR/<repo> if absent. If present, fetches and
# hard-resets to the default branch instead of re-cloning (idempotent).
# Refuses to discard uncommitted local changes unless --force is given.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") --repo <name> --url <remote> [--branch <default_branch>] [--defect <ID>] [--force]

  --repo    repo name; becomes the directory under \$WORKSPACE_DIR
  --url     git remote to clone from
  --branch  default branch to reset to (default: main)
  --defect  defect id, used only to attach an audit line (optional)
  --force   discard uncommitted local changes in an existing clone
EOF
}

repo="" url="" branch="main" defect="" force=false

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:-}"; shift 2 ;;
    --url) url="${2:-}"; shift 2 ;;
    --branch) branch="${2:-}"; shift 2 ;;
    --defect) defect="${2:-}"; shift 2 ;;
    --force) force=true; shift ;;
    --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$repo" ] || die "--repo is required"
[ -n "$url" ] || die "--url is required"
validate_safe_name "$repo" "--repo"
if [ -n "$defect" ]; then
  validate_safe_name "$defect" "--defect"
fi

maybe_audit() {
  if [ -n "$defect" ]; then
    audit "$defect" "$1" "$2"
  fi
}

WORKSPACE_DIR="${WORKSPACE_DIR:-./workspace}"
mkdir -p "$WORKSPACE_DIR"
target="${WORKSPACE_DIR%/}/${repo}"

if [ -d "${target}/.git" ]; then
  log_info "repo already cloned at ${target}"

  if [ -n "$(git -C "$target" status --porcelain)" ]; then
    if [ "$force" != true ]; then
      die "uncommitted changes in ${target}; re-run with --force to discard them, or commit/stash first"
    fi
    log_warn "discarding uncommitted changes in ${target} (--force)"
    git -C "$target" reset --hard -q
    git -C "$target" clean -fd -q
  fi

  git -C "$target" fetch origin -q
  git -C "$target" checkout "$branch" -q
  git -C "$target" reset --hard "origin/${branch}" -q
  maybe_audit "clone_repo" "refreshed existing clone of ${repo} at ${target} (branch=${branch})"
  log_info "refreshed ${repo} at ${target} (branch=${branch})"
else
  git clone -q "$url" "$target"
  git -C "$target" checkout "$branch" -q
  maybe_audit "clone_repo" "cloned ${repo} from ${url} into ${target}"
  log_info "cloned ${repo} into ${target}"
fi

echo "$target"
