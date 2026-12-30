"""Makes every change to the stories behind the website, so nobody edits the lists by hand.

  python3 review.py check [--folder F]                  is everything as it should be? With a folder, is it the same as there?
  python3 review.py publish ID... | --all               show stories from new-stories/, or from --folder F
  python3 review.py correct ID --headline "..."         change a shown story. Also --topic, --rooms, --focus and --cover/--no-cover
  python3 review.py cover ID                            make this story the sole top cover (clears cover on all other stories)
  python3 review.py turn-down ID... --reason "an ad"    never collect these new stories again
  python3 review.py retire                              remove the stories over a year old
  python3 review.py take-down ID... --reason "asked"    remove stories from the website. --site "Name" takes a whole site
  python3 review.py restore FILE [--version N]          list a file's deleted and overwritten versions, or bring one back

Set LIVE_BUCKET to the Google Cloud Storage bucket behind the website. Every command says what it would change, and
changes nothing without --yes. If one stops halfway, run it again: it finishes the job. Visitors never see half of it,
because photos go up before the list that names them, and come down after it.

Google can't open a deleted or overwritten file without putting it back. So that an old list can be checked before
visitors see it, each list is also saved in old-lists/, which is never served, for as long as it can be restored.
"""
import argparse, base64, datetime, io, json, math, os, pathlib, re, sys
from PIL import Image
import collect, storage

ITEMS, REMOVED, IMG, OLD = 'site/items.json', 'removed.json', 'site/img/', 'old-lists/'
FOLDERS = ('site/', IMG)  # empty files that the website's mount needs
PHOTO = re.compile(re.escape(IMG) + r'([0-9a-f]{10})(-big)?\.jpg')
KINDS = [k for k, _ in collect.KINDS] + ['Decorating']
ROOMS = [r for r, _ in collect.ROOMS]
# Sites that said yes but are no longer in sources.json. Their stories may be shown too.
ALSO_ALLOWED = []


class Stop(Exception): "The command can't go on. Its text says why."

def allowed(): return [s['name'] for s in json.loads((collect.ROOT / 'sources.json').read_text())] + ALSO_ALLOWED
def today(): return datetime.datetime.now(datetime.timezone.utc).date()
def plural(n, one, many=None): return f'{n} {one if n == 1 else many or one + "s"}'
def label(x): return f"{x['id']} {x.get('title')!r} ({x.get('source')}, {x.get('date')})"
def names(x): return [f"{IMG}{x['id']}.jpg"] + ([f"{IMG}{x['id']}-big.jpg"] if x.get('b') else [])
def ids(entries): return {x['id'] for x in entries}

def refuse(problems):
    if not problems: return
    for p in problems: print('  ' + p)
    raise Stop(f"{plural(len(problems), 'problem')}, named above")


# The lists

def parse(data, name, texts):
    """The entries of a list. Stops if it isn't a list of entries that each have these texts."""
    def no(x): raise ValueError(f'{x} is not allowed')
    try:
        entries = json.loads(data, parse_constant=no)
        if not isinstance(entries, list): raise ValueError('not a list')
        for i, x in enumerate(entries, 1):
            for k in texts:
                if not isinstance(x, dict) or not isinstance(x.get(k), str): raise ValueError(f'entry {i} has no {k}')
    except (ValueError, RecursionError) as e: raise Stop(f"{name} can't be understood: {e}") from None
    return entries

def load(bucket, name):
    """A list and its generation. One that isn't there yet is empty, with generation 0."""
    try: data, generation = storage.read(bucket, name)
    except storage.NotFound:
        storage.list_files(bucket, name)  # fails if it's the bucket that is missing
        return [], 0
    return parse(data, name, ('id',) if name == REMOVED else ('id', 'title', 'source', 'date')), generation

def save(bucket, name, data, generation):
    """Replace the version of the list that was read, after saving the copy that restore() checks."""
    try: storage.create(bucket, f'{OLD}{today()}-{hexed(storage._md5(data))}.json', data, 'application/json')
    except storage.Changed: pass  # the name says what is in it, so it is this same list
    storage.replace(bucket, name, data, generation, 'application/json')

