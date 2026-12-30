# Vitrine

One website that collects interior design, makeovers, home tours and DIY articles from magazines
and blogs, with the sources mixed in the same layouts. A side project. The name is a glass cabinet
for displaying a collection.

## Who it's for, and how to work with them

- Owner: Loc Phan (`locphan2207`).
- Keep answers short and plain, state assumptions up front.
- The owner doesn't want manual steps. Do the setup and checks directly using connected tools and plugins where possible.
- The owner wants to be an audience, not an auditor: never ask them to review, approve or audit weekly content or routine changes.
- Do the work rather than describe it, and check it in a browser before claiming it works.
- A session running as Team Lead (`/team-lead`) follows `.agents/skills/team-lead/SKILL.md`.

## Hard rules

- **Real photos only.** Never AI-drawn or generated pictures. The owner rejected them.
- **Not a Pinterest-style wall.** Keep the magazine look the owner chose: full-screen cover, doors
  into rooms, spreads of mixed sizes. Fonts are Bodoni Moda and Hanken Grotesk.
- **Articles only.** No Instagram videos (see below), and no YouTube: the owner found its videos out of
  place and had them removed.
- **Sources stay mixed** in the same pages and layouts, never in separate sections.
- **Every story links to its original** and names its source.
- **Collect only through allowed routes:** a site's own feed. No scraping, no getting around a
  site that refuses.
- **Headlines must be true.** They say what the article and its photo show, nothing more.
- **GitHub holds code only.** Stories and photos never go in the repository; their home is Google Cloud
  Storage (see "Stories and photos").
- **Google Cloud Storage holds only the stories the website shows.** Stories from a site that asks for permission
  first stay only in the owner's private preview until it says yes.
- **Never ask the owner to approve stories.** A weekly Cloud Run Job (`curate.py`, triggered by Cloud Scheduler in
  Google Cloud) collects once a week, inspects every new photo via Vertex AI, and publishes the good ones autonomously —
  with zero dependency on Antigravity or the owner's laptop.
- **Stories are shown for one year.** The weekly run removes any whose article is over 365 days old from the website
  and the bucket. The limit is `MAX_AGE_DAYS` in `collect.py`.
- **No secrets in the repository, which is public.** No tokens, `.env*` files, project IDs,
  bucket names, account IDs, or private URLs.
- Commits are authored as `Loc Phan <locphan2207@gmail.com>`, with no `Co-Authored-By` or
  `Claude-Session` lines and no model names, in commits, PRs or anything published.

## How it works

| Part | What it is |
|---|---|
| `site/index.html` | The whole website: page, styles and script in one file. No build step. It asks for `items.json` and `img/…` next to itself. Named values at the top of its script set the fewest stories a room needs (`MIN_STORIES`), each room's door photo (`ROOMS`) and which part of a photo phones show (`FOCUS`). A story can set its own with `focus` in `items.json`, a number from 0 (left edge) to 100 (right edge), and mark a standout wide, large photo (house, room, furniture or design item) with `cover: true` for the top cover, so a new story needs no code change |
| `content/` | The stories, `items.json`, and their photos, `img/`. Ignored by git, so a fresh copy of the repository doesn't have it |
| `collect.py` | Reads the feeds in `sources.json`, adds new articles to `content/items.json`, saves a small and a large photo. With `LIVE_BUCKET` set it finds stories for the weekly curator instead |
| `curate.py`, `curator/Dockerfile` | The autonomous weekly curator Cloud Run Job. Triggered weekly by Cloud Scheduler inside Google Cloud, it collects new stories, inspects each photo via Vertex AI, sets `cover`/`focus`/rooms/topics/headlines, publishes/turns down/retires via `review.py`, and verifies the bucket |
| `review.py` | The review tool. Makes every change to the stored stories: publish, correct, turn down, retire, take down, restore and check. Never edit the lists by hand |
| `storage.py` | Reads and writes files in Google Cloud Storage, for `collect.py`, `curate.py` and `review.py`. Uses the Cloud Run metadata server inside Cloud Run, or keyless short-lived `reviewer` impersonation locally; holds no static key |
| `tests/test_*.py`, `tests/fake_storage.py` | Tests of the collector, curator, review tool and storage file, with made-up feeds and local stand-ins for Google's storage and Vertex AI |
| `tests/check.js` | Browser check of every page at desktop and phone size, and of a room with too few stories, a story's own `focus`, cover selection, no stories and failed loading |
| `server/` | The small web server that runs the public website on Cloud Run. It sends the page, `items.json`, `robots.txt` and photos, and answers "not found" to everything else |
| `infra/` | Google Cloud setup and deploy scripts (`setup.sh`, `deploy.sh`, `check.sh`) for the website Cloud Run service, weekly curator Cloud Run Job, and Cloud Scheduler. Configured through environment variables; hold no project IDs, account IDs or keys |
| `cloudbuild.yaml` | Cloud Build steps run by `infra/deploy.sh` from clean, up-to-date `main` (controlled by `/team-lead`, never on pull requests): builds `server/Dockerfile` and `curator/Dockerfile`, pushes the images to Artifact Registry and updates the Cloud Run service and curator job without changing their settings |
| `docs/sources.md` | The sites we collect from, the ones to ask first, and the ones turned down, with why |
| `docs/infrastructure.md` | The design for running Vitrine in Google Cloud (live on Cloud Run, Cloud Storage, Cloud Build, and Cloud Scheduler) |
| `design-options/`, `index-photo-wall.html` | Earlier designs, for reference only. Their preview pictures aren't in the repository |

