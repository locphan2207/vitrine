#!/usr/bin/env bash
# Plain-English verification of Vitrine's Google Cloud setup.
# Prints PASS / FAIL without ever printing project IDs, billing
# account IDs, bucket names, or keys.
#
# Required environment variables:
#   PROJECT_ID       Google Cloud project ID
#   BILLING_ACCOUNT  Cloud Billing account ID
#   BUCKET           Cloud Storage bucket name
#
# Optional environment variables:
#   REGION           Google Cloud region (default: us-central1)
#   SERVICE          Cloud Run service name (default: vitrine)
#   CURATOR_JOB      Cloud Run Job name (default: vitrine-curator)
#   SCHEDULER_JOB    Cloud Scheduler job name (default: vitrine-weekly-curate)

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

REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-vitrine}"
CURATOR_JOB="${CURATOR_JOB:-vitrine-curator}"
SCHEDULER_JOB="${SCHEDULER_JOB:-vitrine-weekly-curate}"

BILLING_FLAG=()
if [[ -n "${CLOUDSDK_AUTH_ACCESS_TOKEN:-}${CLOUDSDK_AUTH_ACCESS_TOKEN_FILE:-}" ]]; then
  BILLING_FLAG=("--billing-project=${PROJECT_ID}")
fi

PASSED=0
FAILED=0

pass() {
  PASSED=$((PASSED + 1))
  echo "PASS: $1"
}

fail() {
  FAILED=$((FAILED + 1))
  echo "FAIL: $1"
}

TMPDIR_WORK="$(mktemp -d)"
trap 'rm -rf "${TMPDIR_WORK}"' EXIT

# Fetch service, bucket, project number, and Cloud Build trigger list up front
# without exposing raw identifiers in output.
SERVICE_JSON="${TMPDIR_WORK}/service.json"
BUCKET_JSON="${TMPDIR_WORK}/bucket.json"
TRIGGERS_JSON="${TMPDIR_WORK}/triggers.json"

HAS_SERVICE=0
if gcloud run services describe "${SERVICE}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json" \
  --quiet >"${SERVICE_JSON}" 2>/dev/null; then
  HAS_SERVICE=1
fi

HAS_BUCKET=0
if gcloud storage buckets describe "gs://${BUCKET}" \
  --raw \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json" \
  --quiet >"${BUCKET_JSON}" 2>/dev/null; then
  HAS_BUCKET=1
fi

PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" \
  --format="value(projectNumber)" \
  --quiet 2>/dev/null || true)"

HAS_TRIGGERS_LIST=0
if gcloud builds triggers list \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --limit=20 \
  --format="json" \
  --quiet >"${TRIGGERS_JSON}" 2>/dev/null; then
  HAS_TRIGGERS_LIST=1
fi

# ---------------------------------------------------------------------------
# 1. Live website HTTP checks
# ---------------------------------------------------------------------------
echo "==> Checking live website..."
if [[ "${HAS_SERVICE}" -eq 0 ]]; then
  fail "Cloud Run service could not be described"
