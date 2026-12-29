"""Runs collect.py as the scheduled job and locally, with made-up feeds and the stand-in for storage.

Each run is a real `python3 collect.py` in a temporary copy of the project that has its own sources.json.
Run: python3 -m unittest discover tests
"""
import hashlib, io, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from fake_storage import FakeStorage


def blank(width, height):
    out = io.BytesIO(); Image.new('RGB', (width, height), 'grey').save(out, 'JPEG'); return out.getvalue()


class Sites:
    """Made-up blogs. pages['/oak'] is a list of feed pages, each a list of (slug, title); a missing page is a 404."""
    def __init__(self):
        self.pages, self.broken = {}, {}
        self.photos = {'/small.jpg': blank(800, 600), '/large.jpg': blank(1600, 1200)}
        sites = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path, _, query = self.path.partition('?')
                n = int(query.partition('paged=')[2] or 1)
                pages = sites.pages.get(path, [])
                if (path, n) in sites.broken: status, body = sites.broken[path, n]
                elif path in sites.photos: status, body = 200, sites.photos[path]
                elif n <= len(pages): status, body = 200, sites.feed(path, pages[n - 1])
                else: status, body = 404, b'no such page'
                self.send_response(status); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.home = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()

    def __enter__(self): return self
    def __exit__(self, *a): self.server.shutdown(); self.server.server_close()

    def link(self, slug): return f'{self.home}/story/{slug}'
    def id(self, slug): return hashlib.sha1(self.link(slug).encode()).hexdigest()[:10]

    def feed(self, path, stories):
        photo = 'large' if path == '/oak' else 'small'
        return ('<rss><channel>' + ''.join(
            f'<item><title>{title}</title><link>{self.link(slug)}</link><pubDate>Mon, 0{i + 1} Dec 2025 09:00:00 +0000</pubDate>'
            f'<enclosure url="{self.home}/{photo}.jpg"/></item>' for i, (slug, title) in enumerate(stories)) + '</channel></rss>').encode()


class CollectCase(unittest.TestCase):
    def setUp(self):
        self.sites = self.enterContext(Sites())
        self.sites.pages = {'/oak': [[('a', 'A calm kitchen'), ('b', 'A small bathroom')]], '/elm': [[('c', 'A garden house')]]}
        self.project = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for f in ('collect.py', 'storage.py'):
            if (ROOT / f).exists(): shutil.copy(ROOT / f, self.project)
        self.sources(dict(name='Oak Blog', feed='/oak', pages=1), dict(name='Elm Blog', feed='/elm', pages=1))

    def sources(self, *sources):
        (self.project / 'sources.json').write_text(json.dumps([{**s, 'feed': self.sites.home + s['feed']} for s in sources]))

    def run_it(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in ('CONTENT_DIR', 'LIVE_BUCKET', 'WAITING_BUCKET', 'STORAGE_ENDPOINT', 'CLOUD_RUN_JOB', 'K_SERVICE')}
        r = subprocess.run([sys.executable, 'collect.py'], cwd=self.project, env={**clean, **env}, capture_output=True, text=True, timeout=120)
        self.out = r.stdout + r.stderr
        return r.returncode


