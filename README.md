# Vitrine

One place for interior design, makeovers, home tours and DIY. Articles from magazines and
blogs sit next to Instagram videos, in the same layouts. Every story links to its original.

## See it

```bash
cd site && python3 -m http.server 8000
```

Then open http://localhost:8000.

## Collect new stories

Needs Python 3 and Pillow (`pip install pillow`).

| Command | What it does | What it reads |
|---|---|---|
| `python3 collect.py` | Adds new articles | `sources.json` |
| `python3 instagram.py` | Refreshes Instagram videos | `channels.txt`, `picks.json` |

`instagram.py` uses Meta's official API, so it needs an access token and an Instagram business
or creator account linked to a Facebook Page. Give it the token through the `INSTAGRAM_TOKEN`
environment variable. Never save the token in this repository.

## Files

- `site/`: the website (one page, the story lists and the pictures)
- `channels.txt`: Instagram creators to follow, one per line
- `picks.json`: videos checked by hand, with clear headlines and picture crops
- `design-options/`, `index-photo-wall.html`: earlier designs, kept for reference

## Before making this public

Photos and headlines belong to the sites and creators they come from. Check the photo rights first.