def change(bucket, name, edit):
    """Replace a list with edit(list). If someone else changed it meanwhile, start again from their version."""
    for _ in range(5):
        entries, generation = load(bucket, name)
        new = edit(entries)
        if new == entries: return
        data = ('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in new) + '\n]').encode()
        try: return save(bucket, name, data, generation)
        except storage.Changed: print(f'  Someone else changed {name}. Reading it again.')
    raise Stop(f'{name} keeps changing')

def hexed(md5): return base64.b64decode(md5).hex()
def exact(files, name): return next((f for f in files if f.name == name), None)


# What a story needs

def faults(x):
    """Why this story can't be shown, apart from its age and its photos."""
    out, date, url, focus = [], x.get('date'), x.get('url'), x.get('focus', 0)
    number = lambda n: isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)
    if not re.fullmatch('[0-9a-f]{10}', x['id']): out.append('its id is not 10 of 0-9 and a-f')
    title = x.get('title')
    if not isinstance(title, str) or not title.strip(): out.append('it has no headline')
    elif title.strip().startswith(collect.TO_WRITE[:-1]): out.append('its headline is still to be written')
    if x.get('source') not in allowed(): out.append(f"{x.get('source')!r} is not a site we may show")
    try:
        if not re.fullmatch(r'\d{4}-\d\d-\d\d', date) or datetime.date.fromisoformat(date) > today() + datetime.timedelta(1): raise ValueError
    except (TypeError, ValueError): out.append(f'its date is {date!r}')
    if not isinstance(url, str) or not re.fullmatch(r'https?://[^\s/]+\.[^\s/]+(/\S*)?', url): out.append(f'its link is {url!r}')
    if x.get('kind') not in KINDS: out.append(f"its topic is {x.get('kind')!r}, not one of {', '.join(KINDS)}")
    rooms = x.get('rooms')
    if not isinstance(rooms, list) or any(r not in ROOMS for r in rooms): out.append(f"its rooms are {rooms!r}, not a list from {', '.join(ROOMS)}")
    if not number(focus) or not 0 <= focus <= 100: out.append(f'its focus is {focus!r}, not a number from 0 to 100')
    if x.get('b', 0) not in (0, 1): out.append(f"its b is {x['b']!r}, not 1")
    sized = all(number(x.get(k)) and x[k] > 0 for k in 'wh')
    if not sized: out.append('its w and h are not the size of its photo')
    cover = x.get('cover', False)
    if not isinstance(cover, bool): out.append(f"its cover is {cover!r}, not true or false")
    elif cover and (x.get('b') != 1 or (sized and x['w'] <= x['h'])): out.append("it can't be a cover without a wide, large photo")
    try: json.dumps(x, ensure_ascii=False).encode()
    except UnicodeEncodeError: out.append('it holds a broken letter')
    return out

def too_old(x): return x['date'] < collect.oldest_shown()

def twice(entries):
    seen = [x['id'] for x in entries]
    return [f'{i} is there twice' for i in dict.fromkeys(seen) if seen.count(i) > 1]

def dead(files, items, removed):
    """Photos nobody can need: of a removed story, or a large one of a story shown without it.
    Other photos without a story are left alone: someone may be about to publish it."""
    shown, gone = {x['id']: x for x in items}, ids(removed)
    def is_dead(m):
        x = shown.get(m[1])
        return m[2] and not x.get('b') if x else m[1] in gone
    return [f for f in files if (m := PHOTO.fullmatch(f.name)) and is_dead(m)]

def expired(bucket):
    """The saved copies of lists that Google no longer keeps for undo."""
    old = [f for f in storage.list_files(bucket, OLD) if f.name[len(OLD):] < str(today())]  # today's may belong to a change being made now
    if not old: return []
    kept = {hexed(f.md5) for n in (ITEMS, REMOVED) for f in storage.list_files(bucket, n) + storage.list_deleted(bucket, n) if f.name == n}
    return [f for f in old if f.name[-37:-5] not in kept]

