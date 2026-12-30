"""Reads and writes files in Google Cloud Storage. Used by collect.py and the review tool.

Every write names the version it may replace, so nothing is overwritten by accident and every request is
safe to send again. A version's number is called its generation; 0 means "there must be no file yet".

It holds no static key. Against real Google Cloud Storage (when STORAGE_ENDPOINT is unset), it obtains a
short-lived OAuth Bearer token directly from the Cloud Run metadata server when running inside Cloud Run
(CLOUD_RUN_JOB or K_SERVICE set), or through keyless Google Cloud service-account impersonation via the IAM
Credentials API using the active gcloud session (target: REVIEWER_SA, or reviewer@$PROJECT_ID.iam.gserviceaccount.com
when PROJECT_ID is set), falling back to gcloud's own access token or STORAGE_ACCESS_TOKEN if explicitly set.
The standard HTTPS_PROXY and SSL_CERT_FILE settings apply.
STORAGE_ENDPOINT points it at a stand-in for tests without touching gcloud or Google.
"""
import base64, datetime, hashlib, http.client, json, os, subprocess, threading, time, urllib.error, urllib.request
from typing import NamedTuple
from urllib.parse import quote, urlencode

TRIES = 4
TOKEN_LIFETIME = 900
TOKEN_SCOPE = 'https://www.googleapis.com/auth/devstorage.read_write'
_TOKEN_CACHE = None  # (cache_key, token, expires_at)
_TOKEN_LOCK = threading.Lock()


class StorageError(Exception):
    retried = False  # an earlier try of the same request may have worked without us hearing back

class NotFound(StorageError): "There is no such file, or no such bucket."
class Changed(StorageError): "The file isn't the version we expected: someone changed it, or it already exists."
class NotAllowed(StorageError): "This identity may not do that."


class File(NamedTuple):
    name: str
    generation: int
    size: int
    md5: str
    deleted: str = None  # when it was deleted or overwritten; only from list_deleted()


def list_files(bucket, prefix=''):
    """Every file whose name starts with prefix."""
    return _list(bucket, prefix)

def read(bucket, name):
    """The file's bytes and its generation."""
    data, headers = _call('GET', _object(bucket, name), {'alt': 'media'}, f'read {bucket}/{name}')
    return data, int(headers['x-goog-generation'])

def create(bucket, name, data, kind='application/octet-stream'):
    """Save a new file. Changed if there is one already."""
    return replace(bucket, name, data, 0, kind)

def replace(bucket, name, data, generation, kind='application/octet-stream'):
    """Save over the version that was read. Changed if it is no longer that version."""
    return _write(bucket, name, lambda: _md5(data), 'POST', f'/upload/storage/v1/b/{quote(bucket, safe="")}/o',
                  {'uploadType': 'media', 'name': name, 'ifGenerationMatch': generation}, f'write {bucket}/{name}', data, kind)

def copy(bucket, name, to_bucket, to_name, over=0):
    """Copy to a new file, or over the generation given."""
    return _write(to_bucket, to_name, lambda: _info(bucket, name).md5, 'POST', _object(bucket, name) + '/copyTo' + _object(to_bucket, to_name, ''),
                  {'ifGenerationMatch': over}, f'copy {bucket}/{name} to {to_bucket}/{to_name}')

def delete(bucket, name, generation):
    """Delete the version that was read. Changed if it is no longer that version."""
    try: _call('DELETE', _object(bucket, name), {'ifGenerationMatch': generation}, f'delete {bucket}/{name}')
    except NotFound as e:
        if not e.retried: raise

def list_deleted(bucket, prefix=''):
    """Every deleted or overwritten version that can still be restored."""
    return _list(bucket, prefix, softDeleted='true')

def restore(bucket, name, generation, over=0):
    """Bring back a version from list_deleted(). If there is a file now, give its generation as over."""
    return _write(bucket, name, lambda: _info(bucket, name, softDeleted='true', generation=generation).md5, 'POST', _object(bucket, name) + '/restore',
                  {'generation': generation, 'ifGenerationMatch': over}, f'restore {bucket}/{name}')


def _object(bucket, name, start='/storage/v1'): return f'{start}/b/{quote(bucket, safe="")}/o/{quote(name, safe="")}'
def _md5(data): return base64.b64encode(hashlib.md5(data).digest()).decode()
def _file(x): return File(x['name'], int(x['generation']), int(x['size']), x.get('md5Hash', ''), x.get('softDeleteTime'))

def _info(bucket, name, **query):
    return _file(json.loads(_call('GET', _object(bucket, name), query, f'look up {bucket}/{name}')[0]))

def _list(bucket, prefix, **query):
    found, page = [], {}
    while True:
        out = json.loads(_call('GET', f'/storage/v1/b/{quote(bucket, safe="")}/o', {'prefix': prefix, 'maxResults': 1000, **query, **page}, f'list {bucket}/{prefix}')[0])
        found += map(_file, out.get('items', []))
        if not out.get('nextPageToken'): return found
        page = {'pageToken': out['nextPageToken']}

def _write(bucket, name, md5, *request):
    """If a try landed but its answer got lost, the next one is refused because the file is there. That's a success."""
    try: return _file(json.loads(_call(*request)[0]))
    except Changed as e:
        if e.retried:
            try: now = _info(bucket, name)
            except NotFound: raise e
            if now.md5 and now.md5 == md5(): return now
        raise