class Job(CollectCase):
    def setUp(self):
        super().setUp()
        self.fake = self.enterContext(FakeStorage(page_size=2))  # so every list takes several pages
        self.fake.add_bucket('live', collector='viewer')
        self.fake.add_bucket('waiting', collector='viewer creator')

    def job(self): return self.run_it(LIVE_BUCKET='live', WAITING_BUCKET='waiting', STORAGE_ENDPOINT=self.fake.url('collector'))
    def folders(self): return sorted({n.split('/')[0] for n in self.fake.names('waiting')})
    def saved(self, folder): return json.loads(self.fake.get('waiting', f'{folder}/items.json'))
    def ids(self, folder): return {x['id'] for x in self.saved(folder)}

    def assertNothingElseTouched(self, before):
        """Only new files in waiting: nothing overwritten, deleted or refused, and live is as it was."""
        self.assertEqual(self.fake.files('live'), before[0])
        self.assertEqual({n: f for n, f in self.fake.files('waiting').items() if n in before[1]}, before[1])
        self.assertEqual((self.fake.deleted['live'], self.fake.deleted['waiting']), ([], []))
        self.assertLessEqual({(op, b) for _, op, b, _, _ in self.fake.log}, {('list', 'live'), ('read', 'live'), ('list', 'waiting'), ('read', 'waiting'), ('create', 'waiting')})
        self.assertNotIn(403, [status for *_, status in self.fake.log])

    def before(self): return self.fake.files('live'), self.fake.files('waiting')

    def test_a_normal_run_saves_photos_first_and_the_list_last(self):
        self.fake.put('live', 'site/items.json', json.dumps([{'id': 'old', 'title': 'Old'}]).encode())
        before = self.before()
        self.assertEqual(self.job(), 0, self.out)
        folder, = self.folders()
        self.assertRegex(folder, r'^\d{4}-\d\d-\d\d-\w+$')
        self.assertEqual(self.ids(folder), {self.sites.id(s) for s in 'abc'})
        written = [name for _, op, _, name, _ in self.fake.log if op == 'create']
        self.assertEqual(written[-1], f'{folder}/items.json')
        big = [f'{folder}/img/{self.sites.id(s)}-big.jpg' for s in 'ab']
        self.assertEqual(sorted(written[:-1]), sorted([f'{folder}/img/{self.sites.id(s)}.jpg' for s in 'abc'] + big))
        story = next(x for x in self.saved(folder) if x['id'] == self.sites.id('a'))
        self.assertEqual(story, dict(id=self.sites.id('a'), title='A calm kitchen', url=self.sites.link('a'), source='Oak Blog', date='2025-12-01',
                                     kind='Decorating', rooms=['Kitchen'], b=1, w=760, h=570))
        self.assertEqual(Image.open(io.BytesIO(self.fake.get('waiting', big[0]))).size, (1500, 1125))
        self.assertNothingElseTouched(before)

    def test_missing_lists_count_as_empty(self):
        self.assertEqual(self.job(), 0, self.out)
        self.assertEqual(len(self.ids(self.folders()[0])), 3)

    def test_a_repeated_run_writes_nothing_and_says_so(self):
        self.job(); before = self.before()
        self.assertEqual(self.job(), 0, self.out)
        self.assertEqual(self.before(), before)
        self.assertIn('Nothing new', self.out)

    def test_a_later_run_saves_only_what_is_new_in_its_own_folder(self):
        self.job(); before = self.before(); first, = self.folders()
        self.sites.pages['/elm'][0].append(('d', 'A new porch'))
        self.assertEqual(self.job(), 0, self.out)
        second, = set(self.folders()) - {first}
        self.assertEqual(self.ids(second), {self.sites.id('d')})
        self.assertNothingElseTouched(before)

    def test_shown_held_and_rejected_stories_do_not_come_back(self):
        self.fake.put('live', 'site/items.json', json.dumps([{'id': self.sites.id('a')}]).encode())
        self.fake.put('live', 'held/items.json', json.dumps([{'id': self.sites.id('b')}]).encode())
        self.fake.put('live', 'rejected.json', json.dumps([self.sites.id('c')]).encode())
        self.assertEqual(self.job(), 0, self.out)
        self.assertEqual(self.folders(), [])

    def test_a_run_that_stops_halfway_is_ignored_and_the_retry_uses_a_new_folder(self):
        self.fake.fail('create', name=self.sites.id('b'), status=500, times=99)
        self.assertNotEqual(self.job(), 0)
        half, = self.folders()
        self.assertNotIn(f'{half}/items.json', self.fake.names('waiting'))
        self.assertIn(half, self.out)
        before = self.before(); self.fake.failures.clear()
        self.assertEqual(self.job(), 0, self.out)
        retry, = set(self.folders()) - {half}
        self.assertEqual(len(self.ids(retry)), 3)
        self.assertNothingElseTouched(before)

    def test_a_failing_feed_is_named_and_the_others_are_saved(self):
        self.sites.broken['/elm', 1] = 500, b''
        self.assertNotEqual(self.job(), 0)
        self.assertEqual(self.ids(self.folders()[0]), {self.sites.id('a'), self.sites.id('b')})
        last = self.out.strip().splitlines()[-1]
        self.assertIn('Elm Blog', last); self.assertNotIn('Oak Blog', last)

    def test_a_failing_feed_is_an_error_even_when_nothing_is_new(self):
        self.job(); self.sites.broken['/elm', 1] = 404, b''
        self.assertNotEqual(self.job(), 0)
        self.assertIn('Elm Blog', self.out.strip().splitlines()[-1])
        self.assertEqual(len(self.folders()), 1)

    def test_a_feed_that_is_not_a_feed_or_has_a_broken_story_is_a_failure(self):
        for body in (b'<html>Checking your browser', b'<rss><channel><item><title>No date</title><enclosure url="http://x/y.jpg"/></item></channel></rss>'):
            with self.subTest(body):
                self.sites.broken['/elm', 1] = 200, body
                self.assertNotEqual(self.job(), 0)
                self.assertIn('Elm Blog', self.out.strip().splitlines()[-1])
        self.assertEqual(self.ids(self.folders()[0]), {self.sites.id('a'), self.sites.id('b')})

    def test_the_end_of_a_feed_is_not_a_failure_but_a_broken_later_page_is(self):
        self.sources(dict(name='Oak Blog', feed='/oak', pages=3))
        self.assertEqual(self.job(), 0, self.out)
        self.sites.pages['/oak'][0].append(('e', 'A bedroom')); self.sites.broken['/oak', 2] = 503, b''
        self.assertNotEqual(self.job(), 0)
        self.assertIn('page 2', self.out.strip().splitlines()[-1])
        self.assertIn({self.sites.id('e')}, [self.ids(f) for f in self.folders()])

    def test_an_unreadable_list_stops_the_run_before_collecting(self):
        good = json.dumps([{'id': 'x'}]).encode()
        for name in ('site/items.json', 'held/items.json', 'rejected.json'): self.fake.put('live', name, good)
        self.fake.put('waiting', '2026-01-01-x/items.json', good)
        before = self.before()
        def stops(why):
            with self.subTest(why):
                self.assertNotEqual(self.job(), 0)
                self.assertEqual(self.before(), before)
                self.assertNotIn('Blog', self.out)
                self.assertNotIn('Traceback', self.out)
        for name in ('site/items.json', 'held/items.json', 'rejected.json', '2026-01-01-x/items.json'):
            self.fake.fail('read', name=name, status=403); stops(f'no permission: {name}'); self.fake.failures.clear()
        self.fake.fail('read', name='held/', status=500, times=99); stops('server error'); self.fake.failures.clear()
        self.fake.fail('list', status=403, times=99); stops('no permission to list'); self.fake.failures.clear()
        for bad in (b'[{"id": "x"}', b'', b'\xff\xfe', b'{"x": 1}', b'[{"title": "no id"}]', b'[3]', b'[{"id": null}]'):
            self.fake.put('live', 'held/items.json', bad); before = self.before(); stops(f'broken list: {bad}')

    def test_a_wrong_bucket_name_is_not_an_empty_list(self):
        self.assertNotEqual(self.run_it(LIVE_BUCKET='typo', WAITING_BUCKET='waiting', STORAGE_ENDPOINT=self.fake.url('collector')), 0)
        self.assertEqual(self.folders(), [])

    def test_a_story_without_its_photo_waits_for_the_next_run(self):
        photo = self.sites.photos.pop('/small.jpg')
        self.assertEqual(self.job(), 0, self.out)
        self.sites.photos['/small.jpg'] = photo
        self.job()
        self.assertEqual(sorted(len(self.ids(f)) for f in self.folders()), [1, 2])

    def test_the_job_leaves_the_project_folder_alone(self):
        self.job()
        self.assertEqual({p.name for p in self.project.iterdir()} - {'__pycache__'}, {'collect.py', 'storage.py', 'sources.json'})


