"""Runs collect.py for the weekly review and on its own, with made-up feeds and the stand-in for storage.

Each run is a real collect.py, without its pauses, in a temporary copy of the project that has its own sources.json.
Run: python3 -m unittest discover tests
"""
import datetime, hashlib, io, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, unittest
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import collect
from fake_storage import FakeStorage

NOW = datetime.datetime.now(datetime.timezone.utc)
NO_PAUSES = 'import runpy, time; time.sleep = lambda s: None; runpy.run_path("collect.py", run_name="__main__")'


def day(age): return (NOW - datetime.timedelta(age)).date().isoformat()
def blank(width, height):
    out = io.BytesIO(); Image.new('RGB', (width, height), 'grey').save(out, 'JPEG'); return out.getvalue()


class Sites:
    """Made-up blogs. pages['/oak'] is a list of feed pages, each a list of (slug, title, days old); a missing page is a 404."""
    def __init__(self):
        self.pages, self.broken, self.asked = {}, {}, []
        self.photos = {'/small.jpg': blank(800, 600), '/large.jpg': blank(1600, 1200)}
        sites = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path, _, query = self.path.partition('?')
                n = int(query.partition('paged=')[2] or 1)
                pages = sites.pages.get(path, [])
                sites.asked.append(path)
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
            f'<item><title>{title}</title><link>{self.link(slug)}</link><pubDate>{format_datetime(NOW - datetime.timedelta(age))}</pubDate>'
            f'<enclosure url="{self.home}/{photo}.jpg"/></item>' for slug, title, age in stories) + '</channel></rss>').encode()


class CollectCase(unittest.TestCase):
    def setUp(self):
        self.sites = self.enterContext(Sites())
        self.sites.pages = {'/oak': [[('a', 'A calm kitchen', 2), ('b', 'A small bathroom', 1)]], '/elm': [[('c', 'A garden house', 3)]]}
        self.project = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for f in ('collect.py', 'storage.py'): shutil.copy(ROOT / f, self.project)
        self.sources(dict(name='Oak Blog', feed='/oak', pages=1), dict(name='Elm Blog', feed='/elm', pages=1))

    def sources(self, *sources):
        (self.project / 'sources.json').write_text(json.dumps([{**s, 'feed': self.sites.home + s['feed']} for s in sources]))

    def run_it(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in ('CONTENT_DIR', 'LIVE_BUCKET', 'STORAGE_ENDPOINT')}
        r = subprocess.run([sys.executable, '-c', NO_PAUSES], cwd=self.project, env={**clean, **env}, capture_output=True, text=True, timeout=120)
        self.out = r.stdout + r.stderr
        return r.returncode

    def files(self, folder): return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    def saved(self, folder): return json.loads((folder / 'items.json').read_text())


