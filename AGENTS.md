# Vitrine

One website that collects interior design, makeovers, home tours and DIY from other places:
articles from magazines and blogs, and videos from Instagram, mixed in the same layouts. A side
project. The name is a glass cabinet for displaying a collection.

## Who it's for, and how to work with them

- Owner: Loc Phan (`locphan2207`).
- Keep answers short and plain, state assumptions up front.
- The owner doesn't want manual steps. When a site needs their login, give **one** prompt they can
  paste into Claude in Chrome that does all of it, tests it, and stops only for passwords and codes.
- Do the work rather than describe it, and check it in a browser before claiming it works.
- A session running as Team Lead (`/team-lead`) follows `.agents/skills/team-lead/SKILL.md`.

## Hard rules

- **Real photos only.** Never AI-drawn or generated pictures. The owner rejected them.
- **Not a Pinterest-style wall.** Keep the magazine look the owner chose: full-screen cover, doors
  into rooms, spreads of mixed sizes. Fonts are Bodoni Moda and Hanken Grotesk.
- **Videos come from Instagram only.** The owner found YouTube videos out of place and had them removed.
- **Articles and videos stay mixed** in the same pages and layouts, never in separate sections.
- **Every story links to its original** and names its source or creator.
- **Collect only through allowed routes:** a site's own feed, and Meta's official API for Instagram.
  No scraping Instagram, no getting around a site that refuses.
- **Headlines must be true.** Those in `picks.json` say what the caption and cover show, nothing more.
- **No secrets in the repository, which is public.** No tokens, `.env` files, account IDs or private links.
- Commits are authored as `Loc Phan <locphan2207@gmail.com>`, with no `Co-Authored-By` or
  `Claude-Session` lines and no model names, in commits, PRs or anything published.

## How it works

| Part | What it is |
|---|---|
| `site/` | The whole website: `index.html` (page, styles and script in one file), `items.json`, `instagram.json`, `img/`. No build step |
| `collect.py` | Reads the feeds in `sources.json`, adds new articles to `items.json`, saves a small and a large photo |
| `instagram.py` | Reads the creators in `channels.txt`, rewrites `instagram.json` |
| `.github/workflows/collect.yml` | Runs both collectors on GitHub, started by hand or by a tool |
| `picks.json` | Videos checked by hand: headline, topic, rooms, optional crop |
| `tests/check.js` | Browser check of every page at desktop and phone size |
| `design-options/`, `index-photo-wall.html` | Earlier designs, for reference only |

```bash
python3 collect.py                  # new articles (needs Pillow)
python3 instagram.py                # Instagram videos (needs a token, see below)
node tests/check.js /tmp/shots      # needs Playwright; the folder must exist
```

- Rooms and topics for new articles are guessed from headlines and tags. The first 132 were corrected
  by looking at the photos, so check new ones.
- `instagram.py` always keeps the videos in `picks.json` that are among a creator's latest 80 posts.
  Posts dated up to its `reviewed` date that aren't listed were rejected on purpose. Later ones are
  added automatically with the first sentence of the caption as headline, which often reads badly.
- After reviewing new videos, add the good ones to `picks.json` and move `reviewed` forward. Skip ads,
  brand partnerships, celebrity clips and covers with loud lettering (or crop the lettering off).

## Instagram access

- Uses Meta's Business Discovery, which only sees business and creator accounts.
- It needs a Meta app, plus the owner's Instagram creator account linked to a Facebook Page. All three
  exist. The app and Page still carry the project's first name, Open House. Deleting the Page breaks access.
- Token permissions: `instagram_basic`, `instagram_manage_insights`, `pages_show_list`,
  `pages_read_engagement`, `business_management`, `ads_read` (the last two because a business portfolio
  owns the Page).
- Tokens from Meta's Graph API Explorer last hours. A long-lived one lasts about 60 days and must be
  renewed before it expires.
- **The token is saved as the GitHub Actions secret `INSTAGRAM_TOKEN`.** Nobody can read it back, and
  nobody needs to: any tool can start a run with `gh workflow run collect.yml`. GitHub then runs both
  collectors and puts what's new on a `new-stories-…` branch. Review it, then open a PR.
- To run `instagram.py` elsewhere, put a token in a private `.env` file (copy `.env.example`; git
  ignores it), or in a Claude cloud session use a network secret for `graph.facebook.com`.
- Never print a token, commit it, or ask for it in chat.
- **GitHub is a temporary home for the token.** The owner plans to move it to Google Cloud once the
  project's infrastructure is decided. GitHub can't show a saved token, so moving means making a new
  one in Meta, then cancelling the old one and deleting the GitHub secret.
- `me/accounts` returning an empty list means the token can't see the Page, not that the code is broken.
- Cover pictures come from `scontent-*.cdninstagram.com`. The exact host varies, so a new one may have
  to be allowed in the environment.

## Known limits

- Some home sites refuse automated readers (Remodelaholic, Young House Love). They are left out.
- YouTube's rules don't allow automated reading of its channel feeds.
- The owner's private preview is a claude.ai artifact titled "Vitrine" (find it with `list_artifacts`).
  It can't load outside pictures, so photos are uploaded with it, at most 256 files per call.
- **Photo rights are not settled.** The photos and headlines belong to the sites and creators they come from.
