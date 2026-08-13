#!/usr/bin/env bash
# Shared bash helpers for scripts/. Source this, don't execute it.
#
#   source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

# --- logging -----------------------------------------------------------

log_info() { echo "[INFO]  $*" >&2; }
log_warn() { echo "[WARN]  $*" >&2; }
log_err()  { echo "[ERROR] $*" >&2; }

die() {
  log_err "$*"
  exit 1
}

# --- env validation ------------------------------------------------------

# require_env VAR1 VAR2 ... — dies naming every missing var, not just the first.
require_env() {
  local missing=()
  local name
  for name in "$@"; do
    if [ -z "${!name:-}" ]; then
      missing+=("$name")
    fi
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    die "missing required environment variable(s): ${missing[*]}"
  fi
}

# --- redaction -----------------------------------------------------------

# redact TEXT — scrubs token-shaped substrings before they hit a log or file.
redact() {
  local text="$1"
  text="${text//${GITHUB_TOKEN:-__no_github_token__}/[REDACTED:GITHUB_TOKEN]}"
  text="${text//${JIRA_API_TOKEN:-__no_jira_token__}/[REDACTED:JIRA_API_TOKEN]}"
  echo "$text" | sed -E \
    -e 's/ghp_[A-Za-z0-9]{36,}/[REDACTED]/g' \
    -e 's/github_pat_[A-Za-z0-9_]{20,}/[REDACTED]/g' \
    -e 's/(Bearer|Basic) [A-Za-z0-9._~+\/=-]{8,}/\1 [REDACTED]/g'
}

# --- audit trail -----------------------------------------------------------

# audit DEFECT_ID EVENT DETAIL — appends a redacted, structured JSON line to
# runs/<DEFECT_ID>/audit.log. Creates the run directory if needed. JSON
# encoding (quoting/escaping) is delegated to python rather than hand-rolled
# in bash, since detail strings can contain arbitrary text.
audit() {
  local defect_id="$1" event="$2" detail="${3:-}"
  local runs_dir="${RUNS_DIR:-./runs}"
  local run_dir="${runs_dir}/${defect_id}"
  mkdir -p "$run_dir"
  local safe_detail
  safe_detail="$(redact "$detail")"
  python3 -c '
import json, sys
from datetime import datetime, timezone
event, detail = sys.argv[1], sys.argv[2]
ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
print(json.dumps({"timestamp": ts, "event": event, "detail": detail}))
' "$event" "$safe_detail" >> "${run_dir}/audit.log"
}

# --- path safety -----------------------------------------------------------

# validate_safe_name NAME LABEL — dies if NAME could escape a path join
# (e.g. contains '/', '..', or other unsafe characters). Use before any
# --repo/--defect value is interpolated into a filesystem path.
validate_safe_name() {
  local name="$1" label="$2"
  if [[ -z "$name" ]] || [[ ! "$name" =~ ^[A-Za-z0-9_.-]+$ ]] || [[ "$name" == *".."* ]]; then
    die "${label} contains unsafe or empty value: '${name}' (allowed: letters, digits, '.', '_', '-')"
  fi
}

# --- mode-aware execution ---------------------------------------------------

# run_or_dry CMD... — executes CMD only when RESOLVER_MODE=live; otherwise
# prints the command it would have run and returns success without running it.
run_or_dry() {
  if [ "${RESOLVER_MODE:-mock}" = "live" ]; then
    "$@"
  else
    log_info "[dry-run: RESOLVER_MODE=${RESOLVER_MODE:-mock}] would run: $(redact "$*")"
  fi
}
