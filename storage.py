"""Reads and writes files in Google Cloud Storage. Used by the collecting job and the review tool.

Every write names the version it may replace, so nothing is overwritten by accident and every request is
safe to send again. A version's number is called its generation; 0 means "there must be no file yet".

Signing in: on Cloud Run it uses the service's own identity. Anywhere else it sends no credential, because a
Claude session's network adds it on the way out. The standard HTTPS_PROXY and SSL_CERT_FILE settings apply.
STORAGE_ENDPOINT points it at a stand-in for tests.
"""
import base64, hashlib, http.client, json, os, time, urllib.error, urllib.request
from typing import NamedTuple
from urllib.parse import quote, urlencode

TRIES = 4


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
    except (Changed, NotAllowed) as e:
        if e.retried:
            try: now = _info(bucket, name)
            except NotFound: raise e
            if now.md5 and now.md5 == md5(): return now
        raise

def _call(method, path, query, doing, data=None, kind=None):
    url = (os.environ.get('STORAGE_ENDPOINT') or 'https://storage.googleapis.com') + path + '?' + urlencode(query)
    headers = {**_sign_in(), **({'Content-Type': kind} if kind else {})}
    if method == 'POST' and data is None: data, headers['Content-Type'] = b'', 'application/json'  # or urllib calls it a form
    return _send(urllib.request.build_opener(), url, headers, doing, method, data)

def _send(opener, url, headers, doing, method='GET', data=None):
    retried = False
    for i in range(TRIES):
        if i: time.sleep(2 ** (i - 1))
        try:
            with opener.open(urllib.request.Request(url, data, headers, method=method), timeout=60) as r: return r.read(), r.headers
        except urllib.error.HTTPError as e:
            e.close(); why = f'{e.code} {e.reason}'
            if e.code not in (408, 429) and e.code < 500:
                error = {401: NotAllowed, 403: NotAllowed, 404: NotFound, 412: Changed}.get(e.code, StorageError)(f"couldn't {doing}: {why}")
                error.retried = retried
                raise error from None
        except (OSError, http.client.HTTPException) as e: why = str(getattr(e, 'reason', e)) or type(e).__name__
        retried = True
    raise StorageError(f"couldn't {doing} after {TRIES} tries: {why}")

_token = {}

def _sign_in():
    if not (os.environ.get('CLOUD_RUN_JOB') or os.environ.get('K_SERVICE')): return {}
    if _token.get('until', 0) < time.time():
        host = os.environ.get('GCE_METADATA_HOST') or 'metadata.google.internal'
        out = json.loads(_send(urllib.request.build_opener(urllib.request.ProxyHandler({})),  # never through a proxy
                               f'http://{host}/computeMetadata/v1/instance/service-accounts/default/token', {'Metadata-Flavor': 'Google'}, 'sign in')[0])
        _token.update(value=out['access_token'], until=time.time() + out['expires_in'] - 120)
    return {'Authorization': 'Bearer ' + _token['value']}