else
  SERVICE_URL="$(python3 - "${SERVICE_JSON}" <<'PY'
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)
print((data.get("status") or {}).get("url") or "")
PY
)"
  if [[ -z "${SERVICE_URL}" ]]; then
    fail "Cloud Run service has no public URL yet"
  else
    while IFS=$'\t' read -r status msg; do
      if [[ "${status}" == "PASS" ]]; then
        pass "${msg}"
      else
        fail "${msg}"
      fi
    done < <(SERVICE_URL="${SERVICE_URL}" python3 - <<'PY'
import json
import os
import urllib.error
import urllib.request

base = os.environ["SERVICE_URL"].rstrip("/")

def fetch(path):
    req = urllib.request.Request(f"{base}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        err.close()
        return err.code, body
    except Exception:
        return 0, ""

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

code, body = fetch("/")
if code == 200 and "Vitrine" in body and "Vitrine opens soon" in body:
    items_code, items_body = fetch("/items.json")
    if items_code == 404:
        emit(True, "Home page returns HTTP 200 ('Vitrine opens soon' state, no items.json yet)")
    elif items_code == 200:
        try:
            items = json.loads(items_body)
            if isinstance(items, list):
                if len(items) == 0:
                    emit(True, "Home page returns HTTP 200 ('Vitrine opens soon' state, empty items.json)")
                else:
                    emit(True, f"Home page returns HTTP 200 (open with {len(items)} stories in items.json)")
            else:
                emit(False, "Home page returns HTTP 200, but /items.json is not a JSON list")
        except Exception:
            emit(False, "Home page returns HTTP 200, but /items.json is not valid JSON")
    else:
        emit(False, f"Home page returns HTTP 200, but /items.json returned HTTP {items_code}")
else:
    emit(False, f"Home page / expected HTTP 200 with Vitrine HTML, got HTTP {code}")

code, body = fetch("/robots.txt")
emit(
    code == 200 and "Disallow: /img/" in body,
    f"/robots.txt returns HTTP 200 with 'Disallow: /img/' (got HTTP {code})",
)

code, body = fetch("/removed.json")
emit(
    code == 404 and "not found" in body.lower(),
    f"/removed.json returns HTTP 404 'not found' (got HTTP {code})",
)

code, body = fetch("/does-not-exist")
emit(
    code == 404 and "not found" in body.lower(),
    f"/does-not-exist returns HTTP 404 'not found' (got HTTP {code})",
)
PY
)
  fi
fi

# ---------------------------------------------------------------------------
# 2. Bucket privacy, settings, and empty folder objects
# ---------------------------------------------------------------------------
echo "==> Checking storage bucket privacy and settings..."
while IFS=$'\t' read -r status msg; do
  if [[ "${status}" == "PASS" ]]; then
    pass "${msg}"
  else
    fail "${msg}"
  fi
done < <(BUCKET="${BUCKET}" python3 - <<'PY'
import os
import urllib.error
import urllib.parse
import urllib.request

bucket = urllib.parse.quote(os.environ["BUCKET"], safe="")

def check_blocked(suffix, label):
    url = f"https://storage.googleapis.com/{bucket}{suffix}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            code = resp.status
            resp.read()
    except urllib.error.HTTPError as err:
        code = err.code
        err.close()
    except Exception:
        code = 0
    ok = code in (401, 403)
    print(f"{'PASS' if ok else 'FAIL'}\tPublic unauthenticated {label} is blocked (HTTP {code})")

check_blocked("/", "bucket listing")
check_blocked("/site/items.json", "site/items.json read")
PY
)

if [[ "${HAS_BUCKET}" -eq 0 ]]; then
  fail "Storage bucket could not be described"
else
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(REGION="${REGION}" python3 - "${BUCKET_JSON}" <<'PY'
import json
import os
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    b = json.load(fh)

region = os.environ["REGION"].lower()
loc = str(b.get("location") or "").lower()
iam_cfg = b.get("iamConfiguration") or {}
pap = str(iam_cfg.get("publicAccessPrevention") or "").lower()
ubla = bool((iam_cfg.get("uniformBucketLevelAccess") or {}).get("enabled"))
soft_secs = int((b.get("softDeletePolicy") or {}).get("retentionDurationSeconds") or 0)

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

emit(loc == region, f"Bucket is in {region} (found {loc or 'unknown'})")
emit(pap == "enforced", f"Bucket public access prevention is enforced (found {pap or 'unset'})")
emit(ubla, "Bucket uniform bucket-level access is enabled")
emit(soft_secs == 7776000, f"Bucket soft delete retention is 90 days (found {soft_secs}s)")
PY
)

  for folder in "site/" "site/img/"; do
    if gcloud storage objects describe "gs://${BUCKET}/${folder}" \
      --project="${PROJECT_ID}" \
      ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
      --format="value(name)" \
      --quiet >/dev/null 2>&1; then
      pass "Empty folder object '${folder}' exists in bucket"
    else
      fail "Empty folder object '${folder}' is missing from bucket"
    fi
  done
fi

# ---------------------------------------------------------------------------
# 3. Cloud Run service configuration
# ---------------------------------------------------------------------------
echo "==> Checking Cloud Run service configuration..."
if [[ "${HAS_SERVICE}" -eq 1 ]]; then
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" BUCKET="${BUCKET}" python3 - "${SERVICE_JSON}" <<'PY'
import json
import os
import re
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    svc = json.load(fh)

project_id = os.environ["PROJECT_ID"]
bucket = os.environ["BUCKET"]

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

meta_ann = (svc.get("metadata") or {}).get("annotations") or {}
tmpl = (svc.get("spec") or {}).get("template") or {}
tmpl_ann = (tmpl.get("metadata") or {}).get("annotations") or {}
tmpl_spec = tmpl.get("spec") or {}

max_scale_raw = tmpl_ann.get("autoscaling.knative.dev/maxScale")
try:
    max_scale = int(max_scale_raw)
except (TypeError, ValueError):
    max_scale = None
emit(
    max_scale is not None and 1 <= max_scale <= 2,
    f"Cloud Run max instances is at most 2 (found {max_scale_raw if max_scale_raw is not None else 'unset'})",
)

invoker_disabled = str(meta_ann.get("run.googleapis.com/invoker-iam-disabled") or "").lower()
emit(
    invoker_disabled == "true",
    "Cloud Run invoker IAM check is disabled for public access",
)

expected_sa = f"website@{project_id}.iam.gserviceaccount.com"
actual_sa = tmpl_spec.get("serviceAccountName") or ""
emit(
    actual_sa == expected_sa,
    "Cloud Run service runs as the website service account",
)

volumes = tmpl_spec.get("volumes") or []
containers = tmpl_spec.get("containers") or []
mounts = (containers[0].get("volumeMounts") or []) if containers else []

matched_vol = None
for vol in volumes:
    csi = vol.get("csi") or {}
    if csi.get("driver") == "gcsfuse.run.googleapis.com":
        matched_vol = vol
        break

if not matched_vol:
    emit(False, "Cloud Run service has no Cloud Storage volume mounted")
else:
    csi = matched_vol.get("csi") or {}
    attrs = csi.get("volumeAttributes") or {}
    readonly = bool(csi.get("readOnly"))
    bucket_ok = attrs.get("bucketName") == bucket
    opts_raw = str(attrs.get("mountOptions") or "")
    opts = {p.strip() for p in re.split(r"[,;]", opts_raw) if p.strip()}
    only_dir_ok = "only-dir=site" in opts
    implicit_off_ok = "implicit-dirs=false" in opts
    mount_ok = any(
        m.get("name") == matched_vol.get("name") and m.get("mountPath") == "/stories"
        for m in mounts
    )
    emit(bucket_ok and readonly and mount_ok, "Cloud Storage volume is mounted read-only at /stories")
    emit(only_dir_ok, "Cloud Storage volume mounts only the site/ folder (only-dir=site)")
    emit(implicit_off_ok, "Cloud Storage volume has implicit directories off (implicit-dirs=false)")
PY
)
fi

