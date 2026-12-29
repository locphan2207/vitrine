#!/usr/bin/env bash
# Plain-English verification of Vitrine's Google Cloud setup.
# Prints PASS / FAIL / SKIP without ever printing project IDs, billing
# account IDs, bucket names, or keys.
#
# Required environment variables:
#   PROJECT_ID       Google Cloud project ID
#   BILLING_ACCOUNT  Cloud Billing account ID
#   BUCKET           Cloud Storage bucket name
#
# Optional environment variables:
#   REGION             Google Cloud region (default: us-central1)
#   SERVICE            Cloud Run service name (default: vitrine)
#   TRIGGER            Cloud Build trigger name (default: vitrine-deploy)
#   REVIEWER_KEY_FILE  Path to a reviewer JSON key file to test storage rights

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
TRIGGER="${TRIGGER:-vitrine-deploy}"
REVIEWER_KEY_FILE="${REVIEWER_KEY_FILE:-}"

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

skip() {
  echo "SKIP: $1"
}

TMPDIR_WORK="$(mktemp -d)"
trap 'rm -rf "${TMPDIR_WORK}"' EXIT

# Fetch service, bucket, project number, and optional trigger metadata up front
# without exposing raw identifiers in output.
SERVICE_JSON="${TMPDIR_WORK}/service.json"
BUCKET_JSON="${TMPDIR_WORK}/bucket.json"
TRIGGER_JSON="${TMPDIR_WORK}/trigger.json"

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

HAS_TRIGGER=0
if gcloud builds triggers describe "${TRIGGER}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  ${BILLING_FLAG[@]+"${BILLING_FLAG[@]}"} \
  --format="json" \
  --quiet >"${TRIGGER_JSON}" 2>/dev/null; then
  HAS_TRIGGER=1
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
# 5. Optional reviewer key live storage permissions test
# ---------------------------------------------------------------------------
echo "==> Checking reviewer service account key..."
if [[ -z "${REVIEWER_KEY_FILE}" ]]; then
  skip "REVIEWER_KEY_FILE not set; skipping reviewer key test"
elif [[ ! -r "${REVIEWER_KEY_FILE}" ]]; then
  fail "REVIEWER_KEY_FILE does not exist or is not readable"
else
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" BUCKET="${BUCKET}" REVIEWER_KEY_FILE="${REVIEWER_KEY_FILE}" python3 - <<'PY'
import base64
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

project_id = os.environ["PROJECT_ID"]
bucket = os.environ["BUCKET"]
key_file = os.environ["REVIEWER_KEY_FILE"]
test_object = "_reviewer-check.txt"

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

try:
    with open(key_file, "r", encoding="utf-8") as fh:
        key_data = json.load(fh)
    client_email = key_data["client_email"]
    private_key = key_data["private_key"]
    token_uri = key_data.get("token_uri") or "https://oauth2.googleapis.com/token"
except Exception:
    emit(False, "Could not parse reviewer key JSON file")
    raise SystemExit(0)

expected_email = f"reviewer@{project_id}.iam.gserviceaccount.com"
emit(
    client_email == expected_email,
    "Key file belongs to the reviewer service account",
)

# Sign RS256 JWT with openssl so no third-party Python packages are needed.
now = int(time.time())
header = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
claim = b64url(
    json.dumps(
        {
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/cloud-platform",
            "aud": token_uri,
            "iat": now,
            "exp": now + 300,
        },
        separators=(",", ":"),
    ).encode()
)
signing_input = f"{header}.{claim}".encode("ascii")

try:
    with tempfile.TemporaryDirectory() as tmpdir:
        pem_path = os.path.join(tmpdir, "key.pem")
        fd = os.open(pem_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, private_key.encode("utf-8"))
        finally:
            os.close(fd)
        sig = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", pem_path],
            input=signing_input,
        )
    assertion = f"{header}.{claim}.{b64url(sig)}"
    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        token_uri,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        token = json.loads(resp.read())["access_token"]
except Exception:
    emit(False, "Could not obtain OAuth access token from reviewer key")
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
fi

# ---------------------------------------------------------------------------
# 6. Cloud Build trigger (if present)
# ---------------------------------------------------------------------------
echo "==> Checking Cloud Build trigger..."
if [[ "${HAS_TRIGGER}" -eq 0 ]]; then
  skip "Cloud Build trigger is not created yet"
else
  while IFS=$'\t' read -r status msg; do
    if [[ "${status}" == "PASS" ]]; then
      pass "${msg}"
    else
      fail "${msg}"
    fi
  done < <(PROJECT_ID="${PROJECT_ID}" python3 - "${TRIGGER_JSON}" <<'PY'
import json
import os
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    trig = json.load(fh)

project_id = os.environ["PROJECT_ID"]

def emit(ok, msg):
    print(f"{'PASS' if ok else 'FAIL'}\t{msg}")

event_cfg = trig.get("repositoryEventConfig") or trig.get("github") or {}
push_branch = ((event_cfg.get("push") or {}).get("branch")) or ""
has_pr = bool(event_cfg.get("pullRequest"))

emit(
    push_branch == "^main$" and not has_pr,
    f"Trigger runs only on push to main and never on pull requests (branch={push_branch or 'unset'}, pr={has_pr})",
)

filename = trig.get("filename") or ""
emit(
    filename == "cloudbuild.yaml",
    f"Trigger uses cloudbuild.yaml (found {filename or 'unset'})",
)

ignored = trig.get("ignoredFiles") or []
ignores_docs = any("docs" in g or ".md" in g for g in ignored)
emit(
    ignores_docs,
    "Trigger ignores document-only changes",
)

expected_sa = f"projects/{project_id}/serviceAccounts/builder@{project_id}.iam.gserviceaccount.com"
actual_sa = trig.get("serviceAccount") or ""
emit(
    actual_sa == expected_sa,
    "Trigger runs as the builder service account",
)
PY
)
fi

echo ""
echo "Summary: ${PASSED} passed, ${FAILED} failed."
if [[ "${FAILED}" -gt 0 ]]; then
  exit 1
fi