def finish(bucket):
    """Delete the dead photos and the expired copies. Returns both lists as they are now."""
    items, removed = load(bucket, ITEMS)[0], load(bucket, REMOVED)[0]
    for f in dead(storage.list_files(bucket, IMG), items, removed) + expired(bucket):
        try: storage.delete(bucket, f.name, f.generation)
        except storage.NotFound: pass
    return items, removed


# The commands. Each looks, stops if something is wrong, and returns what it would change (a list of lines),
# the function that does it, and a last word for the summary. main() decides whether to do it.

def in_folder(folder):
    try: return parse((folder / 'items.json').read_bytes(), folder / 'items.json', ('id',))
    except OSError as e: raise Stop(f"couldn't read {folder / 'items.json'}: {e.strerror}") from None

def photos_in(folder, x):
    """The story's photos, by their name in the bucket, and what is wrong with them."""
    found, wrong = {}, []
    for name in names(x):
        file = folder / 'img' / name[len(IMG):]
        try:
            data = file.read_bytes()
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                if im.format != 'JPEG': raise ValueError(f'it is a {im.format}')
                if name == names(x)[0] and im.size != (x.get('w'), x.get('h')): wrong.append(f'its w and h should be {im.width} and {im.height}, the size of its photo')
            found[name] = data
        except FileNotFoundError: wrong.append(f'its photo {file.name} is missing')
        except Exception as e: wrong.append(f"its photo {file.name} doesn't open as a JPEG: {e}")
    return found, wrong

def publish(bucket, args):
    stories = in_folder(args.folder)
    wanted = ids(stories) if args.all else set(args.ids)
    chosen = [x for x in stories if x['id'] in wanted]
    problems = [f'{i} is not in {args.folder}' for i in sorted(wanted - ids(stories))] + twice(chosen)
    items, generation = load(bucket, ITEMS)
    files = {f.name: f for f in storage.list_files(bucket, IMG)}
    photos = {}

    def clashes(items):
        """What the lists have against the chosen stories. Asked again just before the list is replaced."""
        shown, gone = {x['id']: x for x in items}, {x['id']: x for x in load(bucket, REMOVED)[0]}
        return [f"{label(x)}: it was removed on {gone[x['id']].get('date')}: {gone[x['id']].get('reason')}" for x in chosen if x['id'] in gone] \
            + [f"{label(x)}: it is already shown, with other details. Use correct" for x in chosen if shown.get(x['id'], x) != x]

    problems += clashes(items)
    for x in chosen:
        wrong = faults(x)
        if isinstance(x.get('date'), str) and too_old(x): wrong.append('it is over a year old')
        found, bad = photos_in(args.folder, x) if re.fullmatch('[0-9a-f]{10}', x['id']) else ({}, [])
        if x['id'] in ids(items): bad += [f'{n} is already shown, and is another photo' for n in found if n in files and files[n].md5 != storage._md5(found[n])]
        problems += [f'{label(x)}: {w}' for w in wrong + bad]
        photos.update(found)
    refuse(problems)
    new = [x for x in chosen if x['id'] not in ids(items)]
    send = [n for n in photos if n not in files or files[n].md5 != storage._md5(photos[n])]
    add = lambda items: sorted(items + [x for x in chosen if x['id'] not in ids(items)], key=lambda x: x['date'], reverse=True)
    lines = [f'Show {label(x)}' for x in new] + ([f"Upload {plural(len(send), 'photo')}"] if send else [])
    if new and not generation: lines.append('Make the first list of stories, which opens the website')
    lines += [f'Delete the unused {f.name}' for f in dead(files.values(), add(items), [])]

    def act():
        for n in send: storage.replace(bucket, n, photos[n], files[n].generation if n in files else 0, 'image/jpeg')
        def edit(items): refuse(clashes(items)); return add(items)
        change(bucket, ITEMS, edit)
        now, removed = finish(bucket)
        both = ids(chosen) & ids(removed)
        if both: raise Stop(f"someone removed {', '.join(sorted(both))} at the same moment. Take them down again")
        return f"Published {plural(len(new), 'story', 'stories')}. The website shows {len(now)}."
    return lines, act, ''