class Weekly(CollectCase):
    """With LIVE_BUCKET set."""
    def setUp(self):
        super().setUp()
        self.fake = self.enterContext(FakeStorage(page_size=2))
        self.fake.add_bucket('live', reviewer='user')  # it could write, so staying away from that is up to collect.py
        self.new = self.project / 'new-stories'

    def tearDown(self):
        """After every test, whatever happened in it: the run only listed and read."""
        self.assertLessEqual({op for _, op, *_ in self.fake.log}, {'list', 'read'})
        self.assertEqual(self.fake.deleted['live'], [])

    def put(self, name, entries): self.fake.put('live', name, json.dumps(entries).encode())
    def weekly(self, **env): return self.run_it(**{'LIVE_BUCKET': 'live', 'STORAGE_ENDPOINT': self.fake.url('reviewer'), **env})
    def ids(self): return {x['id'] for x in self.saved(self.new)}
    def slugs(self, slugs): return {self.sites.id(s) for s in slugs}

    def test_a_normal_run_saves_only_the_new_stories_in_a_local_folder(self):
        self.put('site/items.json', [{'id': 'old', 'title': 'Old'}])
        before = self.fake.files('live')
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.ids(), self.slugs('abc'))
        self.assertEqual(self.saved(self.new)[1], dict(
            id=self.sites.id('a'), title='A calm kitchen', url=self.sites.link('a'), source='Oak Blog', date=day(2), kind='Decorating', rooms=['Kitchen'], b=1, w=760, h=570))
        self.assertEqual({p.name for p in (self.new / 'img').iterdir()},
                         {f'{i}.jpg' for i in self.slugs('abc')} | {f'{i}-big.jpg' for i in self.slugs('ab')})
        self.assertEqual(self.fake.files('live'), before)
        self.assertFalse((self.project / 'content').exists())

    def test_content_dir_picks_another_folder(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(self.weekly(CONTENT_DIR=other), 0, self.out)
            self.assertEqual(len(self.saved(pathlib.Path(other))), 3)
        self.assertFalse(self.new.exists())

    def test_missing_lists_count_as_empty(self):
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.ids(), self.slugs('abc'))

    def test_a_repeated_run_changes_nothing(self):
        self.weekly(); before = self.files(self.new)
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.files(self.new), before)

    def test_a_repeated_run_keeps_corrections_made_during_the_review(self):
        self.weekly(); items = self.saved(self.new); items[0].update(title='Our own words', focus=30)  # focus: the page's phone crop
        (self.new / 'items.json').write_text(json.dumps(items))
        self.weekly()
        self.assertEqual(self.saved(self.new), items)

    def test_shown_and_removed_stories_do_not_come_back(self):
        self.put('site/items.json', [{'id': self.sites.id('a'), 'title': 'A calm kitchen'}])
        self.put('removed.json', [{'id': self.sites.id('c'), 'date': day(9), 'reason': 'an ad'}])
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.ids(), self.slugs('b'))

    def test_an_article_over_a_year_old_is_skipped(self):
        self.sites.pages['/elm'] = [[('just', 'A year old today', collect.MAX_AGE_DAYS), ('over', 'A day too old', collect.MAX_AGE_DAYS + 1)]]
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.ids(), self.slugs(['a', 'b', 'just']))
        self.assertEqual(self.sites.asked.count('/small.jpg'), 1)  # its photo isn't fetched either

    def test_a_failing_feed_is_named_and_the_others_are_saved(self):
        self.sites.broken['/elm', 1] = 500, b''
        self.assertNotEqual(self.weekly(), 0)
        self.assertEqual(self.ids(), self.slugs('ab'))
        last = self.out.strip().splitlines()[-1]
        self.assertIn('Elm Blog', last); self.assertNotIn('Oak Blog', last)

    def test_a_missing_first_page_is_a_failure_even_when_nothing_is_new(self):
        self.weekly(); self.sites.broken['/elm', 1] = 404, b''
        self.assertNotEqual(self.weekly(), 0)
        self.assertIn('Elm Blog', self.out.strip().splitlines()[-1])

    def test_a_feed_that_is_not_a_feed_or_has_a_broken_story_is_a_failure(self):
        for body in (b'<html>Checking your browser', b'<rss><channel><item><title>No date</title><enclosure url="http://x/y.jpg"/></item></channel></rss>'):
            with self.subTest(body):
                self.sites.broken['/elm', 1] = 200, body
                self.assertNotEqual(self.weekly(), 0)
                self.assertIn('Elm Blog', self.out.strip().splitlines()[-1])
                self.assertEqual(self.ids(), self.slugs('ab'))

    def test_the_end_of_a_feed_is_not_a_failure_but_a_broken_later_page_is(self):
        self.sources(dict(name='Oak Blog', feed='/oak', pages=3))
        self.assertEqual(self.weekly(), 0, self.out)
        self.sites.broken['/oak', 2] = 503, b''
        self.assertNotEqual(self.weekly(), 0)
        self.assertIn('page 2', self.out.strip().splitlines()[-1])
        self.assertEqual(self.ids(), self.slugs('ab'))

    def assertStops(self, why, **env):
        with self.subTest(why):
            self.assertNotEqual(self.weekly(**env), 0)
            self.assertEqual(self.sites.asked, [])
            self.assertFalse(self.new.exists())
            self.assertIn('Stopped before collecting', self.out); self.assertNotIn('Traceback', self.out)

    def test_an_unreachable_list_stops_the_run_before_collecting(self):
        for name in ('site/items.json', 'removed.json'):
            self.put(name, [{'id': 'x'}])
            for status in (403, 500):
                self.fake.fail('read', name=name, status=status, times=99); self.assertStops(f'{status} for {name}'); self.fake.failures.clear()

    def test_a_list_that_makes_no_sense_stops_the_run_before_collecting(self):
        for name in ('site/items.json', 'removed.json'):
            for bad in (b'[{"id": "x"}', b'', b'\xff\xfe', b'{"id": "x"}', b'[{"title": "no id"}]', b'["x"]', b'[{"id": null}]'):
                self.fake.live['live'].clear(); self.fake.put('live', name, bad); self.assertStops(f'{bad} in {name}')

    def test_a_wrong_bucket_name_is_not_an_empty_list(self):
        self.assertStops('no such bucket', LIVE_BUCKET='typo')

    def test_a_folder_that_holds_shown_or_removed_stories_is_left_alone(self):
        """Such as the whole collection in content/, or last week's review."""
        self.weekly(); before = self.files(self.new); self.sites.asked.clear()
        self.put('site/items.json', [{'id': self.sites.id('a')}])
        self.assertNotEqual(self.weekly(), 0)
        self.assertIn('empty folder', self.out); self.assertNotIn('Traceback', self.out)
        self.assertEqual((self.files(self.new), self.sites.asked), (before, []))

    def test_a_story_without_its_photo_waits_for_the_next_run(self):
        photo = self.sites.photos.pop('/small.jpg')
        self.assertEqual(self.weekly(), 0, self.out)
        self.assertEqual(self.ids(), self.slugs('ab'))
        self.sites.photos['/small.jpg'] = photo
        self.weekly()
        self.assertEqual(self.ids(), self.slugs('abc'))


