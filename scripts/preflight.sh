#!/usr/bin/env bash
# Verifies the environment is ready to run the resolver: git present,
# required env vars for the current mode, workspace dir + disk space, and
# (skipped in mock) network reachability of the configured remotes.
# Prints a pass/fail table and exits non-zero if anything failed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--help]

Runs preflight checks for the current RESOLVER_MODE and prints a pass/fail
table. Exits non-zero if any check fails.
EOF
}

if [ "${1:-}" = "--help" ]; then
  usage
  exit 0
fi

RESOLVER_MODE="${RESOLVER_MODE:-mock}"
WORKSPACE_DIR="${WORKSPACE_DIR:-./workspace}"
MIN_FREE_KB=524288 # 512MB

declare -a NAMES=()
declare -a STATUSES=()
declare -a DETAILS=()
overall_ok=true

record() {
  NAMES+=("$1")
  STATUSES+=("$2")
  DETAILS+=("$3")
  if [ "$2" = "FAIL" ]; then
    overall_ok=false
  fi
}

# --- git present -------------------------------------------------------------

if command -v git >/dev/null 2>&1; then
  record "git installed" "PASS" "$(git --version)"
else
  record "git installed" "FAIL" "git not found on PATH"
fi

# --- required env vars for current mode ---------------------------------------

set +e
config_check_output="$(
  PYTHONPATH="${PROJECT_ROOT}" RESOLVER_MODE="$RESOLVER_MODE" python3 - <<'PYEOF' 2>&1
from tools.config import ConfigError, load

try:
    load()
    print("OK")
except ConfigError as e:
    print(f"FAIL: {e}")
    raise SystemExit(1)
PYEOF
)"
config_check_exit=$?
set -e

if [ "$config_check_exit" -eq 0 ]; then
  record "required env vars for mode=${RESOLVER_MODE}" "PASS" "all present"
else
  record "required env vars for mode=${RESOLVER_MODE}" "FAIL" "$(redact "$config_check_output")"
fi

# --- workspace dir + disk space ------------------------------------------------

mkdir -p "$WORKSPACE_DIR" 2>/dev/null || true
if [ -d "$WORKSPACE_DIR" ]; then
  record "workspace dir exists" "PASS" "$WORKSPACE_DIR"
else
  record "workspace dir exists" "FAIL" "could not create $WORKSPACE_DIR"
fi

if [ -d "$WORKSPACE_DIR" ]; then
  free_kb="$(df -Pk "$WORKSPACE_DIR" | awk 'NR==2 {print $4}')"
  if [ -n "$free_kb" ] && [ "$free_kb" -ge "$MIN_FREE_KB" ]; then
    record "workspace disk space" "PASS" "${free_kb}KB free (>= ${MIN_FREE_KB}KB required)"
  else
    record "workspace disk space" "FAIL" "${free_kb:-0}KB free, need >= ${MIN_FREE_KB}KB"
  fi
fi

# --- network reachability (skipped in mock) ------------------------------------

if [ "$RESOLVER_MODE" = "mock" ]; then
  record "network reachability" "SKIP" "mock mode: no network required"
else
  reachable=true
  detail=""
  for var in JIRA_BASE_URL GIT_API_BASE; do
    url="${!var:-}"
    if [ -z "$url" ]; then
      continue
    fi
    if curl -s -o /dev/null -m 5 -w '%{http_code}' "$url" >/tmp/preflight_http_code.$$ 2>/dev/null; then
      code="$(cat /tmp/preflight_http_code.$$)"
      rm -f /tmp/preflight_http_code.$$
      detail="${detail}${var}=${code} "
    else
      rm -f /tmp/preflight_http_code.$$ 2>/dev/null || true
      reachable=false
      detail="${detail}${var}=unreachable "
    fi
  done
  if [ "$reachable" = true ]; then
    record "network reachability" "PASS" "$detail"
  else
    record "network reachability" "FAIL" "$detail"
  fi
fi

# --- print table ---------------------------------------------------------------

printf "\n%-40s %-6s %s\n" "CHECK" "RESULT" "DETAIL"
printf "%-40s %-6s %s\n" "-----" "------" "------"
for i in "${!NAMES[@]}"; do
  printf "%-40s %-6s %s\n" "${NAMES[$i]}" "${STATUSES[$i]}" "${DETAILS[$i]}"
done
echo

if [ "$overall_ok" = true ]; then
  log_info "preflight checks passed"
  exit 0
else
  log_err "preflight checks failed"
  exit 1
fi