```bash
python3 collect.py                  # new articles (needs Pillow)
LIVE_BUCKET=name python3 collect.py # only stories the website hasn't had, in new-stories/
LIVE_BUCKET=name PROJECT_ID=proj python3 curate.py  # dry-run the autonomous weekly curator (add --yes to apply)
LIVE_BUCKET=name python3 review.py --help  # change the stored stories; nothing changes without --yes
python3 -m unittest discover tests  # the collector's, curator's, review tool's and storage tests; they never touch Google
node tests/check.js /tmp/shots      # needs Playwright, content/ and an existing folder
go -C server test .                 # the server's tests (needs Go 1.27)
STORIES_DIR=../content go -C server run .          # the website at http://localhost:8080
docker build -f server/Dockerfile -t vitrine .     # the server's image, built from here
docker build -f curator/Dockerfile -t vitrine-curator .  # the curator job's image, built from here
PROJECT_ID=proj ./infra/deploy.sh   # deploy website + curator from clean, up-to-date main
```

- Rooms and topics for new articles are guessed from headlines and tags. The first 132 were corrected
  by looking at the photos, so check new ones.
- `sources.json` holds the five sites the owner approved (Design Milk, Coco Lapine Design,
  The Design Chaser, Enki Magazine, Mountain Living). Read `docs/sources.md` before adding or looking for another. Stories from
  sites no longer collected are kept in the private preview.
- Of the preview's 196 stories, 72 may be shown. The other 124 are from sites that ask for permission first (93)
  or were dropped (16 from Addicted 2 Decorating, 15 from My Scandinavian Home).
- If a site in `sources.json` sets `"own_headline": true` (for sites whose rules forbid copying their text), its
  new stories arrive titled "[Write our own headline]". The curator writes a truthful one at review; `tests/check.js`
  fails until then.
- With `LIVE_BUCKET`, `collect.py` skips stories in the bucket's `site/items.json` and `removed.json` (turned down,
  too old or taken down) and never writes to the bucket. If a feed failed it ends with an error that names it, after
  saving the others' stories.
- `review.py` shows only stories from sites in `sources.json` or its own `ALSO_ALLOWED` list, for a site that says
  yes but isn't collected from. Taking a quiet site out of `sources.json` while its stories are shown needs a line there.
- New stories are never reviewed as a branch or a PR.

## Stories and photos

- **Vitrine is live in Google Cloud (`us-central1`).** The public website runs on Cloud Run,
  stories and photos live in Google Cloud Storage, and the weekly curator runs as a Cloud Run
  Job triggered by Cloud Scheduler. Code changes are deployed from clean, up-to-date `main`
  via `PROJECT_ID=<id> ./infra/deploy.sh` (discover `PROJECT_ID` at runtime via `gcloud`,
  never commit it).
- The infrastructure design is in `docs/infrastructure.md`.
- To run or test locally, copy `items.json` and `img/` (from the live bucket or a local backup)
  into `content/`, which git ignores. Leave out `instagram.json` and the `ig-` pictures if
  copying from the older preview backup.
- `collect.py` and `tests/check.js` use `content/`. Set `CONTENT_DIR` to use another folder instead.
- To open the page yourself, link the content next to it. Git ignores the links:

```bash
ln -s ../content/items.json ../content/img site/
cd site && python3 -m http.server 8000
```

## No Instagram videos

- The owner chose articles only on 29 December 2026. Meta's developer policy (section 6, rule 2) says not
  to use the Instagram Platform "to simply display User Content" without its prior permission, and names
  no way to ask: https://developers.facebook.com/devpolicy/
- Don't bring videos back without the owner's say. The earlier collector is in git history.
- The GitHub secret `INSTAGRAM_TOKEN`, the Meta app and the Facebook Page still exist outside the
  repository, but nothing uses them.

## Known limits

- Some home sites refuse automated readers. They are left out; `docs/sources.md` lists them.
- YouTube's rules don't allow automated reading of its channel feeds.
- An older 196-story archive (including stories from sites awaiting permission or dropped) remains
  in the owner's private preview artifact titled "Vitrine"; only approved stories live in Google
  Cloud Storage.
- **Photo rights are not settled.** Finding no rule against reuse isn't a yes. The photos and headlines
  belong to the sites they come from.
