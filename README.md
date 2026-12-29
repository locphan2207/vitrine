# Vitrine

One place for interior design, makeovers, home tours and DIY. Articles from magazines and
blogs, mixed in the same layouts. Every story links to its original.

## See it

```bash
cd site && python3 -m http.server 8000
```

Then open http://localhost:8000.

## Collect new stories

Needs Python 3 and Pillow (`pip install pillow`).

```bash
python3 collect.py
```

It adds new articles from the feeds in `sources.json`. On GitHub, the *Collect new stories* workflow
does the same and puts what's new on its own branch to review.

## Files

- `site/`: the website (one page, the story lists and the pictures)
- `sources.json`: the feeds to read
- `tests/check.js`: opens every page in a browser and checks it
- `AGENTS.md`: project rules
- `.agents/skills/team-lead/`: how the lead session hands out and reviews work (`/team-lead`)
- `design-options/`, `index-photo-wall.html`: earlier designs, kept for reference

## Photos and headlines

They belong to the sites they come from, and each story links to its original.
