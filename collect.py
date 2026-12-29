"""Collects new articles from the feeds in sources.json into content/items.json.

Keeps the headline, link, date, source and one photo per article (a small copy, plus a
larger one for full-screen spots when the site offers it).
Run it again any time: it adds what is new and keeps what it already has, including stories
from sites that are no longer in sources.json.
Set CONTENT_DIR to keep the stories and photos in another folder.

With LIVE_BUCKET and WAITING_BUCKET set it is the scheduled job instead: it saves only stories that aren't in
Google Cloud Storage yet, in a new folder in the waiting bucket, and ends with an error if a feed failed.
"""
import concurrent.futures as cf, datetime, hashlib, html, io, json, os, pathlib, re, secrets, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from PIL import Image
import storage

ROOT = pathlib.Path(__file__).parent
UA = {'User-Agent': 'Mozilla/5.0 (compatible; FeedReader/1.0)'}

SKIP_TAGS = {'personal posts', 'subscriber only', 'promotions', 'sponsored', 'gift guides', 'gifts', 'hotels', 'restaurants',
             'bars', 'offices', 'retail', 'commercial', 'automotive design', 'yearly reviews', 'design travel', 'travel', 'shops',
             'hotels, lodgings & restaurants', 'restaurant design', 'bar design', 'instagram', 'product catalog'}
SKIP_TITLE = re.compile(r'chatgpt|\bwrapped 20\d\d|black friday|cyber monday|gift|podcast|instagram|hotel|restaurant|holiday wishes|giveaway|\binsiders?\b|\bsales?\b|\bdeals?\b|'
                        r'most-read|most-shared|office|sauna|hospital|grief|surgery|\bcafe\b|\bbar\b|christmas|menorah|ornament|festive|advent|thanksgiving|lodging|cinema|showroom|\$\d|amazon|sam’s club|editor-loved|driveway|doctor|barbie|marketing ploy|neurodiverse|billiard|student|skywalker|photos, and', re.I)
# A paid post that says so in its text, not its tags.
PAID = re.compile(r'(post|article|story) is (kindly )?sponsored|sponsored post|paid partnership', re.I)
# Titles are checked against these first; the first match wins.
KINDS = [
    ('DIY', r'\bdiy\b|how to|\bhacks?\b|home projects|upholster|(i|she|he|they) (made|built|painted|tiled|put)\b|tutorial|paint project'),
    ('Makeovers', r'before (&|and) after|makeover|\bremodel(s|ed|ing)?\b|renovat|transforms?\b|\breno\b|conversion|revamp|overhaul|\brestor|\brescue|updates? (her|his|their|historic)|once “'),
    ('Home tours', r'house tour|home tour|house tours|residential|kitchen of the week|apartments?\b|townhouse|guesthouse|penthouse|pied-|cottage|\bloft\b|\bhouse\b|\bhomes?\b|brownstone|\brental\b'),
    ('Products', r'10 easy pieces|product discover|furniture|home furnishings|lighting|\bikea finds|\btiles?\b|collections?\b|object of desire|new & noteworthy'),
]
# If the title says nothing, the site's own tags decide.
TAGS = [('Makeovers', r'before & after|remodel & renovation|renovations'), ('Home tours', r'house tours?|kitchen of the week|residential'),
        ('Products', r'10 easy pieces|product discover|furniture|home furnishings|lighting')]
ROOMS = [('Kitchen', r'kitchen|pantry'), ('Bathroom', r'bath(room)?s?\b|shower|powder room'), ('Living room', r'living room|sofa|fireplace'),
         ('Bedroom', r'bedroom|headboard|bedding|\bbeds?\b'), ('Dining room', r'dining|breakfast room'), ('Outdoor', r'garden|patio|outdoor|backyard|porch|deck\b')]

# For sites whose text we may not copy ("own_headline" in sources.json). A person writes the real one at review.
TO_WRITE = '[Write our own headline]'

def get(url, tries=2):
    url = urllib.parse.quote(html.unescape(url), safe=":/?&=%,+@~#;")
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                return r.read()
        except Exception:
            if i == tries - 1: raise
            time.sleep(2)