def correct(bucket, args):
    """Change only the fields that were named, in the newest version of the story."""
    given = {'title': args.headline, 'kind': args.topic, 'rooms': args.rooms, 'focus': args.focus, 'cover': args.cover}
    new = {k: v for k, v in given.items() if v is not None}
    if new.get('rooms') == ['none']: new['rooms'] = []
    called = {'title': 'headline', 'kind': 'topic', 'rooms': 'rooms', 'focus': 'focus', 'cover': 'cover'}
    def corrected(x):
        x = {**x, **new}
        if x.get('focus') == 'none': del x['focus']
        if x.get('cover') is False: del x['cover']
        return x

    def find(items):
        if args.id in ids(load(bucket, REMOVED)[0]): raise Stop(f'{args.id} was removed')
        x = next((x for x in items if x['id'] == args.id), None)
        if not x: raise Stop(f'{args.id} is not on the website')
        refuse([f'{label(x)}: {w}' for w in faults(corrected(x))])
        return x

    items = load(bucket, ITEMS)[0]
    before = find(items); after = corrected(before)
    lines = [f'Change the {called[k]} of {args.id} from {before.get(k)!r} to {after.get(k)!r}' for k in new if before.get(k) != after.get(k)]
    if lines: lines += [f'Delete the unused {f.name}' for f in dead(storage.list_files(bucket, IMG), items, load(bucket, REMOVED)[0])]

    def act():
        def edit(items):
            x = find(items)
            for k in new:
                if x.get(k) not in (before.get(k), after.get(k)): raise Stop(f'someone else changed its {called[k]} to {x.get(k)!r} meanwhile')
            return [corrected(x) if x['id'] == args.id else x for x in items]
        change(bucket, ITEMS, edit)
        now, removed = finish(bucket)
        if args.id not in ids(now) or args.id in ids(removed): raise Stop(f'{args.id} was removed meanwhile')
        return f'Corrected {args.id}. The website shows {len(now)}.'
    return lines, act, ''

def set_cover(bucket, args):
    """Make one shown story the sole cover (cover: true), clearing cover from all other stories."""
    def apply_cover(items):
        if args.id in ids(load(bucket, REMOVED)[0]): raise Stop(f'{args.id} was removed')
        target = next((x for x in items if x['id'] == args.id), None)
        if not target: raise Stop(f'{args.id} is not on the website')
        refuse([f'{label(target)}: {w}' for w in faults({**target, 'cover': True})])
        out = []
        for x in items:
            if x['id'] == args.id: out.append({**x, 'cover': True})
            elif 'cover' in x: out.append({k: v for k, v in x.items() if k != 'cover'})
            else: out.append(x)
        return out

    items = load(bucket, ITEMS)[0]
    after = apply_cover(items)
    if after == items: return [], None, f'{args.id} is already the cover.'
    chosen = next(x for x in after if x['id'] == args.id)
    prev = [x['id'] for x in items if x.get('cover') and x['id'] != args.id]
    lines = [f'Set top cover to {label(chosen)}'] + ([f"Clear cover on {', '.join(prev)}"] if prev else [])

    def act():
        change(bucket, ITEMS, apply_cover)
        now, _ = finish(bucket)
        if args.id not in ids(now): raise Stop(f'{args.id} was removed meanwhile')
        return f'Set cover to {args.id}. The website shows {len(now)}.'
    return lines, act, ''

def removal(bucket, wanted, reason, pick, done):
    """Note the wanted ids as removed, then take them off the list, then delete their photos."""
    items, removed = load(bucket, ITEMS)[0], load(bucket, REMOVED)[0]
    note = lambda removed: removed + [dict(id=i, date=str(today()), reason=reason) for i in sorted(wanted - ids(removed))]
    keep = lambda items: [x for x in items if x['id'] not in wanted]
    lines = [f'Note {i} as removed: {reason}' for i in sorted(wanted - ids(removed))]
    lines += [f'Take off the website: {label(x)}' for x in items if x['id'] in wanted]
    lines += [f'Delete {f.name}' for f in dead(storage.list_files(bucket, IMG), keep(items), note(removed))]

    def act():
        change(bucket, REMOVED, note)
        change(bucket, ITEMS, keep)
        now, _ = finish(bucket)
        if any(map(pick, now)): raise Stop('someone published another of these stories meanwhile')
        return f"{done} {plural(len(wanted), 'story', 'stories')}. The website shows {len(now)}."
    return lines, act

