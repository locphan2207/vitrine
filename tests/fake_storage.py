"""A stand-in for Google Cloud Storage, for tests. It keeps everything in memory and never touches Google.

    with FakeStorage() as fake:
        fake.add_bucket('live', collector='viewer', reviewer='user')
        fake.put('live', 'site/items.json', b'[]')
        os.environ['STORAGE_ENDPOINT'] = fake.url('collector')   # who the requests come from

It copies the parts of the real JSON API that storage.py uses: generations, preconditions, soft delete and
restore, long lists in pages, and a "not allowed" for anything the caller's role doesn't include.
`fail()` forces errors, `log` holds every request, and `metadata_host` plays Cloud Run's sign-in server.
"""
import base64, hashlib, json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

# The object permissions in Google's predefined roles. None of them can read a bucket's own details.
ROLES = {'viewer': {'get', 'list'}, 'creator': {'create'}, 'user': {'get', 'list', 'create', 'delete', 'restore'}}
TOKEN = 'made-up-token-that-must-never-be-printed'


class Refused(Exception):
    def __init__(self, status, why): self.status, self.why = status, why


class FakeStorage:
    def __init__(self, page_size=1000):
        self.page_size = page_size
        self.live, self.deleted, self.roles = {}, {}, {}
        self.log, self.auth, self.failures = [], [], []
        self.generation = 1000
        self.lock = threading.RLock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self): fake.handle(self)
            do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = handle_any
            def log_message(self, *a): pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.metadata_host = f'127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)

    def __enter__(self): self.thread.start(); return self
    def __exit__(self, *a): self.server.shutdown(); self.server.server_close()

    # What a test uses

    def url(self, identity): return f'http://{self.metadata_host}/as/{identity}'

    def add_bucket(self, bucket, **roles):
        """add_bucket('waiting', collector='viewer creator') gives the collector both roles there."""
        self.live[bucket], self.deleted[bucket] = {}, []
        self.roles[bucket] = {who: set().union(*(ROLES[r] for r in names.split())) for who, names in roles.items()}

    def put(self, bucket, name, data, kind='application/octet-stream'):
        """Save a file as someone else would, without a role or a line in the log. Returns its generation."""
        with self.lock:
            if name in self.live[bucket]: self.bury(bucket, name)
            self.generation += 1
            self.live[bucket][name] = {
                'name': name, 'bucket': bucket, 'generation': str(self.generation), 'size': str(len(data)), 'contentType': kind,
                'md5Hash': base64.b64encode(hashlib.md5(data).digest()).decode(), 'data': data}
            return self.generation

    def get(self, bucket, name): return self.live[bucket][name]['data']
    def names(self, bucket): return sorted(self.live[bucket])
    def files(self, bucket): return {n: (f['generation'], f['data']) for n, f in self.live[bucket].items()}

    def fail(self, op, name='', status=503, times=1, after=False):
        """Make the next `times` requests of this kind fail, for names containing `name`. Kinds: get, read, list,
        create, copy, delete, restore. status=0 drops the connection. after=True does the work first, so the
        caller can't tell that it landed."""
        self.failures.append(dict(op=op, name=name, status=status, times=times, after=after))

    # The server

    def handle(self, h):
        body = h.rfile.read(int(h.headers.get('Content-Length') or 0))
        url = urlsplit(h.path)
        if url.path.startswith('/computeMetadata/'):
            if h.headers.get('Metadata-Flavor') != 'Google': return self.answer(h, 403, {})
            return self.answer(h, 200, {'access_token': TOKEN, 'expires_in': 3600, 'token_type': 'Bearer'})
        q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        _, _, who, *path = url.path.split('/')
        path = [unquote(p) for p in path]
        with self.lock:
            self.auth.append(h.headers.get('Authorization'))
            op, bucket, name, run = self.route(h.command, path, q, body, h.headers)
            forced = next((f for f in self.failures if f['times'] and f['op'] == op and f['name'] in name), None)
            try:
                if forced:
                    forced['times'] -= 1
                    if forced['after']: run(who)
                    status, out = forced['status'], {'error': {'message': 'forced by the test'}}
                else: status, out = 200, run(who)
            except Refused as e: status, out = e.status, {'error': {'message': e.why}}
            self.log.append((who, op, bucket, name, status))
        if not status: return h.connection.close()
        self.answer(h, status, out)

    def answer(self, h, status, out):
        headers = {}
        if isinstance(out, tuple): out, headers = out
        data = out if isinstance(out, bytes) else json.dumps(out).encode()
        h.send_response(status)
        for k, v in {'Content-Length': str(len(data)), **headers}.items(): h.send_header(k, v)
        h.end_headers(); h.wfile.write(data)

    def route(self, method, path, q, body, headers):
        """The kind of request, its bucket and file, and what does it."""
        if path[:4] == ['upload', 'storage', 'v1', 'b'] and method == 'POST' and q.get('uploadType') == 'media':
            b, n = path[4], q['name']
            return 'create', b, n, lambda who: self.save(who, b, n, body, q, headers.get('Content-Type'))
        if path[:3] == ['storage', 'v1', 'b'] and len(path) > 3:
            b, rest = path[3], path[5:]
            if len(path) == 4: return 'bucket', b, '', lambda who: self.need(who, b, 'bucket details')
            if method == 'GET' and not rest: return 'list', b, q.get('prefix', ''), lambda who: self.list(who, b, q)
            if method == 'GET': return 'read' if q.get('alt') == 'media' else 'get', b, rest[0], lambda who: self.fetch(who, b, rest[0], q)
            if method == 'DELETE': return 'delete', b, rest[0], lambda who: self.delete(who, b, rest[0], q)
            if method == 'POST' and rest[1:] == ['restore']: return 'restore', b, rest[0], lambda who: self.restore(who, b, rest[0], q)
            if method == 'POST' and rest[1:3] == ['copyTo', 'b']:
                return 'copy', rest[3], rest[5], lambda who: self.copy(who, b, rest[0], rest[3], rest[5], q)
        def unknown(who): raise Refused(400, f'the stand-in does not know {method} {"/".join(path)}')
        return 'unknown', '', '', unknown

    def need(self, who, bucket, *permissions):
        if bucket not in self.live: raise Refused(404, 'The specified bucket does not exist.')
        for p in permissions:
            if p not in self.roles[bucket].get(who, ()): raise Refused(403, f'{who} does not have {p} access to {bucket}')

    def find(self, who, bucket, name):
        self.need(who, bucket, 'get')
        if name not in self.live[bucket]:
            self.need(who, bucket, 'list')  # Google says "not allowed" instead of "not found" to someone who can't list
            raise Refused(404, 'No such object')
        return self.live[bucket][name]

    def check(self, who, bucket, name, q):
        """The precondition, then the extra permission that overwriting takes."""
        now = self.live[bucket].get(name)
        if 'ifGenerationMatch' in q and q['ifGenerationMatch'] != (now['generation'] if now else '0'):
            raise Refused(412, 'At least one of the pre-conditions you specified did not hold.')
        if now: self.need(who, bucket, 'delete')

    def bury(self, bucket, name):
        self.deleted[bucket].append({**self.live[bucket].pop(name), 'softDeleteTime': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                     'hardDeleteTime': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 90 * 86400))})

    @staticmethod
    def shown(f): return {k: v for k, v in f.items() if k != 'data'}

    def fetch(self, who, bucket, name, q):
        if q.get('softDeleted') == 'true': return self.shown(self.buried(who, bucket, name, q, 'get'))
        f = self.find(who, bucket, name)
        return (f['data'], {'x-goog-generation': f['generation']}) if q.get('alt') == 'media' else self.shown(f)

    def list(self, who, bucket, q):
        self.need(who, bucket, 'list')
        found = self.live[bucket].values()
        if q.get('softDeleted') == 'true': self.need(who, bucket, 'restore'); found = self.deleted[bucket]
        found = sorted((f for f in found if f['name'].startswith(q.get('prefix', ''))), key=lambda f: (f['name'], int(f['generation'])))
        start, size = int(q.get('pageToken', 0)), min(self.page_size, int(q.get('maxResults', 1000)))
        out = {'kind': 'storage#objects'}  # like the real one, "items" is left out when there are none
        if found[start:start + size]: out['items'] = [self.shown(f) for f in found[start:start + size]]
        if start + size < len(found): out['nextPageToken'] = str(start + size)
        return out

    def save(self, who, bucket, name, data, q, kind=None):
        self.need(who, bucket, 'create'); self.check(who, bucket, name, q)
        self.put(bucket, name, data, kind)
        return self.shown(self.live[bucket][name])

    def copy(self, who, bucket, name, to_bucket, to_name, q):
        f = self.find(who, bucket, name)
        return self.save(who, to_bucket, to_name, f['data'], q, f['contentType'])

    def delete(self, who, bucket, name, q):
        self.need(who, bucket, 'delete')
        if name not in self.live[bucket]: raise Refused(404, 'No such object')
        self.check(who, bucket, name, q); self.bury(bucket, name)
        return b''

    def buried(self, who, bucket, name, q, *permissions):
        self.need(who, bucket, *permissions)
        f = next((f for f in self.deleted[bucket] if f['name'] == name and f['generation'] == q.get('generation')), None)
        if not f: raise Refused(404, 'No such object')
        return f

    def restore(self, who, bucket, name, q):
        f = self.buried(who, bucket, name, q, 'restore', 'create')
        return self.save(who, bucket, name, f['data'], q, f['contentType'])