# ---------------------------------------------------------------------------
# 4. Billing controls ($5 Cloud Run spend cap and $1 monthly project alert)
# ---------------------------------------------------------------------------
echo "==> Checking billing spend cap and budget alert..."
if [[ -z "${PROJECT_NUMBER}" ]]; then
  fail "Could not read project number to verify billing budgets"
else
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" PROJECT_NUMBER="${PROJECT_NUMBER}" BILLING_ACCOUNT="${BILLING_ACCOUNT}" python3 - <<'PY'
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

project_id = os.environ["PROJECT_ID"]
project_number = os.environ["PROJECT_NUMBER"]
billing_account = os.environ["BILLING_ACCOUNT"]

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

try:
    token = subprocess.check_output(
        ["gcloud", "auth", "print-access-token", "--quiet"], text=True
    ).strip()
except Exception:
    emit(False, "Could not obtain access token for Cloud Billing Budget API")
    raise SystemExit(0)

base_url = (
    f"https://billingbudgets.googleapis.com/v1/billingAccounts/"
    f"{urllib.parse.quote(billing_account, safe='')}/budgets"
)
headers = {
    "Authorization": f"Bearer {token}",
    "X-Goog-User-Project": project_id,
}

budgets = []
page_token = None
try:
    while True:
        url = base_url
        if page_token:
            url = f"{base_url}?{urllib.parse.urlencode({'pageToken': page_token})}"
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        budgets.extend(data.get("budgets", []))
        page_token = data.get("nextPageToken")
        if not page_token:
            break
except urllib.error.HTTPError as err:
    code = err.code
    err.close()
    emit(False, f"Could not list billing budgets (HTTP {code})")
    raise SystemExit(0)
except Exception:
    emit(False, "Could not list billing budgets")
    raise SystemExit(0)

project_refs = {f"projects/{project_id}", f"projects/{project_number}"}

def for_project(b):
    projects = (b.get("budgetFilter") or {}).get("projects") or []
    return len(projects) == 1 and projects[0] in project_refs

cap = None
for b in budgets:
    bf = b.get("budgetFilter") or {}
    if (
        for_project(b)
        and "services/152E-C115-5142" in (bf.get("services") or [])
        and b.get("spendCap")
    ):
        cap = b
        break

