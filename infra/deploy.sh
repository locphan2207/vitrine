#!/usr/bin/env bash
# Controlled deploy of Vitrine to Cloud Run via Cloud Build.
# Refuses to run unless the local checkout is on a clean, up-to-date main branch
# matching origin/main.
#
# Required environment variables:
#   PROJECT_ID     Google Cloud project ID
#
# Optional environment variables:
#   REGION         Cloud Build and Cloud Run region (default: us-central1)
#   SERVICE        Cloud Run service name (default: vitrine)
#   CURATOR_JOB    Cloud Run Job name (default: vitrine-curator)
#   ARTIFACT_REPO  Artifact Registry repository name (default: vitrine)
#   GITHUB_OWNER   GitHub owner (default: locphan2207)
#   GITHUB_REPO    GitHub repository name (default: vitrine)

set -euo pipefail

if [[ -z "${PROJECT_ID:-}" ]]; then
  echo "Error: environment variable PROJECT_ID must be set." >&2
  exit 1
fi

REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-vitrine}"
CURATOR_JOB="${CURATOR_JOB:-vitrine-curator}"
ARTIFACT_REPO="${ARTIFACT_REPO:-vitrine}"
GITHUB_OWNER="${GITHUB_OWNER:-locphan2207}"
GITHUB_REPO="${GITHUB_REPO:-vitrine}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(git -C "${SCRIPT_DIR}/.." rev-parse --show-toplevel)"

# Guard 1: must be on main
BRANCH="$(git -C "${REPO_ROOT}" symbolic-ref --quiet --short HEAD || true)"
if [[ "${BRANCH}" != "main" ]]; then
  echo "Error: refusing to deploy from '${BRANCH:-detached HEAD}'. Switch to main first." >&2
  exit 1
fi

# Guard 2: working tree must be clean
if [[ -n "$(git -C "${REPO_ROOT}" status --porcelain)" ]]; then
  echo "Error: refusing to deploy with uncommitted changes. Clean the working tree first." >&2
  exit 1
fi

# Guard 3: local main must match origin/main
echo "==> Verifying local main matches origin/main..."
git -C "${REPO_ROOT}" fetch --quiet origin main

COMMIT_SHA="$(git -C "${REPO_ROOT}" rev-parse HEAD)"
ORIGIN_SHA="$(git -C "${REPO_ROOT}" rev-parse origin/main)"
if [[ "${COMMIT_SHA}" != "${ORIGIN_SHA}" ]]; then
  echo "Error: local main (${COMMIT_SHA:0:7}) does not match origin/main (${ORIGIN_SHA:0:7}). Sync main first." >&2
  exit 1
fi

SHORT_SHA="$(git -C "${REPO_ROOT}" rev-parse --short=7 HEAD)"

BILLING_FLAG=()
if [[ -n "${CLOUDSDK_AUTH_ACCESS_TOKEN:-}${CLOUDSDK_AUTH_ACCESS_TOKEN_FILE:-}" ]]; then
  BILLING_FLAG=("--billing-project=${PROJECT_ID}")
fi

echo "==> Submitting Cloud Build for commit ${SHORT_SHA}..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds submit \
  "https://github.com/${GITHUB_OWNER}/${GITHUB_REPO}" \
  --git-source-revision="${COMMIT_SHA}" \
  --region="${REGION}" \
  --config="${REPO_ROOT}/cloudbuild.yaml" \
  --service-account="projects/${PROJECT_ID}/serviceAccounts/builder@${PROJECT_ID}.iam.gserviceaccount.com" \
  --substitutions="_REGION=${REGION},_REPO=${ARTIFACT_REPO},_SERVICE=${SERVICE},_CURATOR_JOB=${CURATOR_JOB},_TAG=${SHORT_SHA}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --quiet

REVISION="$(gcloud run services describe "${SERVICE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(status.latestReadyRevisionName)" \
  --quiet)"

echo "==> Deployed Cloud Run revision: ${REVISION:-unknown} and updated curator job ${CURATOR_JOB} (commit ${SHORT_SHA})."
