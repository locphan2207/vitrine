# Vitrine

One place for interior design, makeovers, home tours and DIY. Articles from magazines and
blogs, mixed in the same layouts. Every story links to its original.

## See it

The stories and photos aren't in this repository, which holds code only. Put them in a `content/` folder
first: `content/items.json` and `content/img/`. Git ignores that folder. Then link them next to the page:

```bash
ln -s ../content/items.json ../content/img site/
cd site && python3 -m http.server 8000
```

Then open http://localhost:8000.

## Collect new stories

Needs Python 3 and Pillow (`pip install pillow`).

```bash
python3 collect.py
```

It adds new articles from the feeds in `sources.json` to `content/`. Set `CONTENT_DIR` to use another
folder.

For the weekly review, set `LIVE_BUCKET` to the website's storage bucket. It then saves only stories the website
hasn't had, from the past year, in `new-stories/`. It never writes to the bucket.

Test it with `python3 -m unittest discover tests`.

## Files

- `site/`: the website, one page
- `content/`: the stories and photos, on your computer only
- `sources.json`: the feeds to read
- `review.py`: publishes, corrects and removes the stories on the website (`python3 review.py --help`)
- `storage.py`: reads and writes the website's storage bucket
- `docs/sources.md`: why these sites, and which others were turned down
- `tests/check.js`: opens every page in a browser and checks it, using the stories in `content/`
- `AGENTS.md`: project rules
- `.agents/skills/team-lead/`: how the lead session hands out and reviews work (`/team-lead`)
- `design-options/`, `index-photo-wall.html`: earlier designs, kept for reference

## Photos and headlines

They belong to the sites they come from, and each story links to its original.