class Local(CollectCase):
    def files(self, folder): return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}

    def test_adds_to_content_and_keeps_what_is_there(self):
        content = self.project / 'content'; (content / 'img').mkdir(parents=True)
        old = dict(id='old', title='Écru “old” story', url='https://example.com/old', source='Gone Blog', date='2024-01-01', kind='DIY', rooms=[], w=1, h=1)
        (content / 'items.json').write_text(json.dumps([old])); (content / 'img/old.jpg').write_bytes(b'photo')
        self.assertEqual(self.run_it(), 0, self.out)
        items = json.loads((content / 'items.json').read_text())
        self.assertEqual([x['id'] for x in items], [self.sites.id('b'), self.sites.id('a'), self.sites.id('c'), 'old'])
        self.assertEqual(items[-1], old)
        self.assertEqual((content / 'img/old.jpg').read_bytes(), b'photo')
        before = self.files(content)
        self.assertEqual(self.run_it(), 0, self.out)
        self.assertEqual(self.files(content), before)

    def test_content_dir_picks_another_folder(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(self.run_it(CONTENT_DIR=other), 0, self.out)
            self.assertEqual(len(json.loads(pathlib.Path(other, 'items.json').read_text())), 3)
        self.assertFalse((self.project / 'content').exists())

    def test_a_failing_feed_is_printed_and_the_run_carries_on(self):
        self.sites.broken['/elm', 1] = 500, b''
        self.assertEqual(self.run_it(), 0, self.out)
        self.assertIn('Elm Blog page 1', self.out)
        self.assertEqual(len(json.loads((self.project / 'content/items.json').read_text())), 2)

    def test_only_one_bucket_is_an_error(self):
        for name in ('LIVE_BUCKET', 'WAITING_BUCKET'):
            with self.subTest(name):
                self.assertNotEqual(self.run_it(**{name: 'x'}), 0)
                self.assertIn('LIVE_BUCKET', self.out); self.assertIn('WAITING_BUCKET', self.out)
                self.assertFalse((self.project / 'content').exists())


if __name__ == '__main__': unittest.main()