def photo(raw, item):
    for el in item.iter():
        tag = el.tag.split('}')[-1]
        if tag in ('content', 'thumbnail', 'enclosure', 'image_link'):
            u = el.get('url') or (el.text or '').strip()
            if u.startswith('http') and not re.search(r'gravatar|/s72-', u): return u  # /s72-: Blogger's tiny preview
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', raw)
    return m and html.unescape(m[1])

def read(src, failed):
    """The feed's stories. A page that can't be read is added to failed, unless the feed simply has no more pages."""
    found = []
    for page in range(1, src['pages'] + 1):
        try:
            for x in stories(src, ET.fromstring(get(src['feed'] + (f'?paged={page}' if page > 1 else '')))): found.append(x)
        except Exception as e:
            print(f"  {src['name']} page {page}: {e}")
            if not (page > 1 and isinstance(e, urllib.error.HTTPError) and e.code == 404): failed.append(f"{src['name']} ({src['feed']}, page {page}: {e})")
            break
        time.sleep(1)
    return found[:src.get('max', 60)]

def stories(src, root):
    for it in root.iter('item'):
        t = lambda k: (it.findtext(k) or '').strip()
        title, tags = html.unescape(t('title')), [html.unescape(c.text or '').strip() for c in it.findall('category')]
        low = {x.lower() for x in tags}
        if low & SKIP_TAGS or SKIP_TITLE.search(title): continue
        if src.get('title_only') and not re.search(src['title_only'], title, re.I): continue
        if src.get('only') and not low & {x.lower() for x in src['only']}: continue
        raw = html.unescape(ET.tostring(it, 'unicode'))
        img = photo(raw, it)
        if not img or PAID.search(raw): continue
        link = t('link').split('?')[0]
        text = ' | '.join([title] + tags)
        kind = next((k for k, p in KINDS if re.search(p, title, re.I)), None) or src.get('default') \
            or next((k for k, p in TAGS if re.search(p, text, re.I)), 'Decorating')
        yield dict(id=hashlib.sha1(link.encode()).hexdigest()[:10], title=TO_WRITE if src.get('own_headline') else title, url=link, source=src['name'],
                   date=parsedate_to_datetime(t('pubDate')).date().isoformat(), kind=kind,
                   rooms=[r for r, p in ROOMS if re.search(p, text, re.I)], photo=img)

def larger(u):
    """The same photo at full-screen size, using each site's own address pattern."""
    if '/image/upload//' in u: return u.replace('/image/upload//', '/image/upload/f_jpg,q_75,w_1500/')
    if 'dezeen.com' in u: return re.sub(r'-411x411(\.\w+)$', r'-1233x1233\1', u)
    if 'remodelista.com' in u: return re.sub(r'-\d+x\d+(\.\w+)$', r'\1', u)
    if 'blogger.googleusercontent.com' in u: return re.sub(r'/[swh]\d+[^/]*(/[^/]+)$', r'/s1600\1', u)
    return u

def load(u):
    return Image.open(io.BytesIO(get(u, 1))).convert('RGB')

def thumbs(items, img):
    """One photo at a time per site, with a pause, so we never lean on anyone's server."""
    ok = []
    for x in items:
        f = img / f"{x['id']}.jpg"
        try:
            if f.exists():
                x['w'], x['h'] = Image.open(f).size; ok.append(x); continue
            try: im = load(larger(x['photo']))
            except Exception: im = load(x['photo'].replace('/image/upload//', '/image/upload/f_jpg,q_70,w_760/'))
            if im.width < 400: continue
            if im.width >= 1000:
                big = im.copy(); big.thumbnail((1500, 1500)); x['b'] = 1
                big.save(img / f"{x['id']}-big.jpg", quality=75, optimize=True, progressive=True)
            im.thumbnail((760, 1000)); im.save(f, quality=74, optimize=True, progressive=True)
            x['w'], x['h'] = im.size; ok.append(x)
        except Exception as e: print(f"  no photo for {x['title'][:50]!r}: {e}")
        time.sleep(.25)
    return ok