class Local(CollectCase):
    """Without LIVE_BUCKET."""
    def test_adds_to_content_and_keeps_what_is_there(self):
        content = self.project / 'content'; (content / 'img').mkdir(parents=True)
        old = dict(id='old', title='Écru “old” story', url='https://example.com/old', source='Gone Blog', date='2001-01-01', kind='DIY', rooms=[], w=1, h=1)
        (content / 'items.json').write_text(json.dumps([old])); (content / 'img/old.jpg').write_bytes(b'photo')
        self.assertEqual(self.run_it(), 0, self.out)
        items = self.saved(content)
        self.assertEqual([x['id'] for x in items], [self.sites.id('b'), self.sites.id('a'), self.sites.id('c'), 'old'])
        self.assertEqual(items[-1], old)
        self.assertEqual((content / 'img/old.jpg').read_bytes(), b'photo')
        before = self.files(content)
        self.assertEqual(self.run_it(), 0, self.out)
        self.assertEqual(self.files(content), before)

    def test_content_dir_picks_another_folder(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(self.run_it(CONTENT_DIR=other), 0, self.out)
            self.assertEqual(len(self.saved(pathlib.Path(other))), 3)
        self.assertFalse((self.project / 'content').exists())

    def test_a_failing_feed_is_printed_and_the_run_carries_on(self):
        self.sites.broken['/elm', 1] = 500, b''
        self.assertEqual(self.run_it(), 0, self.out)
        self.assertIn('Elm Blog page 1', self.out)
        self.assertEqual(len(self.saved(self.project / 'content')), 2)

    def test_enki_larger_strips_thumbnail_dimensions(self):
        self.assertEqual(
            collect.larger('https://enkimagazine.com/wp-content/uploads/2026/12/photo-800x1000.jpg'),
            'https://enkimagazine.com/wp-content/uploads/2026/12/photo.jpg',
        )

    def test_coco_lapine_larger_unwraps_jetpack_proxy(self):
        self.assertEqual(
            collect.larger('https://i0.wp.com/cocolapinedesign.com/wp-content/uploads/flat.jpg?fit=2048%2C1365&ssl=1'),
            'https://cocolapinedesign.com/wp-content/uploads/flat.jpg',
        )

    def test_native_content_tag_is_skipped(self):
        xml = (
            '<rss><channel><item><title>A Mountain Home</title><link>https://example.com/a</link>'
            f'<pubDate>{format_datetime(NOW)}</pubDate><category>Native Content</category>'
            '<enclosure url="https://example.com/a.jpg"/></item></channel></rss>'
        )
        import xml.etree.ElementTree as ET
        self.assertEqual(list(collect.stories({'name': 'Test'}, ET.fromstring(xml))), [])


if __name__ == '__main__': unittest.main()
