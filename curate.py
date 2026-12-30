"""Autonomous weekly curator for Vitrine. Runs as a Cloud Run Job in Google Cloud.

Collects new articles from the feeds in sources.json, visually inspects each new story's photo via
Vertex AI (using the attached reviewer service account, with no static keys), publishes the approved
stories, notes turned-down ones, retires stories over a year old, then inspects ALL wide, large live
stories in the bucket to pick the best magazine-cover photo for the top header, and verifies the
bucket through review.py.

Required environment variables:
  LIVE_BUCKET      Cloud Storage bucket behind the website
  PROJECT_ID       Google Cloud project ID (for Vertex AI)

Optional environment variables:
  VERTEX_LOCATION  Vertex AI location (default: global)
  CURATOR_MODEL    Vertex AI publisher model ID (default: gemini-4-neon)
  VERTEX_ENDPOINT  Override Vertex AI base URL (for offline tests)
  CONTENT_DIR      Keep collected files in a specific local folder instead of a temporary directory

Nothing changes in storage without --yes (the container entrypoint passes --yes).
"""
import argparse, base64, collections, concurrent.futures as cf, http.client, io, json, math, os, pathlib, re, sys, tempfile, time, urllib.error, urllib.request
from types import SimpleNamespace
from PIL import Image
import collect, review, storage

DEFAULT_MODEL = 'gemini-4-neon'
DEFAULT_LOCATION = 'global'
CLOUD_PLATFORM_SCOPE = 'https://www.googleapis.com/auth/cloud-platform'
TRIES = 3
COVER_BATCH_SIZE = 12
COVER_MAX_FINALISTS = 16

SYSTEM_PROMPT = f"""You are the photo editor for Vitrine, an online interior design and architecture magazine.
Inspect the candidate article metadata and its photo, then return ONLY a JSON object with these fields:
{{
  "keep": boolean,
  "reason": string,
  "title": string,
  "kind": string,
  "rooms": [string],
  "focus": number or null,
  "cover": boolean
}}

Rules:
- Keep ONLY genuine editorial stories about interior design, home tours, makeovers, DIY home projects,
  decorating, furniture, or home design objects, paired with a real photograph.
- Set "keep": false (with a short "reason" like "an ad", "off-topic", "not a real photo", "collage or text graphic")
  for sponsored posts, ads, deals/sales, giveaways, commercial/hotel/restaurant/office/travel articles,
  AI-generated or rendered mockups, text-heavy graphics, or poor/unreadable images.
- "title": must be true and describe only what the article and its photo show.
  If the given headline is "{collect.TO_WRITE}", write a concise, factual magazine headline from the photo and
  article URL; if you cannot tell truthfully what it shows, set "keep": false with reason "unclear headline".
  Otherwise return the given headline unchanged unless it clearly contradicts the photo.
- "kind": MUST be one of: {', '.join(review.KINDS)}.
- "rooms": list of 0 or more rooms clearly shown or featured, ONLY from: {', '.join(review.ROOMS)}.
- "focus": integer 0 (left edge) to 100 (right edge) marking where the main subject sits horizontally for narrow
  phone crops, or null when the center (50) is already well framed.
- "cover": true ONLY when the story has a wide, large photo (b == 1 and w > h) AND the photo is a genuinely
  beautiful, magazine-cover-worthy shot of a house, room, furniture, or design item (never a portrait of a person,
  a before-shot, a messy work-in-progress, or a cluttered collage). Otherwise false.
"""

COVER_BATCH_PROMPT = """You are the photo editor for Vitrine, an interior design and architecture magazine.
You are shown a batch of candidate wide photographs, each preceded by its story ID and metadata.
Select the 2 most visually stunning, magazine-cover-worthy photographs in this batch.

Criteria:
- Must show a genuinely beautiful house, room, piece of furniture, or design item.
- Prioritize architectural beauty, warm/crisp editorial lighting, clean composition, and strong visual impact for a full-screen magazine cover with white headline text at the top and bottom.
- Avoid portraits of people, messy DIY steps, before-shots, dark/cluttered interiors, collages, or text-heavy images.

Return ONLY a JSON object:
{
  "winners": ["id1", "id2"],
  "notes": "brief reason for your picks"
}
"""

COVER_FINAL_PROMPT = """You are the editor-in-chief and photo editor for Vitrine, an interior design and architecture magazine.
You are shown the finalist photographs from across the entire live catalog, each preceded by its story ID and metadata.
Choose the SINGLE most breathtaking magazine-cover photograph to display full-screen at the top of Vitrine.

Criteria:
- Must show a genuinely beautiful house, room, piece of furniture, or design item.
- Prioritize architectural beauty, editorial lighting, visual depth, clean framing, and legibility behind white masthead/headline text at the top and bottom.
- Avoid portraits of people, cluttered rooms, before-shots, DIY steps, or collages.
- If a current cover ID is named and another finalist is equally stunning, prefer a fresh finalist so the header stays vibrant across runs.

Return ONLY a JSON object:
{
  "winner": "id",
  "reason": "short one-sentence visual explanation"
}
"""


