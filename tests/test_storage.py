"""Checks storage.py against the stand-in. Run: python3 -m unittest discover tests"""
import os, pathlib, socket, sys, threading, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import storage
from fake_storage import FakeStorage


class StorageCase(unittest.TestCase):
    page_size = 1000

    def setUp(self):
        self.fake = self.enterContext(FakeStorage(self.page_size))
        self.fake.add_bucket('live', website='viewer', reviewer='user')
        self.fake.add_bucket('other', reviewer='user')
        self.enterContext(mock.patch.dict(os.environ))
        self.waits = []
        self.enterContext(mock.patch('storage.time.sleep', self.waits.append))
        self.be('reviewer')

    def be(self, who): os.environ['STORAGE_ENDPOINT'] = self.fake.url(who)


class ReadAndList(StorageCase):
    page_size = 3

    def test_reads_a_file_with_its_generation(self):
        g = self.fake.put('live', 'site/items.json', b'[]')
        self.assertEqual(storage.read('live', 'site/items.json'), (b'[]', g))

    def test_a_missing_file_is_not_found(self):
        with self.assertRaises(storage.NotFound): storage.read('live', 'site/items.json')

    def test_a_list_longer_than_one_page_is_complete(self):
        for i in range(8): self.fake.put('live', f'site/img/{i}.jpg', b'x' * i)
        self.fake.put('live', 'removed.json', b'[]')
        found = storage.list_files('live', 'site/')
        self.assertEqual([f.name for f in found], [f'site/img/{i}.jpg' for i in range(8)])
        self.assertEqual(found[5].size, 5)

    def test_an_empty_list_is_empty(self):
        self.assertEqual(storage.list_files('live'), [])

    def test_a_missing_bucket_is_not_an_empty_list(self):
        with self.assertRaises(storage.NotFound): storage.list_files('no-such-bucket')

    def test_names_with_odd_letters_survive(self):
        name = 'site/img/a b+c&d#é%2F?.jpg'
        self.fake.put('other', name, b'x')
        self.assertEqual(storage.read('other', name)[0], b'x')
        self.assertEqual(storage.copy('other', name, 'live', name).name, name)


class Write(StorageCase):
    def test_create_saves_a_new_file(self):
        f = storage.create('live', 'site/items.json', b'[1]', 'application/json')
        self.assertEqual(storage.read('live', 'site/items.json'), (b'[1]', f.generation))
        self.assertEqual(self.fake.live['live']['site/items.json']['contentType'], 'application/json')

    def test_create_never_overwrites(self):
        self.fake.put('live', 'a', b'old')
        with self.assertRaises(storage.Changed): storage.create('live', 'a', b'new')
        self.assertEqual(self.fake.get('live', 'a'), b'old')

    def test_replace_works_when_nothing_changed(self):
        g = self.fake.put('live', 'a', b'old')
        storage.replace('live', 'a', b'new', g)
        self.assertEqual(self.fake.get('live', 'a'), b'new')

    def test_replace_refuses_when_someone_else_changed_it(self):
        g = self.fake.put('live', 'a', b'old')
        self.fake.put('live', 'a', b'theirs')
        with self.assertRaises(storage.Changed): storage.replace('live', 'a', b'mine', g)
        self.assertEqual(self.fake.get('live', 'a'), b'theirs')

    def test_copy_between_buckets(self):
        self.fake.put('other', 'img/a.jpg', b'photo', 'image/jpeg')
        storage.copy('other', 'img/a.jpg', 'live', 'site/img/a.jpg')
        self.assertEqual(self.fake.get('live', 'site/img/a.jpg'), b'photo')

    def test_copy_overwrites_only_the_version_it_is_told_to(self):
        self.fake.put('other', 'a', b'new')
        g = self.fake.put('live', 'a', b'old')
        with self.assertRaises(storage.Changed): storage.copy('other', 'a', 'live', 'a')
        storage.copy('other', 'a', 'live', 'a', over=g)
        self.assertEqual(self.fake.get('live', 'a'), b'new')

    def test_delete_only_the_version_that_was_read(self):
        g = self.fake.put('live', 'a', b'old')
        g2 = self.fake.put('live', 'a', b'newer')
        with self.assertRaises(storage.Changed): storage.delete('live', 'a', g)
        storage.delete('live', 'a', g2)
        self.assertEqual(self.fake.names('live'), [])
        with self.assertRaises(storage.NotFound): storage.delete('live', 'a', g2)


