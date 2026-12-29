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
or creator account linked to a Facebook Page. On GitHub, the *Collect new stories* workflow uses
the `INSTAGRAM_TOKEN` secret. On your own computer, copy `.env.example` to `.env` and put the token
there. Git ignores `.env`; never commit the token.

## Files

- `site/`: the website (one page, the story lists and the pictures)
- `channels.txt`: Instagram creators to follow, one per line
- `picks.json`: videos checked by hand, with clear headlines and picture crops
- `tests/check.js`: opens every page in a browser and checks it
- `AGENTS.md`: project rules, and how Instagram access works
- `.agents/skills/team-lead/`: how the lead session hands out and reviews work (`/team-lead`)
- `design-options/`, `index-photo-wall.html`: earlier designs, kept for reference

## Photos and headlines

They belong to the sites and creators they come from, and each story links to its original.
