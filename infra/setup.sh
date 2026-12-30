#!/usr/bin/env bash
# Set up Vitrine's Google Cloud resources. Safe to run more than once.
#
# Required environment variables:
#   PROJECT_ID       Google Cloud project ID to create or reuse
#   BILLING_ACCOUNT  Cloud Billing account ID (0X0X0X-0X0X0X-0X0X0X)
#   BUCKET           Globally unique Cloud Storage bucket name
#
# Optional environment variables:
#   PROJECT_NAME         Display name for a new project (default: Vitrine)
#   REGION               Region for bucket, registry and Cloud Run (default: us-central1)
#   SERVICE              Cloud Run service name (default: vitrine)
#   CURATOR_JOB          Cloud Run Job name for weekly curation (default: vitrine-curator)
#   SCHEDULER_JOB        Cloud Scheduler job name (default: vitrine-weekly-curate)
#   CURATOR_SCHEDULE     Cron schedule for weekly curation (default: 0 15 * * 0)
#   CURATOR_TIME_ZONE    IANA time zone for CURATOR_SCHEDULE (default: Etc/UTC)
#   VERTEX_LOCATION      Vertex AI location for the curator (default: global)
#   CURATOR_MODEL        Vertex AI publisher model ID for the curator (default: gemini-3.8-flash)
#   ARTIFACT_REPO        Artifact Registry repository name (default: vitrine)
#   GITHUB_OWNER         GitHub owner for Cloud Build initial image (default: locphan2207)
#   GITHUB_REPO          GitHub repo for Cloud Build initial image (default: vitrine)
#   GIT_SOURCE_REVISION    Git ref for Cloud Build initial image (default: main)
#   REBUILD_INITIAL        Set to 1 to force rebuilding the :initial images (default: 0)
#   REVIEWER_IMPERSONATOR  Google account email granted roles/iam.serviceAccountTokenCreator on reviewer for manual operator runs (default: active gcloud account)

set -euo pipefail

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "Error: environment variable ${name} must be set." >&2
    exit 1
  fi
}

require_env PROJECT_ID
require_env BILLING_ACCOUNT
require_env BUCKET

PROJECT_NAME="${PROJECT_NAME:-Vitrine}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-vitrine}"
CURATOR_JOB="${CURATOR_JOB:-vitrine-curator}"
SCHEDULER_JOB="${SCHEDULER_JOB:-vitrine-weekly-curate}"
CURATOR_SCHEDULE="${CURATOR_SCHEDULE:-0 15 * * 0}"
CURATOR_TIME_ZONE="${CURATOR_TIME_ZONE:-Etc/UTC}"
VERTEX_LOCATION="${VERTEX_LOCATION:-global}"
CURATOR_MODEL="${CURATOR_MODEL:-gemini-3.8-flash}"
ARTIFACT_REPO="${ARTIFACT_REPO:-vitrine}"
GITHUB_OWNER="${GITHUB_OWNER:-locphan2207}"
GITHUB_REPO="${GITHUB_REPO:-vitrine}"
GIT_SOURCE_REVISION="${GIT_SOURCE_REVISION:-main}"
REBUILD_INITIAL="${REBUILD_INITIAL:-0}"
REVIEWER_IMPERSONATOR="${REVIEWER_IMPERSONATOR:-}"

# Token-auth environments require --billing-project on project-scoped gcloud
# commands (and X-Goog-User-Project on REST calls), but never on gcloud
# projects, gcloud services, or gcloud billing projects commands.
USE_TOKEN_AUTH=0
BILLING_FLAG=()
if [[ -n "${CLOUDSDK_AUTH_ACCESS_TOKEN:-}${CLOUDSDK_AUTH_ACCESS_TOKEN_FILE:-}" ]]; then
  USE_TOKEN_AUTH=1
  BILLING_FLAG=("--billing-project=${PROJECT_ID}")
fi

TMPDIR_WORK="$(mktemp -d)"
trap 'rm -rf "${TMPDIR_WORK}"' EXIT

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

# 1. Project and billing link
echo "==> Ensuring Google Cloud project and billing link..."
if ! gcloud projects describe "${PROJECT_ID}" --format="value(projectId)" --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud projects create "${PROJECT_ID}" \
    --name="${PROJECT_NAME}" \
    --quiet
fi