def turn_down(bucket, args):
    wanted, removed = set(args.ids), ids(load(bucket, REMOVED)[0])
    unknown = wanted - removed
    if unknown: unknown -= ids(in_folder(args.folder))
    refuse([f'{i} is not in {args.folder}' for i in sorted(unknown)]
           + [f'{i} is on the website. Use take-down' for i in sorted(wanted & ids(load(bucket, ITEMS)[0]))])
    return *removal(bucket, wanted, args.reason, lambda x: x['id'] in wanted, 'Turned down'), ''

def retire(bucket, args):
    return *removal(bucket, ids(filter(too_old, load(bucket, ITEMS)[0])), 'over a year old', too_old, 'Retired'), ''

def take_down(bucket, args):
    items = load(bucket, ITEMS)[0]
    if args.site:
        pick = lambda x: x['source'] == args.site
        lines, act = removal(bucket, ids(filter(pick, items)), args.reason, pick, 'Took down')
        if not lines and args.site not in allowed():
            raise Stop(f"no story is from {args.site!r}. The sites shown are: {', '.join(sorted({x['source'] for x in items})) or 'none'}")
        return lines, act, f'Now take {args.site} out of sources.json{" and ALSO_ALLOWED" if args.site in ALSO_ALLOWED else ""} too, or its new stories will be collected.' if args.site in allowed() else ''
    wanted = set(args.ids)
    known = ids(items) | ids(load(bucket, REMOVED)[0]) | {m[1] for f in storage.list_files(bucket, IMG) if (m := PHOTO.fullmatch(f.name))}
    refuse([f'{i} is not on the website' for i in sorted(wanted - known)])
    return *removal(bucket, wanted, args.reason, lambda x: x['id'] in wanted, 'Took down'), ''

def restore(bucket, args):
    name = args.file
    versions = sorted((f for f in storage.list_deleted(bucket, name) if f.name == name), key=lambda f: f.generation, reverse=True)
    if not versions: raise Stop(f'{name} has no deleted or overwritten version')
    if not args.version:
        for f in versions: print(f'  --version {f.generation}  {f.size} bytes, deleted or overwritten {f.deleted}')
        if args.yes: raise Stop('choose one of these with --version')
        return [], None, 'Choose one of these with --version.'
    old = next((f for f in versions if f.generation == args.version), None)
    if not old: raise Stop(f'{name} has no deleted or overwritten version {args.version}')
    now = exact(storage.list_files(bucket, name), name)
    if now and now.md5 == old.md5: return [], None, f'{name} already is that version.'
    over = now.generation if now else 0
    if name in (ITEMS, REMOVED): return restore_list(bucket, name, old, over)
    if name.startswith(IMG) and name not in FOLDERS and not any(name in names(x) for x in load(bucket, ITEMS)[0]):
        raise Stop(f'no story on the website uses {name}. Restoring {ITEMS} brings back the photos it needs')
    def act():
        storage.restore(bucket, name, old.generation, over)
        return f'Restored {name}.'
    return [f'Bring back {name} as it was until {old.deleted}'], act, ''