class CurateError(Exception):
    """A Vertex AI call failed or returned an unusable response."""


def vertex_url(project, location, model):
    override = os.environ.get('VERTEX_ENDPOINT', '').strip()
    path = f'/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent'
    if override: return override.rstrip('/') + path
    host = 'aiplatform.googleapis.com' if location == 'global' else f'{location}-aiplatform.googleapis.com'
    return f'https://{host}{path}'


def call_vertex_parts(url, system_prompt, parts, max_tokens=4096, thinking_level=None):
    gen_config = {
        'temperature': 0.2,
        'maxOutputTokens': max_tokens,
        'responseMimeType': 'application/json',
    }
    if thinking_level and '/models/gemini-4' in url:
        gen_config['thinkingConfig'] = {'thinkingLevel': thinking_level}
    body = json.dumps({
        'systemInstruction': {'parts': [{'text': system_prompt}]},
        'contents': [{'role': 'user', 'parts': parts}],
        'generationConfig': gen_config,
    }).encode('utf-8')
    headers = {'Content-Type': 'application/json'}
    if not os.environ.get('VERTEX_ENDPOINT', '').strip():
        headers['Authorization'] = f'Bearer {storage.access_token(CLOUD_PLATFORM_SCOPE)}'
    why = 'unknown error'
    for i in range(TRIES):
        if i: time.sleep(2 ** (i - 1))
        req = urllib.request.Request(url, data=body, headers=headers, method='POST')
        try:
            with urllib.request.build_opener().open(req, timeout=120) as r:
                raw = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            detail = e.read().decode('utf-8', errors='replace')[:200]
            e.close()
            why = f'HTTP {e.code} {e.reason}: {detail}'.strip()
            if e.code not in (408, 429) and e.code < 500:
                raise CurateError(f'Vertex AI refused request: {why}') from None
        except (OSError, http.client.HTTPException, ValueError) as e:
            why = str(getattr(e, 'reason', e)) or type(e).__name__
    else:
        raise CurateError(f'Vertex AI failed after {TRIES} tries: {why}')

    candidates = raw.get('candidates') or []
    cand = candidates[0] if candidates else {}
    resp_parts = (cand.get('content') or {}).get('parts') or []
    text = ''.join(p.get('text', '') for p in resp_parts if isinstance(p, dict) and not p.get('thought')).strip()
    if not text:
        finish = cand.get('finishReason') or raw.get('promptFeedback', {}).get('blockReason') or 'unknown'
        raise CurateError(f'Vertex AI returned no text (finishReason={finish})')
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text).strip()
    try:
        parsed = json.loads(text)
    except ValueError as e:
        raise CurateError(f'Vertex AI returned invalid JSON: {e}') from None
    if not isinstance(parsed, dict):
        raise CurateError('Vertex AI response was not a JSON object')
    return parsed


def call_vertex(url, prompt_text, photo_bytes):
    return call_vertex_parts(url, SYSTEM_PROMPT, [
        {'text': prompt_text},
        {'inlineData': {'mimeType': 'image/jpeg', 'data': base64.b64encode(photo_bytes).decode('ascii')}},
    ])


def _shrink_jpeg(raw, max_side=512):
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert('RGB')
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, 'JPEG', quality=75, optimize=True)
        return out.getvalue()


def _photo_parts(stories, photos, shrink=None):
    parts = []
    for x in stories:
        raw = photos[x['id']]
        data = _shrink_jpeg(raw, shrink) if shrink else raw
        parts.append({'text': f"Story ID: {x['id']} | {x.get('title')} ({x.get('source')}, {x.get('date')}, {x.get('kind')})"})
        parts.append({'inlineData': {'mimeType': 'image/jpeg', 'data': base64.b64encode(data).decode('ascii')}})
    return parts


def _wide_large(x):
    return (
        x.get('b') == 1
        and isinstance(x.get('w'), (int, float))
        and isinstance(x.get('h'), (int, float))
        and x['w'] > x['h']
    )