CURRENT_BILLING="$(gcloud billing projects describe "${PROJECT_ID}" --format="value(billingAccountName)" --quiet 2>/dev/null || true)"
if [[ "${CURRENT_BILLING}" != "billingAccounts/${BILLING_ACCOUNT}" ]]; then
  gcloud billing projects link "${PROJECT_ID}" \
    --billing-account="${BILLING_ACCOUNT}" \
    --quiet
fi

PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format="value(projectNumber)" --quiet)"

# 2. Required APIs
echo "==> Enabling required APIs..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud services enable \
  run.googleapis.com \
  storage.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  billingbudgets.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  aiplatform.googleapis.com \
  cloudscheduler.googleapis.com \
  --project="${PROJECT_ID}" \
  --quiet

# 3. Private Cloud Storage bucket and empty folder objects
echo "==> Ensuring private Cloud Storage bucket and folder objects..."
if ! gcloud storage buckets describe "gs://${BUCKET}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud storage buckets create "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --location="${REGION}" \
    --uniform-bucket-level-access \
    --public-access-prevention \
    --soft-delete-duration=90d \
    --quiet
fi

gcloud storage buckets update "gs://${BUCKET}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --uniform-bucket-level-access \
  --public-access-prevention \
  --soft-delete-duration=90d \
  --quiet

# Create exact 0-byte objects "site/" and "site/img/" via the GCS JSON API so
# Cloud Run's GCSFuse mount works with implicit-dirs=false.
PROJECT_ID="${PROJECT_ID}" BUCKET="${BUCKET}" USE_TOKEN_AUTH="${USE_TOKEN_AUTH}" python3 - <<'PY'
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

bucket = os.environ["BUCKET"]
project_id = os.environ["PROJECT_ID"]
use_token_auth = os.environ["USE_TOKEN_AUTH"] == "1"
token = subprocess.check_output(
    ["gcloud", "auth", "print-access-token", "--quiet"], text=True
).strip()