if cap is None:
    emit(False, "Cloud Run $5 monthly spend cap was not found for this project")
else:
    units = str(((cap.get("amount") or {}).get("specifiedAmount") or {}).get("units") or "")
    period = (cap.get("budgetFilter") or {}).get("calendarPeriod") or ""
    state = (cap.get("spendCap") or {}).get("outputState") or "UNKNOWN"
    emit(
        units == "5" and period == "MONTH" and state == "CONFIGURED",
        f"Cloud Run $5 monthly spend cap exists (amount=${units or '?'}, period={period or '?'}, state={state})",
    )

alert = None
for b in budgets:
    bf = b.get("budgetFilter") or {}
    if for_project(b) and not b.get("spendCap") and not bf.get("services"):
        units = str(((b.get("amount") or {}).get("specifiedAmount") or {}).get("units") or "")
        if units == "1":
            alert = b
            break

if alert is None:
    emit(False, "$1 monthly project budget alert was not found for this project")
else:
    period = (alert.get("budgetFilter") or {}).get("calendarPeriod") or ""
    emit(
        period == "MONTH",
        f"$1 monthly project budget alert exists (period={period or '?'})",
    )
PY
)
fi

# ---------------------------------------------------------------------------
# 5. Reviewer service account: no static keys and keyless storage test
# ---------------------------------------------------------------------------
echo "==> Checking reviewer service account (keyless impersonation)..."
REVIEWER_KEYS_JSON="${TMPDIR_WORK}/reviewer-keys.json"
if gcloud iam service-accounts keys list \
  --iam-account="reviewer@${PROJECT_ID}.iam.gserviceaccount.com" \
  --managed-by=user \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --limit=10 \
  --format="json" \
  --quiet >"${REVIEWER_KEYS_JSON}" 2>/dev/null; then
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(python3 - "${REVIEWER_KEYS_JSON}" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    keys = json.load(fh)

if not isinstance(keys, list):
    print("FAIL\tUnexpected response when listing reviewer service account keys")
elif len(keys) == 0:
    print("PASS\tReviewer service account has no static keys")
else:
    print(
        f"FAIL\tReviewer service account has {len(keys)} user-managed static key(s); expected 0"
    )
PY
)
else
  fail "Could not list reviewer service account keys"
fi

while IFS=$'\t' read -r status msg; do
  if [[ "${status}" == "PASS" ]]; then
    pass "${msg}"
  else
    fail "${msg}"
  fi