class Undo(StorageCase):
    page_size = 2

    def test_restores_a_deleted_file(self):
        g = self.fake.put('live', 'a', b'kept')
        storage.delete('live', 'a', g)
        old, = storage.list_deleted('live', 'a')
        self.assertEqual((old.name, old.generation), ('a', g))
        self.assertTrue(old.deleted)
        storage.restore('live', 'a', old.generation)
        self.assertEqual(self.fake.get('live', 'a'), b'kept')

    def test_lists_every_overwritten_version(self):
        for i in range(6): self.fake.put('live', 'a', b'%d' % i)
        self.assertEqual(len(storage.list_deleted('live')), 5)

    def test_restores_an_overwritten_file_only_over_the_version_it_is_told_to(self):
        g = self.fake.put('live', 'a', b'good')
        g2 = self.fake.put('live', 'a', b'bad')
        with self.assertRaises(storage.Changed): storage.restore('live', 'a', g)
        storage.restore('live', 'a', g, over=g2)
        self.assertEqual(self.fake.get('live', 'a'), b'good')


class Roles(StorageCase):
    def test_someone_who_may_only_read_is_refused_everything_else(self):
        g = self.fake.put('live', 'a', b'x')
        before = self.fake.files('live')
        self.be('website')
        storage.read('live', 'a'); storage.list_files('live')
        for refused in (lambda: storage.create('live', 'b', b'x'), lambda: storage.replace('live', 'a', b'y', g), lambda: storage.copy('live', 'a', 'live', 'c'),
                        lambda: storage.delete('live', 'a', g), lambda: storage.list_deleted('live'), lambda: storage.restore('live', 'a', g)):
            with self.assertRaises(storage.NotAllowed): refused()
        self.assertEqual(self.fake.files('live'), before)

    def test_not_allowed_is_not_retried(self):
        self.be('stranger')
        with self.assertRaises(storage.NotAllowed): storage.read('live', 'a')
        self.assertEqual((len(self.fake.log), self.waits), (1, []))


class Retry(StorageCase):
    def test_a_passing_problem_is_retried(self):
        self.fake.put('live', 'a', b'x')
        for status in (429, 500, 503, 0):
            with self.subTest(status):
                self.fake.fail('read', status=status)
                self.assertEqual(storage.read('live', 'a')[0], b'x')

    def test_gives_up_with_a_plain_error(self):
        self.fake.fail('read', status=500, times=99)
        with self.assertRaises(storage.StorageError) as e: storage.read('live', 'a')
        self.assertNotIsInstance(e.exception, (storage.NotFound, storage.Changed, storage.NotAllowed))
        self.assertEqual(len(self.fake.log), 4)

    def test_a_write_whose_answer_got_lost_still_counts(self):
        """The first try landed but the answer didn't arrive, so the second finds the file already there."""
        w = self.fake.put('other', 'p', b'photo')
        def lost(op): self.fake.fail(op, status=0, after=True)
        lost('create'); made = storage.create('live', 'a', b'one')
        lost('create'); new = storage.replace('live', 'a', b'two', made.generation)
        self.assertEqual(storage.read('live', 'a'), (b'two', new.generation))
        lost('copy'); storage.copy('other', 'p', 'live', 'p')
        lost('delete'); storage.delete('live', 'a', new.generation)
        lost('restore'); storage.restore('live', 'a', made.generation)
        self.assertEqual((self.fake.get('live', 'a'), self.fake.get('live', 'p')), (b'one', b'photo'))
        self.assertEqual(self.fake.live['other']['p']['generation'], str(w))

    def test_a_retry_does_not_claim_someone_elses_file(self):
        self.fake.fail('create', status=503)
        self.fake.put('live', 'a', b'theirs')
        with self.assertRaises(storage.Changed): storage.create('live', 'a', b'mine')