def _project_from_sa(sa):
    _, _, domain = sa.partition('@')
    suffix = '.iam.gserviceaccount.com'
    return domain[:-len(suffix)] if domain.endswith(suffix) else ''

def _gcloud_token():
    try: token = subprocess.check_output(['gcloud', 'auth', 'print-access-token', '--quiet'], text=True).strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise StorageError(f"couldn't get gcloud access token: {e}") from None
    if not token: raise StorageError("couldn't get gcloud access token: empty response")
    return token

def _metadata_token():
    """Short-lived token for the attached Cloud Run service account, with no static key or gcloud CLI."""
    host = os.environ.get('GCE_METADATA_HOST', '').strip() or 'metadata.google.internal'
    url = f'http://{host}/computeMetadata/v1/instance/service-accounts/default/token'
    req = urllib.request.Request(url, headers={'Metadata-Flavor': 'Google'})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        e.close()
        err = NotAllowed if e.code in (401, 403) else StorageError
        raise err(f"couldn't get Cloud Run metadata token: {e.code} {e.reason}") from None
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise StorageError(f"couldn't get Cloud Run metadata token: {getattr(e, 'reason', e) or type(e).__name__}") from None
    token = out.get('access_token')
    if not token: raise StorageError("couldn't get Cloud Run metadata token: missing access_token")
    try: lifetime = max(int(out.get('expires_in', 300)), 60)
    except (TypeError, ValueError): lifetime = 300
    return token, time.time() + lifetime

def _impersonate(sa, project, scope=TOKEN_SCOPE):
    base = _gcloud_token()
    url = f'https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{quote(sa, safe="")}:generateAccessToken'
    body = json.dumps({'scope': [scope], 'lifetime': f'{TOKEN_LIFETIME}s'}).encode()
    headers = {'Authorization': f'Bearer {base}', 'Content-Type': 'application/json'}
    if project: headers['X-Goog-User-Project'] = project
    req = urllib.request.Request(url, body, headers, method='POST')
    try:
        with urllib.request.build_opener().open(req, timeout=30) as r: out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        e.close()
        err = NotAllowed if e.code in (401, 403) else StorageError
        raise err(f"couldn't impersonate {sa}: {e.code} {e.reason}") from None
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise StorageError(f"couldn't impersonate {sa}: {getattr(e, 'reason', e) or type(e).__name__}") from None
    token = out.get('accessToken')
    if not token: raise StorageError(f"couldn't impersonate {sa}: missing accessToken")
    expires = time.time() + TOKEN_LIFETIME
    if out.get('expireTime'):
        try: expires = datetime.datetime.fromisoformat(out['expireTime'].replace('Z', '+00:00')).timestamp()
        except ValueError: pass
    return token, expires

def access_token(scope=TOKEN_SCOPE):
    global _TOKEN_CACHE
    explicit = os.environ.get('STORAGE_ACCESS_TOKEN', '').strip()
    if explicit: return explicit
    in_cloud_run = bool(os.environ.get('CLOUD_RUN_JOB') or os.environ.get('K_SERVICE'))
    project = os.environ.get('PROJECT_ID', '').strip()
    sa = os.environ.get('REVIEWER_SA', '').strip() or (f'reviewer@{project}.iam.gserviceaccount.com' if project else '')
    if sa and not project: project = _project_from_sa(sa)
    key = ('metadata',) if in_cloud_run else ('local', sa, project, scope)
    now = time.time()
    with _TOKEN_LOCK:
        if _TOKEN_CACHE and _TOKEN_CACHE[0] == key and now < _TOKEN_CACHE[2] - 60: return _TOKEN_CACHE[1]
        if in_cloud_run: token, expires = _metadata_token()
        elif sa: token, expires = _impersonate(sa, project, scope)
        else: token, expires = _gcloud_token(), now + 300
        _TOKEN_CACHE = (key, token, expires)
        return token

def _access_token():
    return access_token(TOKEN_SCOPE)

def _call(method, path, query, doing, data=None, kind=None):
    endpoint = os.environ.get('STORAGE_ENDPOINT')
    url = (endpoint or 'https://storage.googleapis.com') + path + '?' + urlencode(query)
    headers = {'Content-Type': kind} if kind else {}
    if method == 'POST' and data is None: data, headers = b'', {'Content-Type': 'application/json'}  # or urllib calls it a form
    if not endpoint: headers['Authorization'] = f'Bearer {_access_token()}'
    for i in range(TRIES):
        if i: time.sleep(2 ** (i - 1))
        try:  # a new opener each time, so the proxy settings are read again
            with urllib.request.build_opener().open(urllib.request.Request(url, data, headers, method=method), timeout=60) as r: return r.read(), r.headers
        except urllib.error.HTTPError as e:
            e.close(); why = f'{e.code} {e.reason}'
            if e.code not in (408, 429) and e.code < 500:
                error = {401: NotAllowed, 403: NotAllowed, 404: NotFound, 412: Changed}.get(e.code, StorageError)(f"couldn't {doing}: {why}")
                error.retried = i > 0
                raise error from None
        except (OSError, http.client.HTTPException) as e: why = str(getattr(e, 'reason', e)) or type(e).__name__
    raise StorageError(f"couldn't {doing} after {TRIES} tries: {why}")
