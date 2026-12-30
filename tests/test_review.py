"""Runs review.py against the stand-in for storage, with made-up stories. Run: python3 -m unittest discover tests

After every single request of every run, whatever happens in it, each story in site/items.json must have all its photos.
"""
import contextlib, datetime, io, json, os, pathlib, re, sys, tempfile, unittest
from unittest import mock

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import collect, review, storage
from fake_storage import FakeStorage

ITEMS, REMOVED = 'site/items.json', 'removed.json'
REAL_CALL = storage._call
A, B, C, D, E = ('%010x' % n for n in range(0xa0, 0xa5))


class Killed(BaseException): "The session died."

def day(age): return (review.today() - datetime.timedelta(age)).isoformat()
def small(i): return f'site/img/{i}.jpg'
def big(i): return f'site/img/{i}-big.jpg'
def jpeg(i, large=False):
    out = io.BytesIO(); Image.new('RGB', (80, 60) if large else (40, 30), '#' + i[-3:]).save(out, 'JPEG'); return out.getvalue()
def story(i, age=10, **more):
    return dict(id=i, title=f'Story {i[-1]}', url=f'https://example.com/{i}', source='Design Milk', date=day(age), kind='Makeovers', rooms=['Kitchen'], b=1, w=40, h=30) | more


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self.fake = self.enterContext(FakeStorage(page_size=3))
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, LIVE_BUCKET='live', CONTENT_DIR=str(self.folder), STORAGE_ENDPOINT=self.fake.url('reviewer')))
        self.enterContext(mock.patch('storage.time.sleep'))
        self.enterContext(mock.patch('ssl.SSLContext.load_default_certs'))  # slow, and the stand-in doesn't use HTTPS
        self.enterContext(mock.patch('storage._call', self.call))
        self.before, self.stop_after, self.calls = {}, None, 0
        self.empty()

    # The bucket and the folder

    def empty(self):
        self.fake.add_bucket('live', website='viewer', reviewer='user')
        self.fake.put('live', 'site/', b''); self.fake.put('live', 'site/img/', b'')

    def put(self, name, entries): return self.fake.put('live', name, json.dumps(entries).encode())
    def show(self, *stories, removed=()):
        """Fill the bucket as if these were published before."""
        self.empty()
        for x in stories: self.photos(x)
        self.put(ITEMS, list(stories)); self.put(REMOVED, [dict(id=i, date=day(3), reason='an ad') for i in removed])

    def photos(self, x):
        self.fake.put('live', small(x['id']), jpeg(x['id']))
        if x.get('b'): self.fake.put('live', big(x['id']), jpeg(x['id'], True))

    def save(self, *stories):
        """Fill the local folder."""
        (self.folder / 'img').mkdir(exist_ok=True)
        (self.folder / 'items.json').write_text(json.dumps(stories))
        for x in stories:
            for n, large in ((f"{x['id']}.jpg", False), (f"{x['id']}-big.jpg", True)):
                if re.fullmatch('[0-9a-f]{10}', x['id']): (self.folder / 'img' / n).write_bytes(jpeg(x['id'], large))

    def list(self, name=ITEMS): return json.loads(self.fake.get('live', name)) if name in self.fake.live['live'] else None
    def shown(self): return [x['id'] for x in self.list() or []]
    def removed(self): return [x['id'] for x in self.list(REMOVED) or []]
    def state(self):
        """Everything in the bucket but generations."""
        return {n: d for n, (_, d) in self.fake.files('live').items()}

    # Running it

    def call(self, *args, **kw):
        if self.calls == self.stop_after: raise Killed
        if self.calls in self.before: self.before.pop(self.calls)()
        self.calls += 1
        if args[2].get('alt') == 'media': self.last_read = self.calls
        try: return REAL_CALL(*args, **kw)
        finally:
            if args[0] != 'GET': self.assertNothingHalfDone()

    def assertNothingHalfDone(self):
        try: items = self.list() or []
        except ValueError: return  # a test broke the list on purpose
        for x in items:
            for n in [small(x['id'])] + [big(x['id'])] * bool(x.get('b')): self.assertIn(n, self.fake.live['live'], 'shown without its photo')

    def run_it(self, *args, stop_after=None, before=None):
        """Returns whether it succeeded. self.out is all it printed."""
        self.calls, self.stop_after, self.before = 0, stop_after, before or {}
        out, code = io.StringIO(), 0
        with mock.patch('sys.argv', ['review.py', *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: review.main()
            except SystemExit as e:
                code = e.code
                if isinstance(code, str): print(code)
        self.out = out.getvalue()
        return not code

    def ok(self, *args, **kw): self.assertTrue(self.run_it(*args, **kw), self.out)

    def refused(self, *args, says=(), **kw):
        """It fails without a single change, and says why."""
        before = self.fake.files('live')
        self.assertFalse(self.run_it(*args, **kw), self.out)
        self.assertEqual(self.fake.files('live'), before)
        for s in [says] if isinstance(says, str) else says: self.assertIn(s, self.out)
        self.assertRegex(self.out.strip().splitlines()[-1], '^(Nothing was changed|Check failed)')
        self.assertNotIn('Traceback', self.out)


class Publish(ReviewCase):
    def test_the_first_stories(self):
        self.save(story(A, 20), story(B, 5, focus=0, b=0), story(C, 10, cover=True))
        self.ok('publish', '--all', '--yes')
        self.assertEqual(self.list(), [story(B, 5, focus=0, b=0), story(C, 10, cover=True), story(A, 20)])
        self.assertEqual({n for n in self.fake.names('live') if n.startswith('site/')}, {'site/', 'site/img/', ITEMS, small(A), big(A), small(B), small(C), big(C)})
        self.assertEqual(self.fake.live['live'][small(A)]['contentType'], 'image/jpeg')
        self.assertIn('The website shows 3.', self.out)
        self.ok('check', '--folder', str(self.folder))

    def test_only_the_chosen_ones_newest_first(self):
        self.show(story(D, 1), story(E, 30)); self.save(story(A, 5), story(B), story(C, 40))
        self.ok('publish', C, A, C, '--yes')
        self.assertEqual(self.shown(), [D, A, E, C])

    def test_an_empty_folder_does_not_open_the_website(self):
        self.save(); self.ok('publish', '--all', '--yes')
        self.assertIsNone(self.list())

    def test_it_says_when_it_opens_the_website(self):
        self.save(story(A)); self.ok('publish', '--all'); self.assertIn('opens the website', self.out)
        self.show(story(B)); self.ok('publish', '--all'); self.assertNotIn('opens the website', self.out)

    def test_a_photo_already_there(self):
        self.save(story(A))
        g = self.fake.put('live', small(A), jpeg(A)); self.fake.put('live', big(A), b'from an earlier try')
        self.ok('publish', A, '--yes')
        self.assertEqual(self.fake.live['live'][small(A)]['generation'], str(g))
        self.assertEqual(self.fake.get('live', big(A)), jpeg(A, True))

    def test_a_large_photo_that_is_no_longer_wanted_goes(self):
        self.save(story(A, b=0)); self.fake.put('live', big(A), b'from an earlier try')
        self.ok('publish', A, '--yes')
        self.assertNotIn(big(A), self.fake.names('live'))

    def test_refuses_the_whole_batch_for_one_bad_story(self):
        nan = float('nan')
        for says, bad in {'headline is still to be written': dict(title=collect.TO_WRITE), 'has no headline': dict(title=' '), 'no headline': dict(title=None),
                          "'Remodelista' is not a site": dict(source='Remodelista'), 'None is not a site': dict(source=None), "['x'] is not a site": dict(source=['x']),
                          'over a year old': dict(date=day(collect.MAX_AGE_DAYS + 1)), 'its date is': dict(date='29 December'), 'date is None': dict(date=None),
                          "its date is '20": dict(date=day(-2)), "date is '2026-02-30'": dict(date='2026-02-30'),
                          "its link is 'javascript:": dict(url='javascript:alert(1)'), 'link is None': dict(url=None), "link is 'https://'": dict(url='https://'),
                          "topic is 'All'": dict(kind='All'), "topic is {}": dict(kind={}), "rooms are ['Attic']": dict(rooms=['Attic']), "rooms are 'Kitchen'": dict(rooms='Kitchen'),
                          'rooms are None': dict(rooms=None), 'rooms are [{}]': dict(rooms=[{}]), 'focus is 101': dict(focus=101), "focus is '40'": dict(focus='40'), 'focus is True': dict(focus=True),
                          'focus is None': dict(focus=None), "can't be understood": dict(focus=nan), "b is 'yes'": dict(b='yes'),
                          "cover is 'yes'": dict(cover='yes'), 'cover is 1': dict(cover=1), 'cover is None': dict(cover=None),
                          "can't be a cover": dict(cover=True, b=0),
                          'should be 40 and 30': dict(w=30, h=40), 'w and h are not': dict(w=None), 'broken letter': dict(title='\ud800'), 'id is not 10': dict(id='../../x')}.items():
            with self.subTest(says):
                self.save(story(A), story(B) | bad)
                self.refused('publish', '--all', '--yes', says=says)

    def test_every_problem_is_named(self):
        self.save(story(A, title=collect.TO_WRITE, focus=-1), story(B, kind='Cats'))
        self.refused('publish', '--all', '--yes', says=[A, B, 'still to be written', 'focus is -1', "'Cats'", '3 problems'])

    def test_refuses_an_unusable_photo(self):
        png = io.BytesIO(); Image.new('RGB', (40, 30)).save(png, 'PNG')
        for name in (f'{A}.jpg', f'{A}-big.jpg'):
            for data in (None, b'', b'<html>', jpeg(A)[:-200], png.getvalue()):
                self.save(story(A), story(B)); f = self.folder / 'img' / name
                f.unlink() if data is None else f.write_bytes(data)
                with self.subTest(name, data=data): self.refused('publish', '--all', '--yes', says=name)

    def test_refuses_a_story_that_was_removed_or_is_there_twice_or_unknown(self):
        self.show(removed=[A]); self.save(story(A), story(B))
        self.refused('publish', '--all', '--yes', says=['an ad', A])
        self.save(story(C), story(B), story(C)); self.refused('publish', '--all', '--yes', says=f'{C} is there twice')
        self.refused('publish', B, 'typo', '--yes', says='typo is not in')

    def test_does_not_replace_what_is_shown(self):
        self.show(story(A)); self.save(story(A, title='Another headline'), story(B))
        self.refused('publish', '--all', '--yes', says='with other details')
        self.save(story(A)); (self.folder / 'img' / f'{A}.jpg').write_bytes(jpeg(B))
        self.refused('publish', '--all', '--yes', says='another photo')

    def test_a_site_that_said_yes_is_allowed(self):
        self.save(story(A, source='Yes Blog'))
        with mock.patch('review.ALSO_ALLOWED', ['Yes Blog']): self.ok('publish', A, '--yes')
        self.refused('check', says="'Yes Blog' is not a site")

    def test_a_folder_it_cannot_understand(self):
        self.refused('publish', '--all', '--yes', says="couldn't read")
        for bad in ('', '{}', '[1]', '[{"id": 5}]', '[' * 100000):
            (self.folder / 'items.json').write_text(bad); self.refused('publish', '--all', '--yes', says="can't be understood")

    def test_a_year_old_today_is_still_fine(self):
        self.save(story(A, collect.MAX_AGE_DAYS)); self.ok('publish', A, '--yes'); self.ok('retire', '--yes'); self.assertEqual(self.shown(), [A])

    def test_someone_removes_the_story_meanwhile(self):
        """At any moment: it must never end up shown and removed without an error."""
        self.show(story(D)); self.save(story(A))
        self.ok('publish', A, '--yes'); n, last = self.calls, self.last_read  # its last look at removed.json
        for i in range(n):
            self.show(story(D))
            with self.subTest(i):
                good = self.run_it('publish', A, '--yes', before={i: lambda: self.put(REMOVED, [dict(id=A, date=day(0), reason='asked')])})
                self.assertFalse(self.before)
                if i < last: self.assertFalse(good and A in self.shown(), self.out)
                self.assertEqual(self.removed(), [A])


class Correct(ReviewCase):
    def test_changes_only_what_is_named(self):
        self.show(story(A, focus=20), story(B)); photos = {n: f for n, f in self.fake.files('live').items() if n.endswith('.jpg')}
        self.ok('correct', A, '--headline', ' Écru, "at last" ', '--yes')
        self.assertIn("""the headline of 00000000a0 from 'Story 0' to 'Écru, "at last"'""", self.out)
        self.assertEqual(self.list(), [story(A, focus=20, title='Écru, "at last"'), story(B)])
        self.ok('correct', A, '--rooms', 'Bedroom', 'Living room', '--topic', 'Home tours', '--focus', '33.5', '--cover', '--yes')
        now = story(A, focus=33.5, title='Écru, "at last"', rooms=['Bedroom', 'Living room'], kind='Home tours', cover=True)
        self.assertEqual(self.list(), [now, story(B)])
        self.ok('correct', A, '--rooms', 'none', '--focus', 'none', '--no-cover', '--yes'); del now['focus'], now['cover']
        self.assertEqual(self.list(), [now | dict(rooms=[]), story(B)])
        self.assertEqual({n: f for n, f in self.fake.files('live').items() if n.endswith('.jpg')}, photos)
        self.ok('correct', A, '--focus', '0', '--yes'); self.assertEqual(self.list()[0]['focus'], 0); self.ok('check')

    def test_refusals(self):
        self.show(story(A), story(D, b=0), story(E, w=30, h=40), removed=[B])
        for says, args in {'still to be written': ('--headline', collect.TO_WRITE), "topic is 'All'": ('--topic', 'All'), "rooms are ['Attic']": ('--rooms', 'Attic'),
                           "['none', 'Kitchen']": ('--rooms', 'none', 'Kitchen'), 'focus is 101': ('--focus', '101'), 'focus is -1': ('--focus=-1',)}.items():
            with self.subTest(says): self.refused('correct', A, *args, '--yes', says=says)
        self.refused('correct', D, '--cover', '--yes', says="can't be a cover")
        self.refused('correct', E, '--cover', '--yes', says="can't be a cover")
        self.refused('correct', C, '--focus', '5', '--yes', says=f'{C} is not on the website')
        self.refused('correct', B, '--focus', '5', '--yes', says=f'{B} was removed')
        before = self.fake.files('live')
        for args in ((), ('--headline', ' '), ('--focus', 'left'), ('--focus', 'nan'), ('--rooms',), ('--url', 'https://example.com/x'), ('--source', 'Dezeen'), ('--date', day(1))):
            with self.subTest(args): self.assertFalse(self.run_it('correct', A, *args, '--yes')); self.assertEqual(self.fake.files('live'), before)

    def test_set_cover_makes_sole_cover_and_refuses_invalid(self):
        self.show(story(A, cover=True), story(B), story(D, b=0), story(E, w=30, h=40), removed=[C])
        self.ok('cover', B, '--yes')
        self.assertEqual([x.get('cover') for x in self.list()[:2]], [None, True])
        self.ok('cover', B, '--yes')
        self.assertIn('already the cover', self.out)
        self.refused('cover', D, '--yes', says="can't be a cover")
        self.refused('cover', E, '--yes', says="can't be a cover")
        self.refused('cover', C, '--yes', says=f'{C} was removed')
        self.ok('check')

    def moments(self):
        """Every moment of a correction at which someone else can step in."""
        self.show(story(A), story(B)); self.ok('correct', A, '--headline', 'Mine', '--yes'); n, self.last_look = self.calls, self.last_read
        for i in range(n):
            self.show(story(A), story(B))
            with self.subTest(i): yield i

    def correct_while(self, i, theirs):
        good = self.run_it('correct', A, '--headline', 'Mine', '--yes', before={i: theirs}); self.assertFalse(self.before); return good

    def test_someone_changes_another_field_meanwhile(self):
        for i in self.moments():
            self.assertTrue(self.correct_while(i, lambda: self.put(ITEMS, [x | dict(focus=9) for x in self.list()])), self.out)
            self.assertEqual(self.list(), [story(A, focus=9, title='Mine'), story(B, focus=9)])

    def test_someone_changes_the_same_field_meanwhile(self):
        stopped = 0
        for i in self.moments():
            if not self.correct_while(i, lambda: self.put(ITEMS, [story(A, title='Theirs'), story(B)])):
                stopped += 1; self.assertIn("someone else changed its headline to 'Theirs'", self.out); self.assertEqual(self.list()[0]['title'], 'Theirs')
        self.assertGreater(stopped, 0)

    def test_someone_removes_the_story_meanwhile(self):
        def theirs(): self.put(REMOVED, [dict(id=A, date=day(0), reason='asked')]); self.put(ITEMS, [story(B)])
        for i in self.moments():
            good = self.correct_while(i, theirs)
            self.assertEqual(good, i >= self.last_look, self.out)  # after its last look at the lists it can't know
            if not good: self.assertIn(f'{A} was removed', self.out)
            self.assertEqual((self.shown(), self.removed()), ([B], [A]))


class Remove(ReviewCase):
    def test_turn_down(self):
        self.show(story(D), removed=[E]); self.save(story(A), story(B))
        self.ok('turn-down', A, '--reason', 'a mockup', '--yes')
        self.assertEqual(self.list(REMOVED)[1], dict(id=A, date=day(0), reason='a mockup'))
        self.assertEqual((self.removed(), self.shown()), ([E, A], [D]))

    def test_turn_down_before_there_is_any_list(self):
        self.save(story(A)); self.ok('turn-down', A, '--reason', 'an ad', '--yes')
        self.assertEqual((self.removed(), self.list()), ([A], None))

    def test_turn_down_clears_photos_of_a_publish_that_stopped(self):
        self.show(); self.save(story(A)); self.photos(story(A))
        self.ok('turn-down', A, '--reason', 'an ad', '--yes'); self.ok('check')

    def test_turn_down_refuses_shown_and_unknown_stories(self):
        self.show(story(A)); self.save(story(A), story(B))
        self.refused('turn-down', A, B, '--reason', 'x', '--yes', says='Use take-down')
        self.refused('turn-down', B, 'typo', '--reason', 'x', '--yes', says='typo is not in')
        for reason in ([], ['--reason', ' ']): self.assertFalse(self.run_it('turn-down', B, '--yes', *reason))

    def test_retire(self):
        self.show(story(A, 365), story(B, 366), story(C, 900), removed=[E])
        self.ok('retire', '--yes')
        self.assertEqual((self.shown(), self.removed()), ([A], [E, B, C]))
        self.assertEqual(self.list(REMOVED)[1]['reason'], 'over a year old')
        self.ok('check')

    def test_take_down_stories(self):
        self.show(story(A), story(B), story(C)); self.ok('take-down', A, C, '--reason', 'the site asked', '--yes')
        self.assertEqual((self.shown(), self.removed()), ([B], [A, C])); self.ok('check')

    def test_take_down_a_site(self):
        self.show(story(A), story(B, source='The Design Chaser'), story(C))
        self.ok('take-down', '--site', 'Design Milk', '--reason', 'it asked', '--yes')
        self.assertEqual((self.shown(), self.removed()), ([B], [A, C])); self.ok('check')
        self.ok('take-down', '--site', 'Design Milk', '--reason', 'it asked', '--yes')
        self.assertIn('take Design Milk out of sources.json', self.out.strip().splitlines()[-1])
        self.refused('take-down', '--site', 'design milk', '--reason', 'x', '--yes', says=['The Design Chaser', "'design milk'"])

    def test_photos_someone_else_is_about_to_publish_stay(self):
        self.show(story(A), story(B)); self.photos(story(C))
        self.ok('take-down', A, '--reason', 'x', '--yes'); self.assertIn(small(C), self.fake.names('live'))

    def test_take_down_the_last_story_leaves_an_empty_list(self):
        self.show(story(A)); self.ok('take-down', A, '--reason', 'x', '--yes'); self.assertEqual(self.list(), [])

    def test_take_down_an_unknown_story(self):
        self.show(story(A)); self.refused('take-down', A, B, '--reason', 'x', '--yes', says=f'{B} is not on the website')

    def test_take_down_clears_leftover_photos(self):
        self.show(story(A)); self.photos(story(B)); self.refused('check', says='left over')
        self.ok('take-down', B, '--reason', 'never shown', '--yes'); self.ok('check')

    def test_a_story_published_meanwhile_from_the_same_site(self):
        self.show(story(A)); extra = story(B)
        def publish(): self.photos(extra); self.put(ITEMS, [story(A), extra])
        args = 'take-down', '--site', 'Design Milk', '--reason', 'x', '--yes'
        self.assertFalse(self.run_it(*args, before={5: publish})); self.assertIn('Run the same command again', self.out)
        self.ok(*args); self.assertEqual(self.shown(), []); self.ok('check')

    def test_a_list_that_never_stops_changing(self):
        self.show(story(A))
        with mock.patch('storage.replace', side_effect=storage.Changed('no')):
            self.assertFalse(self.run_it('take-down', A, '--reason', 'x', '--yes'))
        self.assertIn('keeps changing', self.out); self.assertEqual((self.shown(), self.removed()), ([A], []))


class Restore(ReviewCase):
    def version(self, name, n=-1): return str([f for f in self.fake.deleted['live'] if f['name'] == name][n]['generation'])
    def back(self, name, n=-1): return 'restore', name, '--version', self.version(name, n), '--yes'

    def test_lists_the_versions(self):
        self.show(story(A)); self.put(ITEMS, []); self.put(ITEMS, [story(A)])
        self.ok('restore', ITEMS); self.assertEqual(self.out.count('--version '), 2)
        self.refused('restore', ITEMS, '--yes', says='choose one'); self.refused('restore', ITEMS, '--version', '1', '--yes', says='version 1')
        self.refused('restore', small(A), says='no deleted')

    def test_undo_a_bad_change_to_the_list(self):
        self.save(story(A), story(B)); self.ok('publish', '--all', '--yes'); good = self.fake.get('live', ITEMS)
        self.fake.put('live', ITEMS, b'oops')
        args = self.back(ITEMS); self.ok(*args); self.assertEqual(self.fake.get('live', ITEMS), good)
        self.ok(*args); self.assertIn('already is that version', self.out); self.assertEqual(self.fake.get('live', ITEMS), good)

    def test_a_deleted_list_comes_back_with_its_photos(self):
        self.save(story(A), story(B)); self.ok('publish', '--all', '--yes'); before = self.state()
        for n in (ITEMS, small(A), big(B)): storage.delete('live', n, int(self.fake.live['live'][n]['generation']))
        self.ok(*self.back(ITEMS)); self.assertEqual(self.state(), before)

    def test_refuses_to_bring_back_a_removed_story(self):
        self.save(story(A), story(B), story(C)); self.ok('publish', '--all', '--yes')
        self.ok('take-down', A, B, '--reason', 'asked', '--yes')
        self.refused(*self.back(ITEMS), says=[A, B, REMOVED]); self.assertNotIn(C, self.out)
        self.refused('restore', small(A), '--version', self.version(small(A)), '--yes', says='no story on the website uses')

    def test_undo_a_mistaken_take_down(self):
        self.save(story(D)); self.ok('turn-down', D, '--reason', 'an ad', '--yes')
        self.save(story(A), story(B)); self.ok('publish', '--all', '--yes'); before = {k: v for k, v in self.state().items() if not k.startswith('old')}
        self.ok('take-down', A, '--reason', 'by mistake', '--yes')
        self.ok(*self.back(REMOVED)); self.assertIn(f'Forget that {A} was removed', self.out)
        self.ok(*self.back(ITEMS)); self.ok('check')
        self.assertEqual({k: v for k, v in self.state().items() if not k.startswith('old')}, before)

    def test_refuses_an_old_list_with_other_problems(self):
        self.save(story(A)); self.ok('publish', A, '--yes'); args = None
        self.put(ITEMS, []); args = self.back(ITEMS)
        with mock.patch('review.allowed', lambda: []): self.refused(*args, says='not a site we may show')
        del self.fake.live['live'][small(A)]; self.refused(*args, says=f"{small(A)} is gone")

    def test_refuses_a_list_nobody_saved_a_copy_of(self):
        self.show(story(A)); self.put(ITEMS, []); self.refused(*self.back(ITEMS), says='no copy')

    def test_refuses_old_notes_about_a_story_that_is_shown(self):
        self.save(story(A)); self.ok('turn-down', A, '--reason', 'x', '--yes'); self.put(REMOVED, []); self.ok('publish', A, '--yes')
        self.refused(*self.back(REMOVED), says=A)

    def test_a_photo_and_a_folder_file(self):
        self.show(story(A)); self.fake.put('live', small(A), b'wrong'); self.fake.bury('live', 'site/img/')
        self.ok(*self.back(small(A))); self.ok(*self.back('site/img/')); self.ok('check'); self.assertEqual(self.fake.get('live', small(A)), jpeg(A))

    def test_saved_copies_go_when_they_can_no_longer_be_restored(self):
        self.save(story(A), story(B), story(C)); self.ok('publish', A, '--yes'); self.ok('publish', B, '--yes')
        live, gone = self.fake.live['live'], [f for f in self.fake.deleted['live'] if f['name'] == ITEMS]
        for n in [n for n in live if n.startswith('old-lists/')]: live[n.replace(day(0), day(100))] = {**live.pop(n), 'name': n.replace(day(0), day(100))}
        self.ok('publish', C, '--yes'); self.assertEqual(len([n for n in live if n.startswith('old-lists/')]), 3)
        self.fake.deleted['live'].clear()
        self.save(story(D)); self.ok('publish', D, '--yes'); self.assertIn('can no longer be restored', self.out)
        self.assertEqual(len([n for n in live if n.startswith('old-lists/')]), 2)  # the one shown and the one before it


class Check(ReviewCase):
    def test_all_well(self):
        self.show(story(A), story(B, b=0), removed=[C]); self.ok('check')
        self.assertIn('2 stories, 3 photos, 1 noted', self.out)
        self.empty(); self.ok('check')

    def test_each_fault(self):
        def bucket(*stories, removed=()): return lambda: self.show(*stories, removed=removed)
        def gone(n):
            def do(): self.show(story(A)); del self.fake.live['live'][n]
            return do
        def extra(n):
            def do(): self.show(story(A)); self.fake.put('live', n, b'x')
            return do
        for says, prepare in {'missing': gone(big(A)), 'is empty': lambda: (self.show(story(A)), self.fake.put('live', small(A), b'')), f'{small(B)} is left over': extra(small(B)), 'site/img/x.png is left over': extra('site/img/x.png'),
                              'Dezeen': bucket(story(A, source='Dezeen')), 'over a year old': bucket(story(A, 366)), 'also in removed.json': bucket(story(A), removed=[A]),
                              'still to be written': bucket(story(A, title=collect.TO_WRITE)), 'there twice': bucket(story(A), story(A)), "topic is 'x'": bucket(story(A, kind='x')),
                              'folder file site/img/ is missing': gone('site/img/')}.items():
            with self.subTest(says): prepare(); self.refused('check', says=says)

    def test_against_a_folder(self):
        self.show(story(A), story(B)); self.save(story(A), story(B)); here = 'check', '--folder', str(self.folder)
        self.ok(*here); self.assertIn('is the same as in', self.out)
        self.fake.put('live', big(B), b'other'); self.refused(*here, says=f'{big(B)} is not the photo')
        self.show(story(A), story(B)); self.save(story(A), story(B, title='x')); self.refused(*here, says='details differ')
        self.save(story(A)); self.refused(*here, says=f'{B} is on the website but not in')
        self.save(story(A), story(B), story(C)); self.refused(*here, says=f'not on the website')
        self.save(story(A), story(B)); (self.folder / 'img' / f'{A}.jpg').unlink(); self.refused(*here, says=f'{A}.jpg is not in')

    def test_it_only_reads(self):
        self.show(story(A)); self.save(story(A)); os.environ['STORAGE_ENDPOINT'] = self.fake.url('website')
        self.ok('check', '--folder', str(self.folder)); self.assertLessEqual({op for _, op, *_ in self.fake.log}, {'list', 'read'})


class EveryCommand(ReviewCase):
    """Every changing command from the same start: A and B shown, C too old, D and E new, and undo of an emptied list."""
    COMMANDS = {'publish': ('publish', D, E, '--yes'), 'correct': ('correct', A, '--headline', 'A true one', '--topic', 'DIY', '--rooms', 'none', '--focus', '30', '--cover', '--yes'), 'turn-down': ('turn-down', D, '--reason', 'an ad', '--yes'), 'retire': ('retire', '--yes'),
                'take-down': ('take-down', A, B, '--reason', 'asked', '--yes'), 'a site': ('take-down', '--site', 'Design Milk', '--reason', 'asked', '--yes'),
                'restore': ('restore', ITEMS, '--version', '?', '--yes'), 'restore notes': ('restore', REMOVED, '--version', '?', '--yes'), 'restore photo': ('restore', small(A), '--version', '?', '--yes')}

    def start(self, name):
        shown = [story(A), story(B, 20, source='The Design Chaser'), story(C, 400)]
        self.show(*shown); self.save(story(D, 1), story(E, 2))
        args = list(self.COMMANDS[name])
        def saved(what, entries):
            data = json.dumps(entries).encode(); g = self.fake.put('live', what, data)
            self.fake.put('live', f'old-lists/{day(0)}-{review.hexed(storage._md5(data))}.json', data); return g
        def lose(n): self.fake.bury('live', n)
        if name == 'restore': g = saved(ITEMS, shown); self.put(ITEMS, []); lose(small(A)); lose(big(B))
        if name == 'restore notes': g = saved(REMOVED, []); self.put(REMOVED, [dict(id=E, date=day(0), reason='a slip')])
        if name == 'restore photo': g = int(self.fake.live['live'][small(A)]['generation']); self.fake.put('live', small(A), b'wrong')
        if '?' in args: args[args.index('?')] = str(g)
        return args

    def each(self):
        for name in self.COMMANDS:
            args = self.start(name); start = self.state(); self.ok(*args); end = self.state()
            self.assertNotEqual(start, end)
            with self.subTest(name): yield name, args, self.calls, end

    def test_a_stop_after_any_request_is_finished_by_running_it_again(self):
        for name, _, n, end in self.each():
            for i in range(n):
                with self.subTest(stopped_after=i):
                    args = self.start(name)
                    with self.assertRaises(Killed): self.run_it(*args, stop_after=i)
                    self.assertNothingHalfDone()
                    self.ok(*args); self.assertEqual(self.state(), end)

    def test_an_error_at_any_request_is_reported_and_finished_by_running_it_again(self):
        for name, _, n, end in self.each():
            for i in range(n):
                with self.subTest(failed_at=i):
                    args = self.start(name)
                    def broken(): raise storage.StorageError("couldn't reach it")
                    self.assertFalse(self.run_it(*args, before={i: broken}))
                    self.assertRegex(self.out.strip().splitlines()[-1], "^(Nothing was changed|Stopped partway).*couldn't reach it")
                    self.ok(*args); self.assertEqual(self.state(), end)

    def test_twice_changes_nothing(self):
        for name, args, _, _ in self.each():
            before = self.fake.files('live'); self.ok(*args); self.assertEqual(self.fake.files('live'), before); self.assertIn('Nothing to change', self.out)

    def test_without_yes_it_only_looks_and_says_what_it_would_do(self):
        for name in self.COMMANDS:
            args = self.start(name)[:-1]; before, self.fake.log[:] = self.fake.files('live'), []
            with self.subTest(name):
                self.ok(*args); self.assertEqual(self.fake.files('live'), before)
                self.assertLessEqual({op for _, op, *_ in self.fake.log}, {'list', 'read'})
                self.assertIn('Nothing was changed. Add --yes', self.out); self.assertGreater(len(self.out.splitlines()), 1)

    def test_someone_who_may_only_read(self):
        for name in self.COMMANDS:
            args = self.start(name)
            with self.subTest(name), mock.patch.dict(os.environ, STORAGE_ENDPOINT=self.fake.url('website')):
                before = self.fake.files('live'); self.assertFalse(self.run_it(*args))
                self.assertEqual(self.fake.files('live'), before); self.assertIn('403', self.out)

    def test_someone_elses_change_at_any_moment_is_never_lost(self):
        """They publish X and turn Y down. Undoing a list may only refuse, or say it goes back to an older one."""
        X, Y = 'f' * 10, 'e' * 10
        def theirs():
            self.photos(story(X, 3, source='Coco Lapine Design'))
            self.put(ITEMS, self.list() + [story(X, 3, source='Coco Lapine Design')]); self.put(REMOVED, self.list(REMOVED) + [dict(id=Y, date=day(0), reason='theirs')])
        for name, _, n, _ in self.each():
            for i in range(n):
                args = self.start(name)
                with self.subTest(changed_before=i):
                    good = self.run_it(*args, before={i: theirs}); self.assertFalse(self.before)
                    if name not in ('restore', 'restore notes'): self.assertTrue(good, self.out)
                    if name != 'restore' or not good: self.assertIn(X, self.shown())
                    if name != 'restore notes' or not good: self.assertIn(Y, self.removed())
                    self.assertFalse(set(self.shown()) & set(self.removed()) - {C})

    def test_a_list_it_cannot_understand_stops_it(self):
        for name in self.COMMANDS:
            for what in (ITEMS, REMOVED):
                if (name, what) in (('restore', ITEMS), ('restore notes', REMOVED), ('restore photo', REMOVED)): continue
                for bad in (b'', b'{}', b'[{"title": "x"}]', b'\xff', b'[{"id": "x"}' ):
                    args = self.start(name); self.fake.put('live', what, bad)
                    with self.subTest(name, what=what, bad=bad): self.refused(*args, says="can't be understood")

    def test_a_wrong_bucket_name(self):
        for name in self.COMMANDS:
            args = self.start(name)
            with self.subTest(name), mock.patch.dict(os.environ, LIVE_BUCKET='typo'): self.refused(*args, says='404')


class Page(unittest.TestCase):
    def test_topics_and_rooms_are_the_pages(self):
        page = (ROOT / 'site/index.html').read_text()
        self.assertEqual(set(re.findall(r"'([^']+)'", re.search(r'const KINDS=\[(.*?)\]', page)[1])), {'All', *review.KINDS})
        self.assertEqual({a or b for a, b in re.findall(r"(?:'([^']+)'|(\w+)):'[0-9a-f]{10}'", re.search(r'const ROOMS=\{(.*?)\}', page)[1])}, set(review.ROOMS))


if __name__ == '__main__': unittest.main()