class Network(StorageCase):
    def test_it_sends_no_credential_to_local_standin(self):
        """With STORAGE_ENDPOINT set, tests stay offline and never invoke gcloud or send credentials."""
        os.environ.update(K_SERVICE='x', CLOUD_RUN_JOB='x', GOOGLE_APPLICATION_CREDENTIALS='/x', GCE_METADATA_HOST='127.0.0.1:1', PROJECT_ID='demo-proj')
        self.fake.put('live', 'a', b'x')
        with mock.patch('storage.subprocess.check_output') as gcloud:
            storage.read('live', 'a')
        self.assertEqual(self.fake.auth, [None])
        gcloud.assert_not_called()

    def test_goes_through_the_https_proxy(self):
        del os.environ['STORAGE_ENDPOINT']
        for k in list(os.environ):
            if k.lower() in ('no_proxy', 'https_proxy'): del os.environ[k]
        os.environ['STORAGE_ACCESS_TOKEN'] = 'test-token'
        asked = []
        with socket.create_server(('127.0.0.1', 0)) as s:
            def proxy():
                for _ in range(4):
                    c, _a = s.accept()
                    with c: asked.append(c.recv(4096).split(b'\r\n')[0]); c.sendall(b'HTTP/1.1 502 No\r\n\r\n')
            t = threading.Thread(target=proxy, daemon=True); t.start()
            os.environ['HTTPS_PROXY'] = f'http://127.0.0.1:{s.getsockname()[1]}'
            with self.assertRaises(storage.StorageError): storage.read('live', 'a')
            t.join(5)
        self.assertEqual(set(asked), {b'CONNECT storage.googleapis.com:443 HTTP/1.1'})


