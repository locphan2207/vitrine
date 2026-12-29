"""Checks storage.py against the stand-in. Run: python3 -m unittest discover tests"""
import contextlib, io, os, pathlib, socket, sys, threading, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import storage
from fake_storage import TOKEN, FakeStorage


class StorageCase(unittest.TestCase):
    page_size = 1000

    def setUp(self):
        self.fake = self.enterContext(FakeStorage(self.page_size))
        self.fake.add_bucket('live', collector='viewer', reviewer='user')
        self.fake.add_bucket('waiting', collector='viewer creator', reviewer='viewer')
        self.enterContext(mock.patch.dict(os.environ))
        for k in ('CLOUD_RUN_JOB', 'K_SERVICE', 'GCE_METADATA_HOST'): os.environ.pop(k, None)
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
        self.fake.put('live', 'held/items.json', b'[]')
        found = storage.list_files('live', 'site/')
        self.assertEqual([f.name for f in found], [f'site/img/{i}.jpg' for i in range(8)])
        self.assertEqual(found[5].size, 5)

    def test_an_empty_list_is_empty(self):
        self.assertEqual(storage.list_files('live'), [])

    def test_a_missing_bucket_is_not_an_empty_list(self):
        with self.assertRaises(storage.NotFound): storage.list_files('no-such-bucket')

    def test_names_with_odd_letters_survive(self):
        name = 'site/img/a b+c&d#é%2F?.jpg'
        self.fake.put('waiting', name, b'x')
        self.assertEqual(storage.read('waiting', name)[0], b'x')
        self.assertEqual(storage.copy('waiting', name, 'live', name).name, name)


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
        self.fake.put('waiting', 'run/img/a.jpg', b'photo', 'image/jpeg')
        storage.copy('waiting', 'run/img/a.jpg', 'live', 'site/img/a.jpg')
        self.assertEqual(self.fake.get('live', 'site/img/a.jpg'), b'photo')

    def test_copy_overwrites_only_the_version_it_is_told_to(self):
        self.fake.put('waiting', 'a', b'new')
        g = self.fake.put('live', 'a', b'old')
        with self.assertRaises(storage.Changed): storage.copy('waiting', 'a', 'live', 'a')
        storage.copy('waiting', 'a', 'live', 'a', over=g)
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
    def test_the_collector_can_only_read_and_add_to_waiting(self):
        g = self.fake.put('live', 'a', b'x'); w = self.fake.put('waiting', 'a', b'x')
        self.be('collector')
        storage.read('live', 'a'); storage.list_files('waiting'); storage.create('waiting', 'b', b'x')
        for refused in (lambda: storage.create('live', 'b', b'x'), lambda: storage.replace('live', 'a', b'y', g),
                        lambda: storage.replace('waiting', 'a', b'y', w), lambda: storage.delete('waiting', 'a', w),
                        lambda: storage.copy('waiting', 'a', 'live', 'c'), lambda: storage.list_deleted('live')):
            with self.assertRaises(storage.NotAllowed): refused()
        self.assertEqual((self.fake.names('live'), self.fake.names('waiting')), (['a'], ['a', 'b']))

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
        w = self.fake.put('waiting', 'p', b'photo')
        def lost(op): self.fake.fail(op, status=0, after=True)
        lost('create'); made = storage.create('live', 'a', b'one')
        lost('create'); new = storage.replace('live', 'a', b'two', made.generation)
        self.assertEqual(storage.read('live', 'a'), (b'two', new.generation))
        lost('copy'); storage.copy('waiting', 'p', 'live', 'p')
        lost('delete'); storage.delete('live', 'a', new.generation)
        lost('restore'); storage.restore('live', 'a', made.generation)
        self.assertEqual((self.fake.get('live', 'a'), self.fake.get('live', 'p')), (b'one', b'photo'))
        self.assertEqual(self.fake.live['waiting']['p']['generation'], str(w))

    def test_the_same_when_google_says_not_allowed_because_the_file_exists(self):
        self.be('collector')
        self.fake.fail('create', status=503, after=True)
        self.fake.fail('create', status=403)
        storage.create('waiting', 'a', b'one')
        self.assertEqual(self.fake.get('waiting', 'a'), b'one')

    def test_a_retry_does_not_claim_someone_elses_file(self):
        self.fake.fail('create', status=503)
        self.fake.put('live', 'a', b'theirs')
        with self.assertRaises(storage.Changed): storage.create('live', 'a', b'mine')


class SignIn(StorageCase):
    def test_without_a_credential_it_still_sends_the_request(self):
        self.fake.put('live', 'a', b'x')
        storage.read('live', 'a')
        self.assertEqual(self.fake.auth, [None])

    def test_on_cloud_run_it_uses_the_metadata_token_and_never_prints_it(self):
        os.environ.update(CLOUD_RUN_JOB='collect', GCE_METADATA_HOST=self.fake.metadata_host)
        self.fake.put('live', 'a', b'x')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            storage.read('live', 'a')
            self.fake.fail('read', status=403)
            with self.assertRaises(storage.NotAllowed) as e: storage.read('live', 'a')
        self.assertEqual(set(self.fake.auth), {f'Bearer {TOKEN}'})
        self.assertNotIn(TOKEN, out.getvalue() + str(e.exception) + repr(e.exception))

    def test_goes_through_the_https_proxy(self):
        del os.environ['STORAGE_ENDPOINT']
        for k in list(os.environ):
            if k.lower() in ('no_proxy', 'https_proxy'): del os.environ[k]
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


if __name__ == '__main__': unittest.main()
