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
            summary = curate.curate('live', 'demo-proj', location='global', apply=True)

        self.assertEqual(summary, {
            'collected': 3,
            'published': 1,
            'turned_down': 1,
            'skipped': 1,
            'inspected_for_cover': 1,
            'cover': good_id,
            'cover_reason': 'only wide, large story',
            'failed_feeds': [],
        })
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
        self.assertTrue(vertex.calls[0][0].endswith('/v1/projects/demo-proj/locations/global/publishers/google/models/gemini-4-neon:generateContent'))

    def test_cover_tournament_inspects_all_live_stories_even_with_zero_new(self):
        # Seed 5 wide, large stories (one currently marked cover) + 1 portrait story (must be excluded).
        live = []
        for idx in range(5):
            sid = f'00000000c{idx}'
            item = dict(id=sid, title=f'House {idx}', url=f'https://example.com/h{idx}', source='Design Milk',
                        date=day(idx + 1), kind='Home tours', rooms=['Living room'], b=1, w=40, h=30)
            if idx == 0:
                item['cover'] = True
            live.append(item)
            self.fake.put('live', f'site/img/{sid}.jpg', jpeg(40, 30))
            self.fake.put('live', f'site/img/{sid}-big.jpg', jpeg(80, 60))
        portrait_id = '00000000c9'
        live.append(dict(id=portrait_id, title='Tall Doorway', url='https://example.com/tall', source='Design Milk',
                         date=day(1), kind='Decorating', rooms=[], b=1, w=30, h=40))
        self.fake.put('live', f'site/img/{portrait_id}.jpg', jpeg(30, 40))
        self.fake.put('live', f'site/img/{portrait_id}-big.jpg', jpeg(60, 80))
        self.fake.put('live', 'site/items.json', json.dumps(live).encode())

        def fake_collect(folder, skip, oldest):
            return []

        seen_ids = []

        def vertex_handler(payload):
            texts = [p['text'] for p in payload['contents'][0]['parts'] if 'text' in p]
            ids_in_call = [t.split(' | ')[0].replace('Story ID: ', '') for t in texts if t.startswith('Story ID: ')]
            seen_ids.extend(ids_in_call)
            sys_text = payload['systemInstruction']['parts'][0]['text']
            if 'Select the 2 most visually stunning' in sys_text:
                # Batch round: advance the last item in each batch
                return 200, {'candidates': [{'content': {'parts': [{'text': json.dumps({'winners': [ids_in_call[-1]], 'notes': 'best light'})}]}}]}
            # Finalist round: pick 00000000c4
            return 200, {'candidates': [{'content': {'parts': [{'text': json.dumps({'winner': '00000000c4', 'reason': 'stunning twilight architecture'})}]}}]}

        with FakeVertex(vertex_handler) as vertex, \
             mock.patch.dict(os.environ, {'STORAGE_ENDPOINT': self.fake.url('reviewer'), 'VERTEX_ENDPOINT': vertex.url}), \
             mock.patch('collect.collect', side_effect=fake_collect), \
             mock.patch('curate.COVER_BATCH_SIZE', 2), \
             mock.patch('curate.COVER_MAX_FINALISTS', 3):
            summary = curate.curate('live', 'demo-proj', apply=True)

        self.assertEqual(summary['inspected_for_cover'], 5)
        self.assertEqual(summary['cover'], '00000000c4')
        self.assertNotIn(portrait_id, seen_ids)
        # All 5 wide, large stories were inspected in Round 1 batches.
        self.assertTrue({f'00000000c{i}' for i in range(5)}.issubset(set(seen_ids)))
        shown = json.loads(self.fake.get('live', 'site/items.json'))
        covers = [x['id'] for x in shown if x.get('cover') is True]
        self.assertEqual(covers, ['00000000c4'])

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