done < <(PROJECT_ID="${PROJECT_ID}" BUCKET="${BUCKET}" python3 - <<'PY'
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

project_id = os.environ["PROJECT_ID"]
bucket = os.environ["BUCKET"]
test_object = "_reviewer-check.txt"

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

try:
    caller_token = subprocess.check_output(
        ["gcloud", "auth", "print-access-token", "--quiet"], text=True
    ).strip()
except Exception:
    emit(False, "Could not obtain gcloud access token for reviewer impersonation")
    raise SystemExit(0)

if not caller_token:
    emit(False, "gcloud returned an empty access token for reviewer impersonation")
    raise SystemExit(0)

sa = f"reviewer@{project_id}.iam.gserviceaccount.com"
iam_url = (
    "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
    f"{urllib.parse.quote(sa, safe='')}:generateAccessToken"
)
iam_body = json.dumps(
    {
        "scope": ["https://www.googleapis.com/auth/devstorage.read_write"],
        "lifetime": "300s",
    }
).encode("utf-8")
iam_req = urllib.request.Request(
    iam_url,
    data=iam_body,
    headers={
        "Authorization": f"Bearer {caller_token}",
        "Content-Type": "application/json",
        "X-Goog-User-Project": project_id,
    },
    method="POST",
)
try:
    with urllib.request.urlopen(iam_req, timeout=30) as resp:
        token = json.loads(resp.read())["accessToken"]
    emit(True, "Obtained short-lived access token by impersonating reviewer")
except urllib.error.HTTPError as err:
    code = err.code
    err.close()
    emit(False, f"Could not impersonate reviewer service account (HTTP {code})")
    raise SystemExit(0)
except Exception:
    emit(False, "Could not impersonate reviewer service account")
    raise SystemExit(0)

q_bucket = urllib.parse.quote(bucket, safe="")
q_obj = urllib.parse.quote(test_object, safe="")

def gcs_call(method, path, query=None, data=None, content_type=None):
    url = f"https://storage.googleapis.com{path}"
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"
    headers = {"Authorization": f"Bearer {token}"}
    if content_type:
        headers["Content-Type"] = content_type
    if method == "POST" and data is None:
        data = b""
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        raw = err.read()
        err.close()
        return err.code, raw

live_gen = None
try:
    # 1. Write a new object outside site/
    code, raw = gcs_call(
        "POST",
        f"/upload/storage/v1/b/{q_bucket}/o",
        {"uploadType": "media", "name": test_object, "ifGenerationMatch": "0"},
        data=b"first version\n",
        content_type="text/plain",
    )
    if code == 200:
        gen1 = str(json.loads(raw)["generation"])
        live_gen = gen1
        emit(True, "Reviewer can write a new object outside site/")
    else:
        emit(False, f"Reviewer could not write test object (HTTP {code})")
        raise RuntimeError("stop")

    # 2. Overwrite it with ifGenerationMatch
    code, raw = gcs_call(
        "POST",
        f"/upload/storage/v1/b/{q_bucket}/o",
        {"uploadType": "media", "name": test_object, "ifGenerationMatch": gen1},
        data=b"second version\n",
        content_type="text/plain",
    )
    if code == 200:
        gen2 = str(json.loads(raw)["generation"])
        live_gen = gen2
        emit(True, "Reviewer can overwrite an object with generation check")
    else:
        emit(False, f"Reviewer could not overwrite test object (HTTP {code})")
        raise RuntimeError("stop")

    # 3. Delete it with ifGenerationMatch
    code, _ = gcs_call(
        "DELETE",
        f"/storage/v1/b/{q_bucket}/o/{q_obj}",
        {"ifGenerationMatch": gen2},
    )
    if code in (200, 204):
        live_gen = None
        emit(True, "Reviewer can delete an object with generation check")
    else:
        emit(False, f"Reviewer could not delete test object (HTTP {code})")
        raise RuntimeError("stop")

    # 4. List soft-deleted versions
    code, raw = gcs_call(
        "GET",
        f"/storage/v1/b/{q_bucket}/o",
        {"prefix": test_object, "softDeleted": "true"},
    )
    deleted_gens = (
        {str(item.get("generation")) for item in json.loads(raw).get("items", [])}
        if code == 200
        else set()
    )
    if code == 200 and gen2 in deleted_gens:
        emit(True, "Reviewer can list soft-deleted versions")
    else:
        emit(False, f"Reviewer could not find soft-deleted version (HTTP {code})")
        raise RuntimeError("stop")

    # 5. Restore deleted version and verify its contents
    code, raw = gcs_call(
        "POST",
        f"/storage/v1/b/{q_bucket}/o/{q_obj}/restore",
        {"generation": gen2, "ifGenerationMatch": "0"},
    )
    if code == 200:
        gen3 = str(json.loads(raw)["generation"])
        live_gen = gen3
        rc, rbody = gcs_call(
            "GET", f"/storage/v1/b/{q_bucket}/o/{q_obj}", {"alt": "media"}
        )
        emit(
            rc == 200 and rbody == b"second version\n",
            "Reviewer can restore a soft-deleted version with intact content",
        )
    else:
        emit(False, f"Reviewer could not restore soft-deleted version (HTTP {code})")
        raise RuntimeError("stop")

    # 6. Delete restored copy to leave bucket clean
    code, _ = gcs_call(
        "DELETE",
        f"/storage/v1/b/{q_bucket}/o/{q_obj}",
        {"ifGenerationMatch": gen3},
    )
    if code in (200, 204):
        live_gen = None
        emit(True, "Cleaned up temporary test object")
    else:
        emit(False, f"Could not clean up temporary test object (HTTP {code})")
except RuntimeError:
    pass
finally:
    if live_gen is not None:
        gcs_call(
            "DELETE",
            f"/storage/v1/b/{q_bucket}/o/{q_obj}",
            {"ifGenerationMatch": live_gen},
        )

# 7. Verify reviewer CANNOT change bucket settings (must get HTTP 403)
code, _ = gcs_call(
    "PATCH",
    f"/storage/v1/b/{q_bucket}",
    data=json.dumps({"softDeletePolicy": {"retentionDurationSeconds": "604800"}}).encode("utf-8"),
    content_type="application/json",
)
emit(
    code == 403,
    f"Reviewer is refused from changing bucket settings (HTTP {code})",
)
PY
)

