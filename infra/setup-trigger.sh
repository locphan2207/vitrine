#!/usr/bin/env bash
# Set up Cloud Build's 2nd-gen GitHub connection, repository link, and
# push-to-main deploy trigger for Vitrine. Safe to run more than once.
#
# Required environment variables:
#   PROJECT_ID     Google Cloud project ID
#
# Optional environment variables:
#   REGION         Cloud Build and Cloud Run region (default: us-central1)
#   GITHUB_OWNER   GitHub owner (default: locphan2207)
#   GITHUB_REPO    GitHub repository name (default: vitrine)
#   CONNECTION     Cloud Build 2nd-gen connection name (default: github)
#   REPO_LINK      Cloud Build repository link name (default: vitrine)
#   TRIGGER        Cloud Build trigger name (default: vitrine-deploy)
#   SERVICE        Cloud Run service name (default: vitrine)
#   ARTIFACT_REPO  Artifact Registry repository name (default: vitrine)
#
# Exits with code 2 when the GitHub connection needs browser authorization
# (printing the URL to open) so the caller can authorize and re-run.

set -euo pipefail

if [[ -z "${PROJECT_ID:-}" ]]; then
  echo "Error: environment variable PROJECT_ID must be set." >&2
  exit 1
fi

REGION="${REGION:-us-central1}"
GITHUB_OWNER="${GITHUB_OWNER:-locphan2207}"
GITHUB_REPO="${GITHUB_REPO:-vitrine}"
CONNECTION="${CONNECTION:-github}"
REPO_LINK="${REPO_LINK:-vitrine}"
TRIGGER="${TRIGGER:-vitrine-deploy}"
SERVICE="${SERVICE:-vitrine}"
ARTIFACT_REPO="${ARTIFACT_REPO:-vitrine}"

BILLING_FLAG=()
if [[ -n "${CLOUDSDK_AUTH_ACCESS_TOKEN:-}${CLOUDSDK_AUTH_ACCESS_TOKEN_FILE:-}" ]]; then
  BILLING_FLAG=("--billing-project=${PROJECT_ID}")
fi

retry_iam() {
  local attempt=1
  while true; do
    if "$@"; then
      return 0
    fi
    if [[ "${attempt}" -ge 5 ]]; then
      return 1
    fi
    attempt=$((attempt + 1))
    sleep 3
  done
}

# 0. Cloud Build service agent Secret Manager role (required for 2nd-gen GitHub
# connections to create and manage the OAuth token secret). Omit --billing-project
# on gcloud projects commands.
echo "==> Ensuring Cloud Build service agent Secret Manager role..."
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format="value(projectNumber)" --quiet)"
CLOUDBUILD_AGENT="service-${PROJECT_NUMBER}@gcp-sa-cloudbuild.iam.gserviceaccount.com"
retry_iam gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${CLOUDBUILD_AGENT}" \
  --role="roles/secretmanager.admin" \
  --condition=None \
  --quiet >/dev/null

# 1. Cloud Build 2nd-gen GitHub connection
echo "==> Checking Cloud Build GitHub connection..."
if ! gcloud builds connections describe "${CONNECTION}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds connections create github "${CONNECTION}" \
    --region="${REGION}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet
fi

CONN_JSON="$(gcloud builds connections describe "${CONNECTION}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json(installationState)" \
  --quiet)"

STAGE="$(python3 -c 'import json, sys; print((json.load(sys.stdin).get("installationState") or {}).get("stage", ""))' <<<"${CONN_JSON}")"
ACTION_URI="$(python3 -c 'import json, sys; print((json.load(sys.stdin).get("installationState") or {}).get("actionUri", ""))' <<<"${CONN_JSON}")"
STAGE_MSG="$(python3 -c 'import json, sys; print((json.load(sys.stdin).get("installationState") or {}).get("message", ""))' <<<"${CONN_JSON}")"

if [[ "${STAGE}" != "COMPLETE" ]]; then
  echo "GitHub connection is not complete yet (stage: ${STAGE:-unknown})."
  if [[ -n "${STAGE_MSG}" ]]; then
    echo "${STAGE_MSG}"
  fi
  if [[ -n "${ACTION_URI}" ]]; then
    echo ""
    echo "Open this link in your browser to authorize Cloud Build with GitHub:"
    echo "  ${ACTION_URI}"
    echo ""
  fi
  echo "After finishing that step, re-run infra/setup-trigger.sh."
  exit 2
fi

echo "    GitHub connection is COMPLETE."

# 2. Repository link inside the connection
echo "==> Ensuring Cloud Build repository link..."
REMOTE_URI="https://github.com/${GITHUB_OWNER}/${GITHUB_REPO}.git"
if ! gcloud builds repositories describe "${REPO_LINK}" \
  --connection="${CONNECTION}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds repositories create "${REPO_LINK}" \
    --connection="${CONNECTION}" \
    --region="${REGION}" \
    --remote-uri="${REMOTE_URI}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet
  echo "    Linked ${REMOTE_URI}."
else
  echo "    Repository link already exists."
fi

# 3. Push-to-main deploy trigger (never runs on pull requests)
echo "==> Ensuring Cloud Build deploy trigger..."
if ! gcloud builds triggers describe "${TRIGGER}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds triggers create github \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --region="${REGION}" \
    --name="${TRIGGER}" \
    --description="Deploy Vitrine after a merge to main" \
    --repository="projects/${PROJECT_ID}/locations/${REGION}/connections/${CONNECTION}/repositories/${REPO_LINK}" \
    --branch-pattern="^main$" \
    --build-config="cloudbuild.yaml" \
    --ignored-files="docs/**,**/*.md,*.md,.agents/**,.claude/**" \
    --service-account="projects/${PROJECT_ID}/serviceAccounts/builder@${PROJECT_ID}.iam.gserviceaccount.com" \
    --substitutions="_REGION=${REGION},_REPO=${ARTIFACT_REPO},_SERVICE=${SERVICE}" \
    --quiet
  echo "    Created push-to-main trigger."
else
  echo "    Trigger already exists."
fi

echo "==> Trigger setup complete."