for folder in ("site/", "site/img/"):
    query = urllib.parse.urlencode(
        {"uploadType": "media", "name": folder, "ifGenerationMatch": "0"}
    )
    url = (
        f"https://storage.googleapis.com/upload/storage/v1/b/"
        f"{urllib.parse.quote(bucket, safe='')}/o?{query}"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Content-Length": "0",
    }
    if use_token_auth:
        headers["X-Goog-User-Project"] = project_id
    req = urllib.request.Request(url, data=b"", headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
        print(f"    Created folder object: {folder}")
    except urllib.error.HTTPError as err:
        err.close()
        if err.code == 412:
            print(f"    Folder object already exists: {folder}")
        else:
            raise SystemExit(
                f"Failed to create folder object {folder}: HTTP {err.code} {err.reason}"
            )
PY

# 4. Artifact Registry Docker repository and cleanup policy (keep 5 newest images)
echo "==> Ensuring Artifact Registry repository and cleanup policy..."
if ! gcloud artifacts repositories describe "${ARTIFACT_REPO}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF retry_iam gcloud artifacts repositories create "${ARTIFACT_REPO}" \
    --location="${REGION}" \
    --repository-format=docker \
    --description="Vitrine website container images" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet
fi

cat >"${TMPDIR_WORK}/cleanup-policy.json" <<'JSON'
[
  {
    "name": "delete-old",
    "action": {
      "type": "Delete"
    },
    "condition": {
      "tagState": "any"
    }
  },
  {
    "name": "keep-recent",
    "action": {
      "type": "Keep"
    },
    "mostRecentVersions": {
      "keepCount": 5
    }
  }
]
JSON

gcloud artifacts repositories set-cleanup-policies "${ARTIFACT_REPO}" \
  --location="${REGION}" \
  --policy="${TMPDIR_WORK}/cleanup-policy.json" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --quiet

# 5. Service accounts: website, reviewer, builder
echo "==> Ensuring service accounts..."
ensure_sa() {
  local sa_name="$1"
  local display_name="$2"
  local email="${sa_name}@${PROJECT_ID}.iam.gserviceaccount.com"
  if ! gcloud iam service-accounts describe "${email}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --format="value(email)" \
    --quiet >/dev/null 2>&1; then
    gcloud iam service-accounts create "${sa_name}" \
      --display-name="${display_name}" \
      --project="${PROJECT_ID}" \
      ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
      --quiet
  fi
}

ensure_sa "website" "Vitrine website"
ensure_sa "reviewer" "Vitrine reviewer"
ensure_sa "builder" "Vitrine builder"
ensure_sa "scheduler" "Vitrine weekly scheduler"

WEBSITE_SA="website@${PROJECT_ID}.iam.gserviceaccount.com"
REVIEWER_SA="reviewer@${PROJECT_ID}.iam.gserviceaccount.com"
BUILDER_SA="builder@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULER_SA="scheduler@${PROJECT_ID}.iam.gserviceaccount.com"

# 6. Scoped IAM roles (only what each identity needs, never broad project roles)
echo "==> Ensuring scoped IAM roles..."
retry_iam gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${WEBSITE_SA}" \
  --role="roles/storage.objectViewer" \
  --quiet >/dev/null

retry_iam gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${REVIEWER_SA}" \
  --role="roles/storage.objectUser" \
  --quiet >/dev/null

retry_iam gcloud artifacts repositories add-iam-policy-binding "${ARTIFACT_REPO}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/artifactregistry.writer" \
  --quiet >/dev/null

retry_iam gcloud iam service-accounts add-iam-policy-binding "${WEBSITE_SA}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/iam.serviceAccountUser" \
  --quiet >/dev/null

retry_iam gcloud iam service-accounts add-iam-policy-binding "${REVIEWER_SA}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/iam.serviceAccountUser" \
  --quiet >/dev/null

# Allow keyless short-lived impersonation of reviewer for emergency manual CLI runs (take-down/restore).
if [[ -z "${REVIEWER_IMPERSONATOR}" ]]; then
  REVIEWER_IMPERSONATOR="$(gcloud config get account --quiet 2>/dev/null || true)"
fi
if [[ "${REVIEWER_IMPERSONATOR}" == "(unset)" ]]; then
  REVIEWER_IMPERSONATOR=""
fi
if [[ -n "${REVIEWER_IMPERSONATOR}" ]]; then
  retry_iam gcloud iam service-accounts add-iam-policy-binding "${REVIEWER_SA}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --member="user:${REVIEWER_IMPERSONATOR#user:}" \
    --role="roles/iam.serviceAccountTokenCreator" \
    --quiet >/dev/null
else
  echo "Warning: REVIEWER_IMPERSONATOR not set and active gcloud account is empty; skipping reviewer impersonation binding." >&2
fi

# Cloud Build requires roles/logging.logWriter on the project for a custom SA
# writing to CLOUD_LOGGING_ONLY. Omit --billing-project on gcloud projects.
retry_iam gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/logging.logWriter" \
  --condition=None \
  --quiet >/dev/null

# Reviewer Cloud Run Job calls Vertex AI to inspect new story photos without static API keys.
retry_iam gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${REVIEWER_SA}" \
  --role="roles/aiplatform.user" \
  --condition=None \
  --quiet >/dev/null

# 7. Initial container images (website + weekly curator)
build_initial_image() {
  local dockerfile="$1"
  local image="$2"
  echo "==> Building initial container image (${dockerfile}) in Cloud Build..."
  cat >"${TMPDIR_WORK}/initial-build.yaml" <<YAML
steps:
  - name: gcr.io/cloud-builders/docker
    args: ['build', '-f', '${dockerfile}', '-t', '\${_IMAGE}', '.']
images:
  - '\${_IMAGE}'
options:
  logging: CLOUD_LOGGING_ONLY
YAML
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds submit \
    "https://github.com/${GITHUB_OWNER}/${GITHUB_REPO}" \
    --git-source-revision="${GIT_SOURCE_REVISION}" \
    --region="${REGION}" \
    --config="${TMPDIR_WORK}/initial-build.yaml" \
    --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILDER_SA}" \
    --substitutions="_IMAGE=${image}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet
}

INITIAL_IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${ARTIFACT_REPO}/${SERVICE}:initial"
EXISTING_IMAGE="$(gcloud run services describe "${SERVICE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(spec.template.spec.containers[0].image)" \
  --quiet 2>/dev/null || true)"

if [[ -z "${EXISTING_IMAGE}" || "${REBUILD_INITIAL}" == "1" ]]; then
  if [[ "${REBUILD_INITIAL}" == "1" ]] || ! gcloud artifacts docker images describe "${INITIAL_IMAGE}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet >/dev/null 2>&1; then
    build_initial_image "server/Dockerfile" "${INITIAL_IMAGE}"
  fi
  DEPLOY_IMAGE="${INITIAL_IMAGE}"
else
  echo "==> Cloud Run service already exists; keeping current image."
  DEPLOY_IMAGE="${EXISTING_IMAGE}"
fi

CURATOR_INITIAL_IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${ARTIFACT_REPO}/${CURATOR_JOB}:initial"
CURATOR_EXISTING_IMAGE="$(gcloud run jobs describe "${CURATOR_JOB}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(spec.template.spec.template.spec.containers[0].image)" \
  --quiet 2>/dev/null || true)"

if [[ -z "${CURATOR_EXISTING_IMAGE}" || "${REBUILD_INITIAL}" == "1" ]]; then
  if [[ "${REBUILD_INITIAL}" == "1" ]] || ! gcloud artifacts docker images describe "${CURATOR_INITIAL_IMAGE}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --quiet >/dev/null 2>&1; then
    build_initial_image "curator/Dockerfile" "${CURATOR_INITIAL_IMAGE}"
  fi
  CURATOR_DEPLOY_IMAGE="${CURATOR_INITIAL_IMAGE}"
else
  echo "==> Curator Cloud Run job already exists; keeping current image."
  CURATOR_DEPLOY_IMAGE="${CURATOR_EXISTING_IMAGE}"
fi

# 8. Public Cloud Run service with read-only site/ mount
echo "==> Deploying Cloud Run service..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud run deploy "${SERVICE}" \
  --image="${DEPLOY_IMAGE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --service-account="${WEBSITE_SA}" \
  --no-invoker-iam-check \
  --max-instances=2 \
  --port=8080 \
  --add-volume="name=stories,type=cloud-storage,bucket=${BUCKET},readonly=true,mount-options=only-dir=site;implicit-dirs=false" \
  --add-volume-mount="volume=stories,mount-path=/stories" \
  --quiet

# 8b. Autonomous weekly curator Cloud Run Job (runs as reviewer SA, zero laptop/client dependency)
echo "==> Deploying weekly curator Cloud Run job..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud run jobs deploy "${CURATOR_JOB}" \
  --image="${CURATOR_DEPLOY_IMAGE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --service-account="${REVIEWER_SA}" \
  --tasks=1 \
  --max-retries=1 \
  --task-timeout=15m \
  --cpu=1 \
  --memory=1Gi \
  --set-env-vars="LIVE_BUCKET=${BUCKET},PROJECT_ID=${PROJECT_ID},VERTEX_LOCATION=${VERTEX_LOCATION},CURATOR_MODEL=${CURATOR_MODEL}" \
  --quiet

# 9. Grant builder deploy rights and scheduler invoke rights on Cloud Run resources
echo "==> Granting scoped IAM roles on Cloud Run service and curator job..."
retry_iam gcloud run services add-iam-policy-binding "${SERVICE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/run.developer" \
  --quiet >/dev/null

retry_iam gcloud run jobs add-iam-policy-binding "${CURATOR_JOB}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/run.developer" \
  --quiet >/dev/null

retry_iam gcloud run jobs add-iam-policy-binding "${CURATOR_JOB}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --member="serviceAccount:${SCHEDULER_SA}" \
  --role="roles/run.invoker" \
  --quiet >/dev/null

# 9b. Weekly Cloud Scheduler trigger for the curator Cloud Run Job
echo "==> Ensuring weekly Cloud Scheduler job..."
CURATOR_RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${CURATOR_JOB}:run"
if gcloud scheduler jobs describe "${SCHEDULER_JOB}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="value(name)" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud scheduler jobs update http "${SCHEDULER_JOB}" \
    --location="${REGION}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --description="Trigger Vitrine weekly story curation job" \
    --schedule="${CURATOR_SCHEDULE}" \
    --time-zone="${CURATOR_TIME_ZONE}" \
    --uri="${CURATOR_RUN_URI}" \
    --http-method=POST \
    --oauth-service-account-email="${SCHEDULER_SA}" \
    --quiet
else
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud scheduler jobs create http "${SCHEDULER_JOB}" \
    --location="${REGION}" \
    --project="${PROJECT_ID}" \
    ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
    --description="Trigger Vitrine weekly story curation job" \
    --schedule="${CURATOR_SCHEDULE}" \
    --time-zone="${CURATOR_TIME_ZONE}" \
    --uri="${CURATOR_RUN_URI}" \
    --http-method=POST \
    --oauth-service-account-email="${SCHEDULER_SA}" \
    --quiet
fi

# 10. Billing controls: $5 monthly Cloud Run spend cap and $1 monthly project alert
echo "==> Ensuring billing spend cap and budget alert..."
PROJECT_ID="${PROJECT_ID}" PROJECT_NUMBER="${PROJECT_NUMBER}" BILLING_ACCOUNT="${BILLING_ACCOUNT}" python3 - <<'PY'
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

project_id = os.environ["PROJECT_ID"]
project_number = os.environ["PROJECT_NUMBER"]
billing_account = os.environ["BILLING_ACCOUNT"]

token = subprocess.check_output(
    ["gcloud", "auth", "print-access-token", "--quiet"], text=True
).strip()

base_url = (
    f"https://billingbudgets.googleapis.com/v1/billingAccounts/"
    f"{urllib.parse.quote(billing_account, safe='')}/budgets"
)
base_headers = {
    "Authorization": f"Bearer {token}",
    "X-Goog-User-Project": project_id,
    "Content-Type": "application/json; charset=utf-8",
}

def api_call(method, url, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=base_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        err.close()
        raise SystemExit(
            f"Billing Budget API {method} failed (HTTP {err.code}): {detail}"
        )

budgets = []
page_token = None
while True:
    url = base_url
    if page_token:
        url = f"{base_url}?{urllib.parse.urlencode({'pageToken': page_token})}"
    resp = api_call("GET", url)
    budgets.extend(resp.get("budgets", []))
    page_token = resp.get("nextPageToken")
    if not page_token:
        break

project_refs = {f"projects/{project_id}", f"projects/{project_number}"}

def matches_project(budget):
    projects = budget.get("budgetFilter", {}).get("projects", [])
    return len(projects) == 1 and projects[0] in project_refs

has_spend_cap = any(
    matches_project(b)
    and "services/152E-C115-5142" in b.get("budgetFilter", {}).get("services", [])
    and bool(b.get("spendCap"))
    for b in budgets
)

has_alert = any(
    matches_project(b)
    and not b.get("spendCap")
    and not b.get("budgetFilter", {}).get("services")
    and (
        b.get("displayName") == "Vitrine $1 monthly alert"
        or str(b.get("amount", {}).get("specifiedAmount", {}).get("units", "")) == "1"
    )
    for b in budgets
)

if has_spend_cap:
    print("    Cloud Run $5 spend cap already exists.")
else:
    api_call(
        "POST",
        base_url,
        {
            "displayName": "Vitrine Cloud Run $5 cap",
            "budgetFilter": {
                "projects": [f"projects/{project_id}"],
                "services": ["services/152E-C115-5142"],
                "creditTypesTreatment": "EXCLUDE_ALL_CREDITS",
                "calendarPeriod": "MONTH",
            },
            "amount": {"specifiedAmount": {"units": "5", "nanos": 0}},
            "thresholdRules": [
                {"thresholdPercent": 0.5},
                {"thresholdPercent": 0.8},
                {"thresholdPercent": 1.0},
            ],
            "notificationsRule": {"enableProjectLevelRecipients": True},
            "spendCap": {"inputState": "CONFIGURED"},
        },
    )
    print("    Created Cloud Run $5 spend cap.")

if has_alert:
    print("    $1 monthly project alert already exists.")
else:
    api_call(
        "POST",
        base_url,
        {
            "displayName": "Vitrine $1 monthly alert",
            "budgetFilter": {
                "projects": [f"projects/{project_id}"],
                "calendarPeriod": "MONTH",
            },
            "amount": {"specifiedAmount": {"units": "1", "nanos": 0}},
            "thresholdRules": [
                {"thresholdPercent": 1.0, "spendBasis": "CURRENT_SPEND"}
            ],
            "notificationsRule": {"enableProjectLevelRecipients": True},
        },
    )
    print("    Created $1 monthly project alert.")
PY

echo "==> Setup complete."
