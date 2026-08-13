#!/usr/bin/env bash
# Scans the given path(s) for secret-shaped strings (GitHub PATs, Atlassian
# API tokens, JWTs, Basic/Bearer headers). Exits 0 if clean, 1 if not.
# Intended primary targets: runs/, patch.diff, PR bodies -- but works on
# any path.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

usage() {
  cat <<EOF
Usage: $(basename "$0") <path>...

Scans file(s)/directory(ies) for secret-shaped strings. Exits 0 if clean,
1 and prints findings to stderr if not.
EOF
}

if [ $# -lt 1 ] || [ "$1" = "--help" ]; then
  usage
  [ "${1:-}" = "--help" ] && exit 0
  exit 1
fi

if PYTHONPATH="$PROJECT_ROOT" python3 -m tools.secrets "$@"; then
  log_info "no secret-shaped strings found in: $*"
  exit 0
else
  log_err "secret-shaped strings found in: $*"
  exit 1
fi
