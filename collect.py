"""Collects new articles from the feeds in sources.json into content/items.json.

Keeps the headline, link, date, source and one photo per article (a small copy, plus a
larger one for full-screen spots when the site offers it).
Run it again any time: it adds what is new and keeps what it already has, including stories
from sites that are no longer in sources.json.
Set CONTENT_DIR to keep the stories and photos in another folder.
"""
import concurrent.futures as cf, hashlib, html, io, json, os, pathlib, re, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from PIL import Image

ROOT = pathlib.Path(__file__).parent
CONTENT = ROOT / (os.environ.get('CONTENT_DIR') or 'content')
OUT, IMG = CONTENT / 'items.json', CONTENT / 'img'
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

def read(src):
    found = []
    for page in range(1, src['pages'] + 1):
        try: root = ET.fromstring(get(src['feed'] + (f'?paged={page}' if page > 1 else '')))
        except Exception as e: print(f"  {src['name']} page {page}: {e}"); break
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
            found.append(dict(id=hashlib.sha1(link.encode()).hexdigest()[:10], title=TO_WRITE if src.get('own_headline') else title, url=link, source=src['name'],
                              date=parsedate_to_datetime(t('pubDate')).date().isoformat(), kind=kind,
                              rooms=[r for r, p in ROOMS if re.search(p, text, re.I)], photo=img))
        time.sleep(1)
    return found[:src.get('max', 60)]

def larger(u):
    """The same photo at full-screen size, using each site's own address pattern."""
    if '/image/upload//' in u: return u.replace('/image/upload//', '/image/upload/f_jpg,q_75,w_1500/')
    if 'dezeen.com' in u: return re.sub(r'-411x411(\.\w+)$', r'-1233x1233\1', u)
    if 'remodelista.com' in u: return re.sub(r'-\d+x\d+(\.\w+)$', r'\1', u)
    if 'blogger.googleusercontent.com' in u: return re.sub(r'/[swh]\d+[^/]*(/[^/]+)$', r'/s1600\1', u)
    return u

def load(u):
    return Image.open(io.BytesIO(get(u, 1))).convert('RGB')

def thumbs(items):
    """One photo at a time per site, with a pause, so we never lean on anyone's server."""
    ok = []
    for x in items:
        f = IMG / f"{x['id']}.jpg"
        try:
            if f.exists():
                x['w'], x['h'] = Image.open(f).size; ok.append(x); continue
            try: im = load(larger(x['photo']))
            except Exception: im = load(x['photo'].replace('/image/upload//', '/image/upload/f_jpg,q_70,w_760/'))
            if im.width < 400: continue
            if im.width >= 1000:
                big = im.copy(); big.thumbnail((1500, 1500)); x['b'] = 1
                big.save(IMG / f"{x['id']}-big.jpg", quality=75, optimize=True, progressive=True)
            im.thumbnail((760, 1000)); im.save(f, quality=74, optimize=True, progressive=True)
            x['w'], x['h'] = im.size; ok.append(x)
        except Exception as e: print(f"  no photo for {x['title'][:50]!r}: {e}")
        time.sleep(.25)
    return ok

def main():
    IMG.mkdir(parents=True, exist_ok=True)
    have = {x['id']: x for x in json.loads(OUT.read_text())} if OUT.exists() else {}
    sources = json.loads((ROOT / 'sources.json').read_text())
    names = list(dict.fromkeys(s['name'] for s in sources))
    def one(name):  # a site with two feeds is read in one go, so a story in both is added once
        new = {x['id']: x for s in sources if s['name'] == name for x in read(s) if x['id'] not in have}
        return name, thumbs(list(new.values()))
    with cf.ThreadPoolExecutor(len(names)) as ex:
        for name, new in ex.map(one, names):
            print(f'{name}: {len(new)} new'); have.update({x['id']: x for x in new})
    items = sorted(({k: v for k, v in x.items() if k != 'photo'} for x in have.values()), key=lambda x: x['date'], reverse=True)
    OUT.write_text('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in items) + '\n]')
    print(len(items), 'articles in total')

if __name__ == '__main__': main()