def restore_list(bucket, name, old, over):
    """Put back an old list, from the copy that was saved of it, after checking what is in it."""
    copy = next((f.name for f in storage.list_files(bucket, OLD) if f.name.endswith(f'-{hexed(old.md5)}.json')), None)
    if not copy: raise Stop(f"this version of {name} has no copy in {OLD}, so it can't be checked before it is back")
    data = storage.read(bucket, copy)[0]
    entries = parse(data, copy, ('id',) if name == REMOVED else ('id', 'title', 'source', 'date'))
    try: current = load(bucket, name)[0]
    except Stop as e: current = []; print(f'  The list there now is lost: {e}')
    came, went = [x for x in entries if x['id'] not in ids(current)], [x for x in current if x['id'] not in ids(entries)]
    lines, back = [f'Bring back {name} as it was until {old.deleted}, with {len(entries)} in it'], []
    if name == REMOVED:
        shown = ids(load(bucket, ITEMS)[0])
        refuse([f"{x['id']} is noted as removed there, but is on the website" for x in entries if x['id'] in shown])
        lines += [f"Forget that {x['id']} was removed: {x.get('reason')}. It can be collected and published again" for x in went]
    else:
        gone, there = ids(load(bucket, REMOVED)[0]), {f.name for f in storage.list_files(bucket, IMG)}
        problems = twice(entries) + [f'{label(x)}: it is in {REMOVED}' for x in entries if x['id'] in gone] + [f'{label(x)}: {w}' for x in entries for w in faults(x)]
        kept = {f.name: f for f in sorted(storage.list_deleted(bucket, IMG), key=lambda f: f.generation)}  # the newest of each
        for n in dict.fromkeys(n for x in entries for n in names(x) if n not in there):
            if n in kept: back.append(kept[n])
            else: problems.append(f"{n} is gone and can't be restored")
        refuse(problems)
        lines += [f'Bring back {f.name}' for f in back] + [f'Show again: {label(x)}' for x in came]
        lines += [f'No longer show: {label(x)}. Publish it again, or take it down to clear its photos' for x in went]
        if any(map(too_old, entries)): lines.append('Some of these stories are over a year old. Run retire next')

    def act():
        for f in back: storage.restore(bucket, f.name, f.generation)
        if name == ITEMS: refuse([f"{x['id']} was removed meanwhile" for x in entries if x['id'] in ids(load(bucket, REMOVED)[0])])
        save(bucket, name, data, over)
        items, removed = finish(bucket)
        both = ids(items) & ids(removed)
        if both: raise Stop(f"both shown and removed: {', '.join(sorted(both))}. Take them down")
        return f'Restored {name}. The website shows {len(items)}.'
    return lines, act, ''

