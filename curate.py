"""Autonomous weekly curator for Vitrine. Runs as a Cloud Run Job in Google Cloud.

Collects new articles from the feeds in sources.json, visually inspects each story's photo via
Vertex AI (using the attached reviewer service account, with no static keys), then publishes the
approved stories, notes turned-down ones, retires stories over a year old, and verifies the bucket
through review.py.

Required environment variables:
  LIVE_BUCKET      Cloud Storage bucket behind the website
  PROJECT_ID       Google Cloud project ID (for Vertex AI)

Optional environment variables:
  VERTEX_LOCATION  Vertex AI location (default: global)
  CURATOR_MODEL    Vertex AI publisher model ID (default: gemini-3.8-flash)
  VERTEX_ENDPOINT  Override Vertex AI base URL (for offline tests)
  CONTENT_DIR      Keep collected files in a specific local folder instead of a temporary directory

Nothing changes in storage without --yes (the container entrypoint passes --yes).
"""
import argparse, base64, collections, http.client, json, math, os, pathlib, re, sys, tempfile, time, urllib.error, urllib.request
from types import SimpleNamespace
import collect, review, storage

DEFAULT_MODEL = 'gemini-3.8-flash'
DEFAULT_LOCATION = 'global'
CLOUD_PLATFORM_SCOPE = 'https://www.googleapis.com/auth/cloud-platform'
TRIES = 3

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


class CurateError(Exception):
    """A Vertex AI call failed or returned an unusable response."""


def vertex_url(project, location, model):
    override = os.environ.get('VERTEX_ENDPOINT', '').strip()
    path = f'/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent'
    if override: return override.rstrip('/') + path
    host = 'aiplatform.googleapis.com' if location == 'global' else f'{location}-aiplatform.googleapis.com'
    return f'https://{host}{path}'


def call_vertex(url, prompt_text, photo_bytes):
    body = json.dumps({
        'systemInstruction': {'parts': [{'text': SYSTEM_PROMPT}]},
        'contents': [{
            'role': 'user',
            'parts': [
                {'text': prompt_text},
                {'inlineData': {'mimeType': 'image/jpeg', 'data': base64.b64encode(photo_bytes).decode('ascii')}},
            ],
        }],
        'generationConfig': {
            'temperature': 0.2,
            'maxOutputTokens': 512,
            'responseMimeType': 'application/json',
        },
    }).encode('utf-8')
    headers = {'Content-Type': 'application/json'}
    if not os.environ.get('VERTEX_ENDPOINT', '').strip():
        headers['Authorization'] = f'Bearer {storage.access_token(CLOUD_PLATFORM_SCOPE)}'
    why = 'unknown error'
    for i in range(TRIES):
        if i: time.sleep(2 ** (i - 1))
        req = urllib.request.Request(url, data=body, headers=headers, method='POST')
        try:
            with urllib.request.build_opener().open(req, timeout=60) as r:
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
    parts = ((candidates[0].get('content') or {}).get('parts') or []) if candidates else []
    text = ''.join(p.get('text', '') for p in parts if isinstance(p, dict)).strip()
    if not text:
        raise CurateError('Vertex AI returned no text')
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text).strip()
    try:
        parsed = json.loads(text)
    except ValueError as e:
        raise CurateError(f'Vertex AI returned invalid JSON: {e}') from None
    if not isinstance(parsed, dict):
        raise CurateError('Vertex AI response was not a JSON object')
    return parsed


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

    wide_large = updated.get('b') == 1 and isinstance(updated.get('w'), (int, float)) and isinstance(updated.get('h'), (int, float)) and updated['w'] > updated['h']
    if decision.get('cover') is True and wide_large:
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

        print('Running integrity check...')
        _run_review(review.check, bucket, SimpleNamespace(folder=None), apply)

        summary = {
            'collected': len(collected),
            'published': len(to_publish),
            'turned_down': sum(len(v) for v in to_turn_down.values()),
            'skipped': len(skipped),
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
    except (review.Stop, storage.StorageError) as e:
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