class Auth(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, clear=True))
        storage._TOKEN_CACHE = None

    def tearDown(self):
        storage._TOKEN_CACHE = None

    def fake_response(self, body, headers=None):
        resp = mock.MagicMock()
        resp.read.return_value = body
        resp.headers = headers or {}
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_impersonates_reviewer_from_project_id_and_caches_token(self):
        os.environ['PROJECT_ID'] = 'example-proj'
        calls = []

        class FakeOpener:
            def open(self, req, timeout=None):
                calls.append((req.full_url, req.get_method(), dict(req.header_items()), req.data))
                if 'iamcredentials.googleapis.com' in req.full_url:
                    return auth.fake_response(b'{"accessToken":"impersonated-tok","expireTime":"2099-01-01T00:00:00Z"}')
                return auth.fake_response(b'hello', {'x-goog-generation': '42'})

        auth = self
        with mock.patch('storage.subprocess.check_output', return_value='caller-tok\n') as gcloud, \
             mock.patch('storage.urllib.request.build_opener', return_value=FakeOpener()):
            self.assertEqual(storage.read('live', 'a'), (b'hello', 42))
            self.assertEqual(storage.read('live', 'b'), (b'hello', 42))

        self.assertEqual(gcloud.call_count, 1)
        self.assertEqual(gcloud.call_args.args[0], ['gcloud', 'auth', 'print-access-token', '--quiet'])
        # 1 IAM call + 2 GCS calls (token was cached for the second GCS call)
        self.assertEqual(len(calls), 3)
        iam_url, iam_method, iam_headers, iam_body = calls[0]
        self.assertEqual(iam_method, 'POST')
        self.assertEqual(
            iam_url,
            'https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/reviewer%40example-proj.iam.gserviceaccount.com:generateAccessToken',
        )
        self.assertEqual(iam_headers['Authorization'], 'Bearer caller-tok')
        self.assertEqual(iam_headers['X-goog-user-project'], 'example-proj')
        self.assertIn(b'devstorage.read_write', iam_body)
        self.assertIn(b'"900s"', iam_body)
        self.assertEqual(calls[1][2]['Authorization'], 'Bearer impersonated-tok')
        self.assertEqual(calls[2][2]['Authorization'], 'Bearer impersonated-tok')

    def test_derives_user_project_from_reviewer_sa_and_refreshes_before_expiry(self):
        os.environ['REVIEWER_SA'] = 'reviewer@derived-proj.iam.gserviceaccount.com'
        iam_headers_seen = []
        tokens = iter(['tok-1', 'tok-2'])
        now = [1000.0]

        class FakeOpener:
            def open(self, req, timeout=None):
                headers = dict(req.header_items())
                if 'iamcredentials.googleapis.com' in req.full_url:
                    iam_headers_seen.append(headers)
                    tok = next(tokens)
                    return auth.fake_response(
                        f'{{"accessToken":"{tok}","expireTime":"1970-01-01T00:18:20Z"}}'.encode()
                    )
                return auth.fake_response(headers['Authorization'].encode(), {'x-goog-generation': '7'})

        auth = self
        with mock.patch('storage.time.time', side_effect=lambda: now[0]), \
             mock.patch('storage.subprocess.check_output', return_value='caller-tok\n') as gcloud, \
             mock.patch('storage.urllib.request.build_opener', return_value=FakeOpener()):
            # expireTime is t=1100s; at t=1000s we are >60s away so tok-1 is minted and cached.
            self.assertEqual(storage.read('live', 'a')[0], b'Bearer tok-1')
            now[0] = 1030.0
            self.assertEqual(storage.read('live', 'a')[0], b'Bearer tok-1')
            # At t=1045s we are within 60s of expiry (1100s), so a fresh token is minted.
            now[0] = 1045.0
            self.assertEqual(storage.read('live', 'a')[0], b'Bearer tok-2')

        self.assertEqual(gcloud.call_count, 2)
        self.assertEqual([h['X-goog-user-project'] for h in iam_headers_seen], ['derived-proj', 'derived-proj'])

    def test_falls_back_to_gcloud_when_no_sa_or_project_set(self):
        seen_auth = []

        class FakeOpener:
            def open(self, req, timeout=None):
                seen_auth.append(dict(req.header_items()).get('Authorization'))
                return auth.fake_response(b'ok', {'x-goog-generation': '1'})

        auth = self
        with mock.patch('storage.subprocess.check_output', return_value='direct-tok\n') as gcloud, \
             mock.patch('storage.urllib.request.build_opener', return_value=FakeOpener()):
            storage.read('live', 'a')
            storage.read('live', 'b')

        self.assertEqual(gcloud.call_count, 1)
        self.assertEqual(seen_auth, ['Bearer direct-tok', 'Bearer direct-tok'])

    def test_uses_explicit_storage_access_token_without_gcloud(self):
        os.environ['STORAGE_ACCESS_TOKEN'] = 'explicit-tok'
        seen_auth = []

        class FakeOpener:
            def open(self, req, timeout=None):
                seen_auth.append(dict(req.header_items()).get('Authorization'))
                return auth.fake_response(b'ok', {'x-goog-generation': '1'})

        auth = self
        with mock.patch('storage.subprocess.check_output') as gcloud, \
             mock.patch('storage.urllib.request.build_opener', return_value=FakeOpener()):
            storage.read('live', 'a')

        gcloud.assert_not_called()
        self.assertEqual(seen_auth, ['Bearer explicit-tok'])

    def test_uses_cloud_run_metadata_server_without_gcloud(self):
        os.environ['CLOUD_RUN_JOB'] = 'vitrine-curator'
        os.environ['PROJECT_ID'] = 'example-proj'
        calls = []

        class FakeOpener:
            def open(self, req, timeout=None):
                calls.append((req.full_url, dict(req.header_items())))
                if 'metadata.google.internal' in req.full_url:
                    return auth.fake_response(b'{"access_token":"meta-tok","expires_in":3600}')
                return auth.fake_response(b'ok', {'x-goog-generation': '3'})

        auth = self
        with mock.patch('storage.subprocess.check_output') as gcloud, \
             mock.patch('storage.urllib.request.build_opener', return_value=FakeOpener()):
            self.assertEqual(storage.read('live', 'a'), (b'ok', 3))
            self.assertEqual(storage.access_token('https://www.googleapis.com/auth/cloud-platform'), 'meta-tok')

        gcloud.assert_not_called()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], 'http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token')
        self.assertEqual(calls[0][1]['Metadata-flavor'], 'Google')
        self.assertEqual(calls[1][1]['Authorization'], 'Bearer meta-tok')


if __name__ == '__main__': unittest.main()