def apply_decision(story, decision):
    """Apply a model decision to a story dict, enforcing Vitrine's invariants."""
    keep = decision.get('keep')
    if not isinstance(keep, bool):
        raise CurateError(f'missing boolean keep field: {decision!r}')
    if not keep:
        reason = str(decision.get('reason') or 'rejected at review').strip()[:120] or 'rejected at review'
        return 'turn-down', reason, story

    updated = dict(story)
    title = decision.get('title')
    if isinstance(title, str) and title.strip():
        updated['title'] = title.strip()

    kind = decision.get('kind')
    if kind in review.KINDS:
        updated['kind'] = kind

    rooms = decision.get('rooms')
    if isinstance(rooms, list):
        updated['rooms'] = list(dict.fromkeys(r for r in rooms if r in review.ROOMS))

    focus = decision.get('focus')
    if isinstance(focus, (int, float)) and not isinstance(focus, bool) and math.isfinite(focus) and 0 <= focus <= 100:
        val = int(round(focus)) if float(focus).is_integer() else round(float(focus), 1)
        if val == 50:
            updated.pop('focus', None)
        else:
            updated['focus'] = val
    elif focus is None:
        updated.pop('focus', None)

    if decision.get('cover') is True and _wide_large(updated):
        updated['cover'] = True
    else:
        updated.pop('cover', None)

    problems = review.faults(updated)
    if problems:
        return 'skip', '; '.join(problems), updated
    return 'publish', '', updated


def review_story(story, photo_path, url):
    prompt = json.dumps({
        'title': story.get('title'),
        'source': story.get('source'),
        'url': story.get('url'),
        'date': story.get('date'),
        'guessed_kind': story.get('kind'),
        'guessed_rooms': story.get('rooms'),
        'b': story.get('b', 0),
        'w': story.get('w'),
        'h': story.get('h'),
        'needs_own_headline': story.get('title') == collect.TO_WRITE,
    }, ensure_ascii=False)
    decision = call_vertex(url, prompt, photo_path.read_bytes())
    return apply_decision(story, decision)


def pick_cover_across_all(bucket, url, batch_size=None, max_finalists=None):
    """Inspect all wide, large live stories in the bucket and choose the single best top cover."""
    batch_size = batch_size or COVER_BATCH_SIZE
    max_finalists = max_finalists or COVER_MAX_FINALISTS
    items = review.load(bucket, review.ITEMS)[0]
    cands = [x for x in items if _wide_large(x)]
    if not cands:
        print('No wide, large live stories available for cover selection.')
        return None, 0, ''
    if len(cands) == 1:
        return cands[0]['id'], 1, 'only wide, large story'

    current_cover = next((x['id'] for x in cands if x.get('cover') is True), None)
    print(f'Inspecting all {len(cands)} wide, large live stories for the top cover...')

    def fetch(x):
        return x['id'], storage.read(bucket, f"{review.IMG}{x['id']}.jpg")[0]

    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        photos = dict(ex.map(fetch, cands))

    by_id = {x['id']: x for x in cands}
    pool = list(cands)
    round_num = 0
    while len(pool) > max_finalists:
        round_num += 1
        batches = [pool[i:i + batch_size] for i in range(0, len(pool), batch_size)]
        print(f'  Cover round {round_num}: screening {len(pool)} stories in {len(batches)} batches...')

        def run_batch(batch):
            valid = {x['id'] for x in batch}
            parts = [{'text': f'Pick the 2 best cover photos from these {len(batch)} stories:'}] + _photo_parts(batch, photos, shrink=512)
            out = call_vertex_parts(url, COVER_BATCH_PROMPT, parts, max_tokens=4096, thinking_level='LOW')
            picks = [i for i in (out.get('winners') or []) if isinstance(i, str) and i in valid]
            if not picks:
                raise CurateError(f'batch returned no valid winner IDs: {out!r}')
            return list(dict.fromkeys(picks))[:2]

        next_ids = []
        with cf.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(run_batch, b) for b in batches]
            for fut in futs:
                next_ids.extend(fut.result())
        pool = [by_id[i] for i in dict.fromkeys(next_ids)]

    print(f'  Cover finalist shootout: comparing {len(pool)} finalists...')
    intro = f'Compare these {len(pool)} finalists and choose the single best top cover photo.'
    if current_cover and current_cover in {x['id'] for x in pool}:
        intro += f' Current cover ID: {current_cover}.'
    parts = [{'text': intro}] + _photo_parts(pool, photos, shrink=None)
    final = call_vertex_parts(url, COVER_FINAL_PROMPT, parts, max_tokens=4096, thinking_level='MEDIUM')
    winner = final.get('winner')
    if winner not in {x['id'] for x in pool}:
        raise CurateError(f'finalist round returned invalid winner ID: {final!r}')
    reason = str(final.get('reason') or '').strip()
    print(f"  Chosen top cover: {review.label(by_id[winner])}" + (f" — {reason}" if reason else ''))
    return winner, len(cands), reason


def _run_review(fn, bucket, args, apply):
    lines, act, last = fn(bucket, args)
    for line in lines:
        print('  ' + line)
    if fn is review.check:
        print(last)
        return
    if not lines:
        if last: print(last)
        return
    if not apply:
        print('Dry run — pass --yes to apply.')
        return
    print(f'{act()} {last}'.strip())


