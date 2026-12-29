#!/usr/bin/env bash
# Create one JSON key for the reviewer service account only, outside this
# repository. Never prints the key contents.
#
# Usage:
#   PROJECT_ID=... infra/create-reviewer-key.sh /path/outside/repo/reviewer-key.json

set -euo pipefail

if [[ -z "${PROJECT_ID:-}" ]]; then
  echo "Error: environment variable PROJECT_ID must be set." >&2
  exit 1
fi

if [[ $# -ne 1 || -z "${1}" ]]; then
  echo "Usage: PROJECT_ID=... $0 /path/outside/repo/reviewer-key.json" >&2
  exit 1
fi

RAW_TARGET="$1"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(git -C "${SCRIPT_DIR}/.." rev-parse --show-toplevel 2>/dev/null || (cd "${SCRIPT_DIR}/.." && pwd))"

# Resolve both paths (including symlinks) and refuse anything inside the repo.
RESOLVED_TARGET="$(python3 - "${REPO_ROOT}" "${RAW_TARGET}" <<'PY'
import os
import sys

repo_root = os.path.realpath(sys.argv[1])
target = os.path.realpath(sys.argv[2])

try:
    common = os.path.commonpath([repo_root, target])
except ValueError:
    common = ""

if common == repo_root:
    sys.stderr.write("Error: refusing to write a key inside the git repository.\n")
    sys.exit(1)

print(target)
PY
)"

if [[ -e "${RESOLVED_TARGET}" ]]; then
  echo "Error: target file already exists: ${RESOLVED_TARGET}" >&2
  exit 1
fi

BILLING_FLAG=()
if [[ -n "${CLOUDSDK_AUTH_ACCESS_TOKEN:-}${CLOUDSDK_AUTH_ACCESS_TOKEN_FILE:-}" ]]; then
  BILLING_FLAG=("--billing-project=${PROJECT_ID}")
fi

mkdir -p "$(dirname "${RESOLVED_TARGET}")"
umask 077

gcloud iam service-accounts keys create "${RESOLVED_TARGET}" \
  --iam-account="reviewer@${PROJECT_ID}.iam.gserviceaccount.com" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --quiet >/dev/null

chmod 600 "${RESOLVED_TARGET}"

echo "Saved reviewer key to: ${RESOLVED_TARGET} (mode 600)."
echo "Next: save it in Claude's settings, test it, and then delete ${RESOLVED_TARGET}."
