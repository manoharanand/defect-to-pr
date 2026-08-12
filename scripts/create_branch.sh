#!/usr/bin/env bash
# Creates (or checks out) bugfix/<defect>-<slug> off an up-to-date default
# branch. Refuses to run if HEAD is dirty, or if the branch already exists
# with commits that diverge from the base branch (unpushed work).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") --repo <name> --defect <ID> --slug <text> [--base <branch>]

  --repo    repo name; must already be cloned under \$WORKSPACE_DIR (see clone_repo.sh)
  --defect  defect id, e.g. DEF-1234
  --slug    free-text description; sanitized to lowercase alphanumeric + hyphens, max 40 chars
  --base    base branch to branch off of (default: main)

Prints the created/checked-out branch name on success.
EOF
}

repo="" defect="" slug="" base="main"

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:-}"; shift 2 ;;
    --defect) defect="${2:-}"; shift 2 ;;
    --slug) slug="${2:-}"; shift 2 ;;
    --base) base="${2:-}"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$repo" ] || die "--repo is required"
[ -n "$defect" ] || die "--defect is required"
[ -n "$slug" ] || die "--slug is required"
validate_safe_name "$repo" "--repo"
validate_safe_name "$defect" "--defect"

sanitize_slug() {
  local raw="$1" out
  out="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
  out="$(printf '%s' "$out" | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//')"
  printf '%s' "${out:0:40}"
}

sanitized_slug="$(sanitize_slug "$slug")"
[ -n "$sanitized_slug" ] || die "--slug sanitized to an empty string: '${slug}'"

BRANCH_PREFIX="${BRANCH_PREFIX:-bugfix}"
branch_name="${BRANCH_PREFIX}/${defect}-${sanitized_slug}"

WORKSPACE_DIR="${WORKSPACE_DIR:-./workspace}"
target="${WORKSPACE_DIR%/}/${repo}"
[ -d "${target}/.git" ] || die "repo not cloned at ${target}; run clone_repo.sh first"

dirty="$(git -C "$target" status --porcelain)"
[ -z "$dirty" ] || die "HEAD is dirty in ${target}; commit or stash before creating a branch"

git -C "$target" fetch origin -q
git -C "$target" checkout "$base" -q
git -C "$target" reset --hard "origin/${base}" -q

if git -C "$target" show-ref --verify --quiet "refs/heads/${branch_name}"; then
  ahead="$(git -C "$target" rev-list --count "${base}..${branch_name}")"
  if [ "$ahead" -gt 0 ]; then
    die "branch ${branch_name} already exists with ${ahead} commit(s) diverging from ${base}; resolve manually before re-running"
  fi
  log_info "branch ${branch_name} already exists and is up to date with ${base}; checking out"
  git -C "$target" checkout "$branch_name" -q
  audit "$defect" "create_branch" "checked out existing up-to-date branch ${branch_name} in ${repo}"
else
  git -C "$target" checkout -b "$branch_name" -q
  audit "$defect" "create_branch" "created branch ${branch_name} in ${repo} off ${base}"
  log_info "created ${branch_name} in ${repo} off ${base}"
fi

echo "$branch_name"
