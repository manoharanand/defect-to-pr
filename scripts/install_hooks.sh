#!/usr/bin/env bash
# Installs the tracked pre-commit secret-scanning hook into .git/hooks/.
# git doesn't version .git/hooks itself, so this copy step is how the
# tracked scripts/hooks/pre-commit actually takes effect locally.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--help]

Copies scripts/hooks/pre-commit into .git/hooks/pre-commit and makes it
executable. Safe to re-run.
EOF
}

if [ "${1:-}" = "--help" ]; then
  usage
  exit 0
fi

git_dir="$(git -C "$PROJECT_ROOT" rev-parse --absolute-git-dir)"
hooks_dir="${git_dir}/hooks"
mkdir -p "$hooks_dir"
cp "${SCRIPT_DIR}/hooks/pre-commit" "${hooks_dir}/pre-commit"
chmod +x "${hooks_dir}/pre-commit"
log_info "installed pre-commit hook to ${hooks_dir}/pre-commit"
