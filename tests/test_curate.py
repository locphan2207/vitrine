"""Tests curate.py offline against FakeStorage and a local fake Vertex AI server. Run: python3 -m unittest discover tests"""
import datetime, http.server, io, json, os, pathlib, socketserver, sys, tempfile, threading, unittest
from unittest import mock

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import collect, curate, review, storage
from fake_storage import FakeStorage


def day(age): return (review.today() - datetime.timedelta(age)).isoformat()


def jpeg(w=40, h=30, color='#886644'):
    out = io.BytesIO()
    Image.new('RGB', (w, h), color).save(out, 'JPEG')
    return out.getvalue()


class FakeVertex:
    """Minimal local HTTP server imitating Vertex AI generateContent."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                payload = json.loads(self.rfile.read(length))
                parent.calls.append((self.path, dict(self.headers.items()), payload))
                status, body = parent.handler(payload)
                data = json.dumps(body).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = socketserver.TCPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.srv.shutdown()
        self.srv.server_close()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.srv.server_address[1]}'


class DecisionTests(unittest.TestCase):
    def base_story(self, **more):
        return dict(
            id='00000000a1',
            title='Original Headline',
            url='https://example.com/house',
            source='Design Milk',
            date=day(2),
            kind='Decorating',
            rooms=[],
            b=1,
            w=760,
            h=500,
        ) | more

    def test_applies_valid_decision_including_cover_and_focus(self):
        action, note, out = curate.apply_decision(self.base_story(), {
            'keep': True,
            'reason': '',
            'title': 'Sunlit Oak Kitchen',
            'kind': 'Makeovers',
            'rooms': ['Kitchen', 'Attic', 'Kitchen'],
            'focus': 28,
            'cover': True,
        })
        self.assertEqual((action, note), ('publish', ''))
        self.assertEqual(out['title'], 'Sunlit Oak Kitchen')
        self.assertEqual(out['kind'], 'Makeovers')
        self.assertEqual(out['rooms'], ['Kitchen'])
        self.assertEqual(out['focus'], 28)
        self.assertTrue(out['cover'])

    def test_strips_cover_when_photo_not_wide_or_large(self):
        for bad in (dict(b=0), dict(w=400, h=600)):
            with self.subTest(bad):
                action, _, out = curate.apply_decision(self.base_story(**bad), {
                    'keep': True,
                    'title': 'Valid Title',
                    'kind': 'Home tours',
                    'rooms': ['Living room'],
                    'focus': 50,
                    'cover': True,
                })
                self.assertEqual(action, 'publish')
                self.assertNotIn('cover', out)
                self.assertNotIn('focus', out)  # default center 50 omitted

    def test_rejects_turn_down_and_skips_unwritten_headline(self):
        action, reason, _ = curate.apply_decision(self.base_story(), {'keep': False, 'reason': 'an ad'})
        self.assertEqual((action, reason), ('turn-down', 'an ad'))

        action, note, _ = curate.apply_decision(self.base_story(title=collect.TO_WRITE), {
            'keep': True,
            'title': collect.TO_WRITE,
            'kind': 'Decorating',
            'rooms': [],
            'focus': None,
            'cover': False,
        })
        self.assertEqual(action, 'skip')
        self.assertIn('still to be written', note)


class CurateEndToEnd(unittest.TestCase):
    def setUp(self):
        self.fake = self.enterContext(FakeStorage())
        self.fake.add_bucket('live', website='viewer', reviewer='user')
        self.fake.put('live', 'site/', b'')
        self.fake.put('live', 'site/img/', b'')
        self.enterContext(mock.patch('curate.time.sleep'))
        self.enterContext(mock.patch('storage.time.sleep'))

    def test_curates_publishes_turns_down_retires_and_checks(self):
        old_id, good_id, ad_id, broken_id = '0000000001', '00000000a1', '00000000a2', '00000000a3'
        # Seed an over-a-year-old story in the live bucket to verify retire runs too.
        old_story = dict(id=old_id, title='Old Story', url='https://example.com/old', source='Design Milk',
                         date=day(400), kind='Decorating', rooms=[], b=0, w=40, h=30)
        self.fake.put('live', f'site/img/{old_id}.jpg', jpeg())
        self.fake.put('live', 'site/items.json', json.dumps([old_story]).encode())

        def fake_collect(folder, skip, oldest):
            (folder / 'img').mkdir(parents=True, exist_ok=True)
            items = [
                dict(id=good_id, title=collect.TO_WRITE, url='https://example.com/sunlit-house',
                     source='Enki Magazine', date=day(1), kind='Decorating', rooms=[], b=1, w=40, h=30),
                dict(id=ad_id, title='Sponsored Sofa Sale', url='https://example.com/sale',
                     source='Design Milk', date=day(2), kind='Products', rooms=[], b=0, w=40, h=30),
                dict(id=broken_id, title='Error Story', url='https://example.com/err',
                     source='Design Milk', date=day(3), kind='Decorating', rooms=[], b=0, w=40, h=30),
            ]
            for x in items:
                (folder / 'img' / f"{x['id']}.jpg").write_bytes(jpeg(40, 30))
                if x.get('b'):
                    (folder / 'img' / f"{x['id']}-big.jpg").write_bytes(jpeg(80, 60))
            (folder / 'items.json').write_text(json.dumps(items))
            return []

        def vertex_handler(payload):
            meta = json.loads(payload['contents'][0]['parts'][0]['text'])
            if meta['url'].endswith('/sunlit-house'):
                decision = {'keep': True, 'title': 'A Sunlit Timber House', 'kind': 'Home tours',
                            'rooms': ['Living room'], 'focus': 35, 'cover': True}
            elif meta['url'].endswith('/sale'):
                decision = {'keep': False, 'reason': 'an ad'}
            else:
                return 400, {'error': {'message': 'bad image'}}
            return 200, {'candidates': [{'content': {'parts': [{'text': json.dumps(decision)}]}}]}

        with FakeVertex(vertex_handler) as vertex, \
             mock.patch.dict(os.environ, {'STORAGE_ENDPOINT': self.fake.url('reviewer'), 'VERTEX_ENDPOINT': vertex.url}), \
             mock.patch('collect.collect', side_effect=fake_collect):
            summary = curate.curate('live', 'demo-proj', location='global', model='gemini-3.8-flash', apply=True)

        self.assertEqual(summary, {'collected': 3, 'published': 1, 'turned_down': 1, 'skipped': 1, 'failed_feeds': []})
        shown = json.loads(self.fake.get('live', 'site/items.json'))
        self.assertEqual([x['id'] for x in shown], [good_id])
        self.assertEqual(shown[0]['title'], 'A Sunlit Timber House')
        self.assertEqual(shown[0]['kind'], 'Home tours')
        self.assertEqual(shown[0]['rooms'], ['Living room'])
        self.assertEqual(shown[0]['focus'], 35)
        self.assertTrue(shown[0]['cover'])

        removed = json.loads(self.fake.get('live', 'removed.json'))
        self.assertEqual({x['id']: x['reason'] for x in removed}, {ad_id: 'an ad', old_id: 'over a year old'})
        # Skipped story is neither published nor turned down, so the next weekly run can retry it.
        self.assertNotIn(broken_id, {x['id'] for x in shown})
        self.assertNotIn(broken_id, {x['id'] for x in removed})
        self.assertEqual(len(vertex.calls), 3)
        self.assertTrue(vertex.calls[0][0].endswith('/v1/projects/demo-proj/locations/global/publishers/google/models/gemini-3.8-flash:generateContent'))

    def test_dry_run_changes_nothing_in_storage(self):
        good_id = '00000000b1'

        def fake_collect(folder, skip, oldest):
            (folder / 'img').mkdir(parents=True, exist_ok=True)
            item = dict(id=good_id, title='Quiet Courtyard Home', url='https://example.com/courtyard',
                        source='Design Milk', date=day(1), kind='Home tours', rooms=['Outdoor'], b=1, w=40, h=30)
            (folder / 'img' / f'{good_id}.jpg').write_bytes(jpeg(40, 30))
            (folder / 'img' / f'{good_id}-big.jpg').write_bytes(jpeg(80, 60))
            (folder / 'items.json').write_text(json.dumps([item]))
            return []

        def vertex_handler(payload):
            return 200, {'candidates': [{'content': {'parts': [{'text': json.dumps({
                'keep': True, 'title': 'Quiet Courtyard Home', 'kind': 'Home tours',
                'rooms': ['Outdoor'], 'focus': None, 'cover': True,
            })}]}}]}

        before = self.fake.files('live')
        with FakeVertex(vertex_handler) as vertex, \
             mock.patch.dict(os.environ, {'STORAGE_ENDPOINT': self.fake.url('reviewer'), 'VERTEX_ENDPOINT': vertex.url}), \
             mock.patch('collect.collect', side_effect=fake_collect):
            summary = curate.curate('live', 'demo-proj', apply=False)

        self.assertEqual(summary['published'], 1)
        self.assertEqual(self.fake.files('live'), before)


if __name__ == '__main__':
    unittest.main()
