"""Collects the newest videos from the Instagram creators in channels.txt into site/instagram.json.

Uses Meta's official Business Discovery API, so it only sees business and creator accounts.
The access key is read from the INSTAGRAM_TOKEN setting or from a private .env file here, which git
ignores. In a Claude cloud session it is added to requests outside this program instead. Each run rebuilds a creator's list, so deleted posts disappear here too.
"""
import io, json, os, pathlib, re, urllib.error, urllib.parse, urllib.request
import concurrent.futures as cf
from PIL import Image
from collect import KINDS, ROOMS

ROOT = pathlib.Path(__file__).parent
OUT, IMG = ROOT / 'site/instagram.json', ROOT / 'site/img'
if (ROOT / '.env').exists():
    for line in (ROOT / '.env').read_text().splitlines():
        name, eq, value = line.partition('=')
        if eq and not line.startswith('#'): os.environ.setdefault(name.strip(), value.strip().strip('"\''))
API = os.environ.get('GRAPH_URL', 'https://graph.facebook.com/v27.0')
PER_CREATOR = 8  # new videos per creator; hand-checked ones are always kept
# Videos checked by hand, with a clear headline. Anything up to the 'reviewed' date that isn't listed was left out on purpose.
PICKS = json.loads((ROOT / 'picks.json').read_text())
FIELDS = 'username,name,media.limit(80){id,caption,media_type,permalink,thumbnail_url,timestamp}'
SKIP = re.compile(r'^\W*ad\b|#ad\b|partner\b|#sponsored|#gifted|paid partnership|giveaway|discount code|use code\b|% off|\bsales?\b(?! price)|\bpromo|link in (my )?bio to shop|\bLTK\b|comment \W?\w+\W? (and|for|to)\b|gift guide|new episode|premieres?|tune in|podcast', re.I)
HOME = re.compile(r'\b(home|house|apartment|cottage|cabin|condo|loft|room|bedroom|kitchen|bath(room)?|patio|porch|garden|backyard|laundry|closet|pantry|entryway|hallway|stair\w*|fireplace|cabinets?|tiles?|wallpaper|paint(ed|ing)?|renovat\w+|remodel\w*|makeover|reno|DIY|decor\w*|furniture|sofa|interior\w*|rug|curtains?|drywall|floor\w*)\b', re.I)

def ask(path, **params):
    req = urllib.request.Request(f'{API}/{path}?{urllib.parse.urlencode(params)}')
    if os.environ.get('INSTAGRAM_TOKEN'): req.add_header('Authorization', 'Bearer ' + os.environ['INSTAGRAM_TOKEN'])
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        try: why = json.loads(e.read())['error']; why = why.get('error_user_msg') or why['message']
        except Exception: why = str(e)
        raise RuntimeError(why) from None

SMALL = {'a', 'an', 'and', 'the', 'on', 'in', 'of', 'to', 'for', 'from', 'with', 'my', 'or', 'at'}
KEEP = {'DIY', 'IKEA', 'MDF', 'UK', 'US', 'USA', 'TV'}

def calm(text):
    """Shouted words become normal ones: 'DIY PATIO MAKEOVER' reads 'DIY Patio Makeover'."""
    words = text.split()
    return ' '.join(w if w in KEEP or not re.fullmatch(r"[A-Z][A-Z'’:&,]+|A", w) else
                    w.lower() if i and w.lower() in SMALL else w.capitalize() for i, w in enumerate(words))

def headline(caption):
    """The first real sentence of a caption, without emoji, tags or links."""
    for line in caption.splitlines():
        t = re.sub(r'https?://\S+|[#@][\w.]+', '', line)
        t = re.sub(r'[^\w\s.,:;&/$%°+()\'’"“”!?\-–—]+', '|', t).strip('| ')
        t = re.split(r'\s*\|\s*|(?<=[.!?])\s', t)[0].strip(' .,:-–—')
        if len(t.split()) < 3: continue
        if len(t) > 80: t = t[:80].rsplit(' ', 1)[0].rstrip(' ,;:') + '…'
        return calm(t[0].upper() + t[1:])

def creators():
    for line in (ROOT / 'channels.txt').read_text().splitlines():
        if not line.strip() or line.startswith('#'): continue
        name, room, kind = ([p.strip() for p in line.split('|')] + ['', ''])[:3]
        name = re.sub(r'^.*instagram\.com/', '', name).strip('@/ ').split('/')[0].split('?')[0]
        if re.fullmatch(r'[\w.]+', name): yield name, room, kind
        else: print(f'  not a creator name: {line}')

def read(me, creator):
    name, room, kind = creator
    try: media = ask(me, fields=f'business_discovery.username({name}){{{FIELDS}}}')['business_discovery'].get('media', {}).get('data', [])
    except Exception as e: return name, None, str(e)
    found, new = [], 0
    for m in media:
        text = m.get('caption') or ''
        pick = PICKS['videos'].get(f"ig-{m['id']}")
        if not pick and m['timestamp'][:10] <= PICKS['reviewed']: continue
        head = headline(text)
        if m.get('media_type') != 'VIDEO' or not m.get('thumbnail_url') or not head: continue
        if not pick and (new == PER_CREATOR or SKIP.search(text) or not HOME.search(text)): continue
        x = dict(id=f"ig-{m['id']}", video='', title=head, head=head, url=m['permalink'], source='@' + name, date=m['timestamp'][:10],
                 kind=next((k for k, p in KINDS if re.search(p, text, re.I)), kind or 'Decorating'),
                 rooms=[r for r, p in ROOMS if re.search(p, text, re.I)][:2] or ([room] if room else []))
        if pick: x |= {k: pick[k] for k in ('head', 'kind', 'rooms')}
        f = IMG / f"{x['id']}.jpg"
        try:
            if not f.exists():
                with urllib.request.urlopen(m['thumbnail_url'], timeout=20) as r: im = Image.open(io.BytesIO(r.read())).convert('RGB')
                if pick and 'crop' in pick: im = im.crop((0, round(im.height * pick['crop'][0]), im.width, round(im.height * pick['crop'][1])))
                im.thumbnail((900, 1400)); im.save(f, quality=78, optimize=True, progressive=True)
            x['w'], x['h'] = Image.open(f).size; found.append(x); new += not pick
        except Exception as e: print(f'  no picture for {x["url"]}: {e}')
    return name, found, None

def main():
    who = list(creators())
    if not who: return print('channels.txt has no creators yet')
    # Meta sometimes hides Pages from this list, so the account's ID number can be given directly instead.
    pages = [] if os.environ.get('INSTAGRAM_ID') else ask('me/accounts', fields='instagram_business_account').get('data', [])
    me = os.environ.get('INSTAGRAM_ID') or next((p['instagram_business_account']['id'] for p in pages if p.get('instagram_business_account')), None)
    if not me: raise SystemExit('No Instagram business or creator account is linked to your Facebook Page yet.')
    old = json.loads(OUT.read_text()) if OUT.exists() else []
    items = []
    with cf.ThreadPoolExecutor(3) as ex:
        for name, found, why in ex.map(lambda c: read(me, c), who):
            if found is None:
                found = [x for x in old if x['source'] == '@' + name]; print(f'@{name}: could not read ({why}), kept {len(found)}')
            else: print(f'@{name}: {len(found)} videos')
            items += found
    items.sort(key=lambda x: x['date'], reverse=True)
    OUT.write_text('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in items) + '\n]')
    keep = {x['id'] for x in items}
    for f in IMG.glob('ig-*.jpg'):
        if f.stem not in keep: f.unlink()

if __name__ == '__main__': main()