def collect(have, img):
    """The stories whose ids aren't in have, by id, with their photos saved in img, and the feeds that failed."""
    sources, found, failed = json.loads((ROOT / 'sources.json').read_text()), {}, []
    names = list(dict.fromkeys(s['name'] for s in sources))
    def one(name):  # a site with two feeds is read in one go, so a story in both is added once
        new = {x['id']: x for s in sources if s['name'] == name for x in read(s, failed) if x['id'] not in have}
        return name, thumbs(list(new.values()), img)
    with cf.ThreadPoolExecutor(len(names)) as ex:
        for name, new in ex.map(one, names):
            print(f'{name}: {len(new)} new'); found.update({x['id']: x for x in new})
    return found, failed

def listing(items):
    items = sorted(({k: v for k, v in x.items() if k != 'photo'} for x in items), key=lambda x: x['date'], reverse=True)
    return '[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in items) + '\n]'

def run_local():
    content = ROOT / (os.environ.get('CONTENT_DIR') or 'content')
    out, img = content / 'items.json', content / 'img'
    img.mkdir(parents=True, exist_ok=True)
    have = {x['id']: x for x in json.loads(out.read_text())} if out.exists() else {}
    have.update(collect(have, img)[0])
    out.write_text(listing(have.values()))
    print(len(have), 'articles in total')

def known(live, waiting):
    """The ids of every story we already have or turned down. Stops the run if a list is there but can't be read."""
    storage.list_files(live, 'rejected.json')  # fails if the bucket's name is wrong, which would look like missing lists
    lists = [(live, 'site/items.json'), (live, 'held/items.json'), (live, 'rejected.json')]
    # A run's folder counts only once its items.json is there.
    lists += [(waiting, f.name) for f in storage.list_files(waiting) if re.fullmatch(r'[^/]+/items\.json', f.name)]
    ids = set()
    for bucket, name in lists:
        try: data = storage.read(bucket, name)[0]
        except storage.NotFound: print(f'{name} is not there yet'); continue
        try:
            entries = json.loads(data)
            new = [x if isinstance(x, str) else x['id'] for x in entries]
            if not isinstance(entries, list) or not all(isinstance(i, str) for i in new): raise ValueError('not a list of stories or ids')
        except (ValueError, TypeError, KeyError) as e: raise storage.StorageError(f"{name} can't be understood: {e!r}") from None
        ids.update(new)
    return ids

def run_job(live, waiting):
    have = known(live, waiting)
    print(len(have), 'stories to skip')
    with tempfile.TemporaryDirectory() as tmp:
        new, failed = collect(have, pathlib.Path(tmp))
        if new:
            folder = f'{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d}-{secrets.token_hex(4)}'
            try:
                for x in new.values():
                    for f in [f"{x['id']}.jpg"] + [f"{x['id']}-big.jpg"] * ('b' in x):
                        storage.create(waiting, f'{folder}/img/{f}', pathlib.Path(tmp, f).read_bytes(), 'image/jpeg')
                storage.create(waiting, f'{folder}/items.json', listing(new.values()).encode(), 'application/json')  # last: it marks the folder as finished
            except storage.StorageError as e:
                sys.exit('; '.join([f'Upload failed, {folder} is unfinished: {e}'] + [f'Feed failed: {f}' for f in failed]))
            print(f'{len(new)} new stories saved in {folder}')
        else: print('Nothing new, so no folder was written')
    if failed: sys.exit('Feed failed: ' + '; '.join(failed))

def main():
    live, waiting = os.environ.get('LIVE_BUCKET'), os.environ.get('WAITING_BUCKET')
    if not live and not waiting: run_local()
    elif not live or not waiting: sys.exit('Set both LIVE_BUCKET and WAITING_BUCKET, or neither.')
    else:
        try: run_job(live, waiting)
        except storage.StorageError as e: sys.exit(f'Stopped before collecting: {e}')

if __name__ == '__main__': main()