def curate(bucket, project, location=DEFAULT_LOCATION, model=DEFAULT_MODEL, folder=None, apply=False):
    temp = None
    if folder is None:
        temp = tempfile.TemporaryDirectory(prefix='vitrine-curate-')
        work = pathlib.Path(temp.name)
    else:
        work = pathlib.Path(folder)
        work.mkdir(parents=True, exist_ok=True)

    try:
        skip = collect.known(bucket)
        print(f'{len(skip)} stories already shown or removed')
        failed_feeds = collect.collect(work, skip, collect.oldest_shown())
        items_path = work / 'items.json'
        collected = json.loads(items_path.read_text()) if items_path.exists() else []
        print(f'Inspecting {len(collected)} new stories...')

        url = vertex_url(project, location, model)
        curated_items, to_publish, to_turn_down, skipped = [], [], collections.defaultdict(list), []
        for x in collected:
            photo_path = work / 'img' / f"{x['id']}.jpg"
            try:
                action, note, updated = review_story(x, photo_path, url)
            except (CurateError, OSError) as e:
                print(f"  skip {x['id']}: {e}")
                skipped.append((x['id'], str(e)))
                curated_items.append(x)
                continue
            curated_items.append(updated)
            if action == 'publish':
                to_publish.append(updated['id'])
                tag = ' [cover]' if updated.get('cover') else ''
                print(f"  keep {updated['id']}{tag}: {updated['title']!r} ({updated['kind']}, {updated['rooms']})")
            elif action == 'turn-down':
                to_turn_down[note].append(updated['id'])
                print(f"  turn-down {updated['id']}: {note}")
            else:
                skipped.append((updated['id'], note))
                print(f"  skip {updated['id']}: {note}")

        if curated_items:
            items_path.write_text('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in curated_items) + '\n]')

        if to_publish:
            print(f'Publishing {len(to_publish)} stories...')
            _run_review(review.publish, bucket, SimpleNamespace(folder=work, ids=to_publish, all=False, yes=apply), apply)

        for reason, ids_list in to_turn_down.items():
            print(f'Turning down {len(ids_list)} stories ({reason})...')
            _run_review(review.turn_down, bucket, SimpleNamespace(folder=work, ids=ids_list, reason=reason, yes=apply), apply)

        print('Checking for stories over a year old...')
        _run_review(review.retire, bucket, SimpleNamespace(yes=apply), apply)

        cover_id, inspected_for_cover, cover_reason = pick_cover_across_all(bucket, url)
        if cover_id:
            _run_review(review.set_cover, bucket, SimpleNamespace(id=cover_id, yes=apply), apply)

        print('Running integrity check...')
        _run_review(review.check, bucket, SimpleNamespace(folder=None), apply)

        summary = {
            'collected': len(collected),
            'published': len(to_publish),
            'turned_down': sum(len(v) for v in to_turn_down.values()),
            'skipped': len(skipped),
            'inspected_for_cover': inspected_for_cover,
            'cover': cover_id,
            'cover_reason': cover_reason,
            'failed_feeds': failed_feeds,
        }
        print('Summary:', json.dumps(summary))
        return summary
    finally:
        if temp is not None:
            temp.cleanup()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--yes', action='store_true', help='apply changes to the bucket (without this, runs as a dry run)')
    args = p.parse_args()

    bucket = os.environ.get('LIVE_BUCKET', '').strip()
    project = os.environ.get('PROJECT_ID', '').strip()
    if not bucket: sys.exit('Stopped: set LIVE_BUCKET to the name of the bucket behind the website.')
    if not project: sys.exit('Stopped: set PROJECT_ID to the Google Cloud project ID.')
    location = os.environ.get('VERTEX_LOCATION', '').strip() or DEFAULT_LOCATION
    model = os.environ.get('CURATOR_MODEL', '').strip() or DEFAULT_MODEL
    chosen = os.environ.get('CONTENT_DIR', '').strip()
    folder = (pathlib.Path(chosen) if pathlib.Path(chosen).is_absolute() else collect.ROOT / chosen) if chosen else None

    try:
        summary = curate(bucket, project, location, model, folder=folder, apply=args.yes)
    except (CurateError, review.Stop, storage.StorageError) as e:
        sys.exit(f'Curation failed: {e}')

    errors = []
    if summary['failed_feeds']:
        errors.append('Feed failed: ' + '; '.join(summary['failed_feeds']))
    if summary['skipped']:
        errors.append(f"{summary['skipped']} story/stories skipped due to review errors")
    if errors:
        sys.exit('; '.join(errors))


if __name__ == '__main__':
    main()