# ---------------------------------------------------------------------------
# 6. Controlled deploys only (no automatic Cloud Build triggers)
# ---------------------------------------------------------------------------
echo "==> Checking that no automatic Cloud Build triggers exist..."
if [[ "${HAS_TRIGGERS_LIST}" -eq 0 ]]; then
  fail "Could not list Cloud Build triggers in ${REGION}"
else
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(REGION="${REGION}" python3 - "${TRIGGERS_JSON}" <<'PY'
import json
import os
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    triggers = json.load(fh)

region = os.environ["REGION"]
if not isinstance(triggers, list):
    print(f"FAIL\tUnexpected Cloud Build triggers response in {region}")
elif len(triggers) == 0:
    print(f"PASS\tNo automatic Cloud Build triggers exist in {region} (controlled deploys only)")
else:
    print(
        f"FAIL\tFound {len(triggers)} automatic Cloud Build trigger(s) in {region}; "
        "expected none for controlled deploys"
    )
PY
)
fi

# ---------------------------------------------------------------------------
# 7. Autonomous weekly curator Cloud Run Job and Cloud Scheduler
# ---------------------------------------------------------------------------
echo "==> Checking weekly curator Cloud Run Job and Cloud Scheduler..."
CURATOR_JSON="${TMPDIR_WORK}/curator-job.json"
SCHEDULER_JSON="${TMPDIR_WORK}/scheduler-job.json"

if gcloud run jobs describe "${CURATOR_JOB}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json" \
  --quiet >"${CURATOR_JSON}" 2>/dev/null; then
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" BUCKET="${BUCKET}" python3 - "${CURATOR_JSON}" <<'PY'
import json, os, sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    job = json.load(fh)

project_id = os.environ["PROJECT_ID"]
bucket = os.environ["BUCKET"]
tpl = (job.get("spec") or {}).get("template") or {}
pod = ((tpl.get("spec") or {}).get("template") or {}).get("spec") or {}
sa = pod.get("serviceAccountName") or ""
containers = pod.get("containers") or []
env = {e.get("name"): e.get("value") for c in containers for e in (c.get("env") or [])}

expected_sa = f"reviewer@{project_id}.iam.gserviceaccount.com"
if sa == expected_sa:
    print("PASS\tCurator Cloud Run Job runs as the reviewer service account")
else:
    print("FAIL\tCurator Cloud Run Job does not run as the reviewer service account")

if env.get("LIVE_BUCKET") == bucket and env.get("PROJECT_ID") == project_id:
    print("PASS\tCurator Cloud Run Job has LIVE_BUCKET and PROJECT_ID configured")
else:
    print("FAIL\tCurator Cloud Run Job is missing expected LIVE_BUCKET or PROJECT_ID env vars")
PY
)
else
  fail "Curator Cloud Run Job could not be described"
fi

if gcloud scheduler jobs describe "${SCHEDULER_JOB}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json" \
  --quiet >"${SCHEDULER_JSON}" 2>/dev/null; then
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" REGION="${REGION}" CURATOR_JOB="${CURATOR_JOB}" python3 - "${SCHEDULER_JSON}" <<'PY'
import json, os, sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    sched = json.load(fh)

project_id = os.environ["PROJECT_ID"]
region = os.environ["REGION"]
curator_job = os.environ["CURATOR_JOB"]
state = sched.get("state") or ""
http_target = sched.get("httpTarget") or {}
uri = http_target.get("uri") or ""
sa = (http_target.get("oauthToken") or {}).get("serviceAccountEmail") or ""

expected_uri = f"https://run.googleapis.com/v2/projects/{project_id}/locations/{region}/jobs/{curator_job}:run"
expected_sa = f"scheduler@{project_id}.iam.gserviceaccount.com"

if state == "ENABLED":
    print("PASS\tWeekly Cloud Scheduler job is enabled")
else:
    print(f"FAIL\tWeekly Cloud Scheduler job state is {state or 'unknown'}, expected ENABLED")

if uri == expected_uri and sa == expected_sa:
    print("PASS\tWeekly Cloud Scheduler job targets the curator Cloud Run Job as scheduler SA")
else:
    print("FAIL\tWeekly Cloud Scheduler job URI or OAuth service account does not match curator job")
PY
)
else
  fail "Weekly Cloud Scheduler job could not be described"
fi

echo ""
echo "Summary: ${PASSED} passed, ${FAILED} failed."
if [[ "${FAILED}" -gt 0 ]]; then
  exit 1
fi