def check(bucket, args):
    items, removed = load(bucket, ITEMS)[0], load(bucket, REMOVED)[0]
    files = {f.name: f for f in storage.list_files(bucket, 'site/')}
    needed = {n: x for x in items for n in names(x)}
    problems = twice(items) + [f'{label(x)}: {w}' for x in items for w in faults(x)]
    problems += [f'{label(x)}: it is over a year old' for x in items if too_old(x)]
    problems += [f'{label(x)}: it is also in {REMOVED}' for x in items if x['id'] in ids(removed)]
    problems += [f"{label(x)}: its photo {n} is {'empty' if n in files else 'missing'}" for n, x in needed.items() if n not in files or not files[n].size]
    problems += [f'{n} is left over: no story uses it' for n in files if n not in needed and n not in (ITEMS, *FOLDERS)]
    problems += [f"The empty folder file {n} is missing, and the website can't find the photos without it" for n in FOLDERS if n not in files]
    same = ''
    if args.folder:
        stories, shown = in_folder(args.folder), {x['id']: x for x in items}
        problems += [f'In {args.folder}: {p}' for p in twice(stories)]
        problems += [f'{i} is on the website but not in {args.folder}' for i in shown if i not in ids(stories)]
        for x in stories:
            if x['id'] not in shown: problems.append(f'{label(x)}: it is not on the website'); continue
            if x != shown[x['id']]: problems.append(f'{label(x)}: its details differ on the website')
            for n in names(x):
                try: here = storage._md5((args.folder / 'img' / n[len(IMG):]).read_bytes())
                except OSError: problems.append(f'{label(x)}: its photo {n[len(IMG):]} is not in {args.folder}'); continue
                if n in files and files[n].md5 != here: problems.append(f'{n} is not the photo in {args.folder}')
        same = f' Every story and photo is the same as in {args.folder}.'
    refuse(problems)
    return [], None, f"All is well: {plural(len(items), 'story', 'stories')}, {plural(len(needed), 'photo')}, {len(removed)} noted as removed.{same}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True, metavar='COMMAND')
    def filled(text):
        if not text.strip(): raise argparse.ArgumentTypeError('it is empty')
        return text.strip()
    def focus(text): return text if text == 'none' else float(text) if '.' in text else int(text)
    def command(run, name, about, folder=None, reason=False):
        c = sub.add_parser(name, help=about, description=about); c.set_defaults(run=run, yes=False)
        if folder is not None: c.add_argument('--folder', type=pathlib.Path, default=folder or None, help='the local folder with items.json and img/' + (f' (default: {folder})' if folder else ''))
        if reason: c.add_argument('--reason', required=True, type=filled, help='why, in a few words')
        if run is not check: c.add_argument('--yes', action='store_true', help='really do it')
        return c
    new = pathlib.Path(os.environ.get('CONTENT_DIR') or 'new-stories')
    new = new if new.is_absolute() else collect.ROOT / new  # where collect.py puts them
    command(check, 'check', 'Look for anything wrong. Changes nothing.', folder='')
    c = command(publish, 'publish', 'Show new stories on the website.', folder=new)
    c.add_argument('ids', nargs='*', metavar='ID'); c.add_argument('--all', action='store_true', help='every story in the folder')
    k = command(correct, 'correct', 'Change the headline, topic, rooms, focus or cover of a story on the website.')
    k.add_argument('id', metavar='ID'); k.add_argument('--headline', type=filled); k.add_argument('--topic', help=', '.join(KINDS))
    k.add_argument('--rooms', nargs='+', metavar='ROOM', help=f"all its rooms, or none: {', '.join(ROOMS)}")
    k.add_argument('--focus', type=focus, help='from 0 (left edge) to 100 (right edge), or none to clear it')
    k.add_argument('--cover', action=argparse.BooleanOptionalAction, default=None, help='mark or clear as a cover photo')
    command(set_cover, 'cover', 'Set one story as the sole top cover, clearing cover on all others.').add_argument('id', metavar='ID')
    command(turn_down, 'turn-down', 'Note new stories as unwanted, so they are not collected again.', folder=new, reason=True).add_argument('ids', nargs='+', metavar='ID')
    command(retire, 'retire', 'Remove the stories over a year old.')
    t = command(take_down, 'take-down', 'Remove stories from the website.', reason=True)
    t.add_argument('ids', nargs='*', metavar='ID'); t.add_argument('--site', type=filled, help='every story from this site')
    r = command(restore, 'restore', 'Bring back a deleted or overwritten file.')
    r.add_argument('file', help=f'such as {ITEMS}'); r.add_argument('--version', type=int, help='which one; leave it out to see them')
    args = p.parse_args()
    if args.command == 'publish' and bool(args.ids) == args.all: c.error('name the stories by id, or use --all')
    if args.command == 'correct' and (args.headline, args.topic, args.rooms, args.focus, args.cover) == (None,) * 5: k.error('name what to change: --headline, --topic, --rooms, --focus or --cover/--no-cover')
    if args.command == 'take-down' and bool(args.ids) == bool(args.site): t.error('name the stories by id, or use --site')
    bucket = os.environ.get('LIVE_BUCKET')
    if not bucket: sys.exit('Nothing was changed: set LIVE_BUCKET to the name of the bucket behind the website.')
    try:
        lines, act, last = args.run(bucket, args)
        if lines: lines += [f'Delete {f.name}, which can no longer be restored' for f in expired(bucket)]
    except (Stop, storage.StorageError) as e: sys.exit(f"{'Check failed' if args.run is check else 'Nothing was changed'}: {e}.")
    for line in lines: print('  ' + line)
    if args.run is check: print(last)
    elif not lines: print(f'Nothing to change. {last}'.strip())
    elif not args.yes: print(f'Nothing was changed. Add --yes to do this. {last}'.strip())
    else:
        try: print(f'{act()} {last}'.strip())
        except (Stop, storage.StorageError) as e: sys.exit(f'Stopped partway: {e}. Run the same command again to finish.')

if __name__ == '__main__': main()
