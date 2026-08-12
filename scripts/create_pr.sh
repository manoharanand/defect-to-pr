#!/usr/bin/env bash
# Opens a pull request via the GitHub REST API. When GIT_PROVIDER=mock,
# writes the request payload to runs/<ID>/pr-request.json and returns a
# fake URL instead of calling any network endpoint -- this is how create_pr
# is tested offline. Handles the "PR already exists" case by finding and
# returning the existing PR instead of failing.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") --repo <name> --defect <ID> --head <branch> --base <branch> --title <t> --body-file <f>

Prints the PR's html_url on success (real or, in mock mode, a fake one).
EOF
}

repo="" defect="" head="" base="" title="" body_file=""

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:-}"; shift 2 ;;
    --defect) defect="${2:-}"; shift 2 ;;
    --head) head="${2:-}"; shift 2 ;;
    --base) base="${2:-}"; shift 2 ;;
    --title) title="${2:-}"; shift 2 ;;
    --body-file) body_file="${2:-}"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$repo" ] || die "--repo is required"
[ -n "$defect" ] || die "--defect is required"
[ -n "$head" ] || die "--head is required"
[ -n "$base" ] || die "--base is required"
[ -n "$title" ] || die "--title is required"
[ -n "$body_file" ] || die "--body-file is required"
validate_safe_name "$repo" "--repo"
validate_safe_name "$defect" "--defect"
[ -f "$body_file" ] || die "--body-file not found: ${body_file}"

if [ "$base" = "main" ] || [ "$base" = "master" ]; then
  : # base is expected to be the default branch for a PR target -- fine.
fi
if [ "$head" = "main" ] || [ "$head" = "master" ]; then
  die "refusing to open a PR with head=${head}; never target/branch from main/master directly"
fi

RUNS_DIR="${RUNS_DIR:-./runs}"
run_dir="${RUNS_DIR%/}/${defect}"
mkdir -p "$run_dir"

body_content="$(cat "$body_file")"
payload="$(jq -n --arg title "$title" --arg head "$head" --arg base "$base" --arg body "$body_content" \
  '{title: $title, head: $head, base: $base, body: $body}')"

GIT_PROVIDER="${GIT_PROVIDER:-mock}"

if [ "$GIT_PROVIDER" = "mock" ]; then
  echo "$payload" > "${run_dir}/pr-request.json"
  fake_url="https://mock.git.local/${GIT_OWNER:-mock-owner}/${repo}/pull/1"
  audit "$defect" "create_pr" "mock mode: wrote PR request to ${run_dir}/pr-request.json"
  log_info "mock mode: wrote PR request payload to ${run_dir}/pr-request.json"
  echo "$fake_url"
  exit 0
fi

require_env GIT_API_BASE GIT_OWNER GITHUB_TOKEN

api_url="${GIT_API_BASE%/}/repos/${GIT_OWNER}/${repo}/pulls"

response="$(curl -sS -w '\n%{http_code}' -X POST "$api_url" \
  -H "Authorization: Bearer ${GITHUB_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  -d "$payload")"

http_code="$(echo "$response" | tail -n1)"
response_body="$(echo "$response" | sed '$d')"

if [ "$http_code" = "201" ]; then
  html_url="$(echo "$response_body" | jq -r '.html_url')"
  audit "$defect" "create_pr" "created PR ${html_url} for ${repo}"
  echo "$html_url"
elif [ "$http_code" = "422" ] && echo "$response_body" | grep -qi "already exists"; then
  log_info "PR already exists for ${head} -> ${base}; looking it up"
  existing="$(curl -sS "${api_url}?head=${GIT_OWNER}:${head}&base=${base}&state=open" \
    -H "Authorization: Bearer ${GITHUB_TOKEN}" -H "Accept: application/vnd.github+json")"
  html_url="$(echo "$existing" | jq -r '.[0].html_url // empty')"
  if [ -z "$html_url" ]; then
    die "$(redact "PR already exists for ${head} -> ${base} but could not find it via search: ${existing}")"
  fi
  audit "$defect" "create_pr" "found existing PR ${html_url} for ${repo}"
  echo "$html_url"
else
  die "$(redact "create_pr failed: HTTP ${http_code}: ${response_body}")"
fi
