# Vitrine infrastructure

**Status:** Designed 29 December 2026, revised the same day to have no login. Not approved for building;
nothing exists in Google Cloud yet.

Vitrine is a public website: anyone with the address can read it. Everything runs in its own project in the
owner's existing Google Cloud account. GitHub holds the code only. Stories and photos live in Google Cloud
Storage. Prices and limits were read on Google's own pages on the design date; read them again before building.

## The parts

```mermaid
flowchart TD
  F["Magazine and blog feeds"] --> J["Collecting job, daily"]
  J --> W["Waiting bucket"]
  W --> R["Weekly review, owner says OK"]
  R --> L["Live bucket: site folder"]
  R --> H["Live bucket: held folder"]
  H -->|"The site says yes"| L
  L --> S["Public website"]
  G["Code on GitHub main"] --> B["Cloud Build"]
  B --> S
  B --> J
```

### Website

- One Cloud Run service holds `site/index.html` and a small web server.
- The live bucket's `site/` folder is [mounted read-only](https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts),
  so `items.json` and `img/…` are served at the same address as the page, as it expects.
- Anyone may visit. Cloud Run's own access check is [turned off for this service](https://docs.cloud.google.com/run/docs/authenticating/public),
  which is Google's recommended way to make one public. Both buckets stay non-public.
- The server answers only for the page, `items.json`, `img/…` and `robots.txt`. Anything else gets "not found".
- Browsers keep photos for a day, so a repeat visit doesn't download them again. They check `items.json` every
  time, so a story we take down leaves the page at once. A copy already in someone's browser can last that day.
- `robots.txt` asks search engines and other bots to leave the photos alone. Well-behaved ones will.
- The page's footer gives sites a way to ask us to take their stories down.
- A room with no stories is hidden until it has some.

### Which stories are shown

**The rule: stories from a site whose rules ask for permission first aren't shown until that site says yes.**
The owner confirmed it on 29 December 2026. What each site's rules say is in [`sources.md`](sources.md).

Today's 132 articles:

| Site | Articles | Photos | Status |
|---|---|---|---|
| Design Milk | 23 | 39 | Shown |
| Addicted 2 Decorating | 16 | 18 | Shown |
| Remodelista | 52 | 82 | Held |
| Dezeen | 33 | 62 | Held |
| Apartment Therapy | 8 | 12 | Held |

- **Shown: 39 articles. Held: 93.** That leaves Dining room 16, Living room 10, Outdoor 5, Kitchen 3, Bathroom 2
  and Bedroom 0, so Bedroom is hidden today. Some articles are in two rooms and some in none.
- **Held** means kept in `held/` in the live bucket, which the website can't serve. Its `items.json` and `img/`
  have the same form as the ones in `site/`.
- `held/sites.json` records each site's status: shown or held, why, and the date. Permission emails stay with
  the owner, never on GitHub.
- New stories come only from the five sites in `sources.md`, all shown. Remodelista, Dezeen and Apartment
  Therapy are no longer collected; the articles we have from them stay held.
- A new source starts as held until someone has read its rules. Finding no rule isn't a yes, only a lower risk.

**When a site says yes:** note it in `sites.json`, copy its photos from `held/img/` to `site/img/`, add its stories
to `site/items.json`, then remove them from `held/`. If the yes covers only some stories, move only those.

**When a site asks us to take its stories down, or changes its rules:** mark it held first. Copy its stories
and photos to `held/`, take them out of `site/items.json`, then delete the photos from `site/img/`. The website
stops serving them within about a minute. If the site wants our copies gone too, delete them from `held/` and
waiting, and add their IDs to `rejected.json` so they aren't collected again. Google still keeps the deleted
files, not public, for the 90 days under "Undo".

### Collecting job

- One Cloud Run job runs `collect.py`, started [once a day by Cloud Scheduler](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule).
  Daily was chosen when Apartment Therapy's feed held only 3.4 days of posts. It is no longer collected, and the
  five feeds now each reach back 27 days or more, so weekly would also work. Decide before building.
- Each run writes a new folder in the waiting bucket, named by date and run. Photos go first and the
  folder's `items.json` goes last. **A folder without `items.json` is unfinished and is ignored.**
- The job can't replace or delete files and can't write to the live bucket, so a broken or repeated run
  can't damage existing stories.

### Storage

Two buckets in Iowa (`us-central1`), the same region as Cloud Run. Both have
[public access prevention](https://docs.cloud.google.com/storage/docs/public-access-prevention) on.

| Bucket | Holds |
|---|---|
| Live | `site/`: the stories shown, and the only folder the website mounts. `held/`: stories waiting for a yes, and `sites.json`. `rejected.json`: the IDs of stories turned down |
| Waiting | One folder per collecting run, deleted after 90 days by a lifecycle rule |

### Review

Once a week, in a Claude session:

1. Read the finished waiting folders. Leave out IDs already in `site/items.json`, `held/items.json` or
   `rejected.json`.
2. Check photos, headlines, rooms and topics, write a headline for any story marked
   "[Write our own headline]", and show the owner the picks in the chat, marked "shown" or
   "held" by their site's status in `held/sites.json`.
3. After the owner's OK, copy the photos first: to `site/img/` for shown sites, to `held/img/` for held ones.
4. Then replace the matching `items.json`, [only if it hasn't changed since it was read](https://docs.cloud.google.com/storage/docs/request-preconditions).
   Update `rejected.json` the same way.
5. Act on any answers from sites: move their stories in or out as above. A takedown doesn't wait for the
   weekly review.

New stories show on the website within about a minute.

### Code updates

- A Cloud Build trigger [connected to the GitHub repository](https://docs.cloud.google.com/run/docs/continuous-deployment)
  builds the website and the job after a merge to `main`, and updates both.
- It runs for `main` only, never for pull requests, because the repository is public.
- Google connects to GitHub, so GitHub never holds a Google key.

### Undo

- [Soft delete](https://docs.cloud.google.com/storage/docs/soft-delete) keeps deleted and overwritten
  files. Set it to the 90-day maximum on the live bucket (Google's default is 7 days).
- Kept files are billed like normal storage, which is $0 at this size.
- Object versioning isn't needed as well: soft delete covers both deleting and overwriting.

### Failure emails

Cloud Monitoring emails the owner when a run fails. A feed that can't be read counts as a failure, but
the other feeds' stories are still saved.

### Spend stop

- A [$5 monthly spend cap](https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps) on Cloud
  Run, in this project only, pauses the website and the job until next month, or until the owner lifts it.
- **It isn't instant and it isn't a promise of $5.** Google bills whatever is used before it takes effect. It
  doesn't cover Cloud Storage either, though a paused website stops opening photos. See "Being public".
- A normal budget alert for the project also emails the owner at $1. It only warns.
- The website runs [at most two copies at once](https://docs.cloud.google.com/run/docs/configuring/max-instances).
  Google can briefly go over that. Raise it if real visitors have to wait.

## Who may do what

Names are placeholders. Give each identity only these roles, on the named bucket or service, never on the
whole project. [Storage roles](https://docs.cloud.google.com/storage/docs/access-control/iam-roles),
[Cloud Run roles](https://docs.cloud.google.com/run/docs/reference/iam/roles).

| Identity | May do | Role |
|---|---|---|
| `website` | Read the live bucket. Only `site/` is mounted | Storage Object Viewer |
| `collector` | Read both buckets, add files to waiting | Storage Object Viewer on both, Storage Object Creator on waiting |
| `reviewer` | Read waiting; read, add, replace, delete and restore in live | Storage Object Viewer on waiting, Storage Object User on live |
| `timer` | Start the collecting job | Cloud Run Invoker on the job |
| `builder` | Build the code, update the website and job | The build and deploy roles in Google's guide above |

Visitors need no identity or role. They reach the website, never a bucket.

**One key is needed: the reviewer's.** It is a service-account key, saved as a network secret in Claude's
settings, so sessions can use it without holding the key file.

- It can't change bucket settings, so it can't shorten the 90-day undo.
- Every session that uses those settings can use it, and it doesn't expire by itself.
- If it leaks: cancel it, then restore the live files.

No other identity needs a stored key, and we keep nothing in Secret Manager ourselves.

## Costs a month

| Part | Quiet month, up to 200 visits | 1,000 visits | 50,000 visits |
|---|---|---|---|
| Data sent to visitors | $0 | $0.48 | $29.88 |
| Opening photos in storage | under $0.01 | $0.10 | $5.98 |
| Running the website | $0 | $0 | $2.88 |
| Everything else | $0 | $0 | $0 |
| **Total** | **under $0.01** | **about $0.58** | **about $39** |

From 1 September 2027 at the earliest, add $0.35 a month for the failure emails.

**The sums.** Numbers marked * are estimates, because nothing has run yet. A visit is taken as 100 files* and
5 MB*. That is high for today's 39 articles, which have 57 photos.

- **Data:** 1 GB is free, then $0.12 a GB to most countries.
  - 200 visits × 5 MB = 1 GB: $0.
  - 1,000 visits × 5 MB = 5 GB. 4 × $0.12 = $0.48.
  - 50,000 visits × 5 MB = 250 GB. 249 × $0.12 = $29.88.
- **Opening photos:** visits × 100 files × 3 storage requests*. 50,000 are free, then $0.0004 a thousand.
  - 200 visits: 60,000 requests, 10,000 paid = $0.004.
  - 1,000 visits: 300,000 requests, 250,000 paid = $0.10.
  - 50,000 visits: 15 million requests, 14.95 million paid = $5.98.
- **Running:** visits × 100 requests, and visits × 5 seconds*.
  - 1,000 visits: 100,000 requests and 5,000 seconds, both free.
  - 50,000 visits: 5 million requests minus 2 million free, at $0.40 a million = $1.20. Then 250,000 seconds
    minus 180,000 free, at $0.000024 = $1.68. Together $2.88.
- **Files after a year:** 23 MB now + 1,200 approved stories* × 0.17 MB (209 MB) + about 68 MB waiting = 0.3 GB.
- **More sources:** three times the stories is about 0.9 GB after a year, still free.

**Free amounts, and use in a quiet month**

| Part | Free each month | Then | Quiet month, 200 visits |
|---|---|---|---|
| [Cloud Run website](https://cloud.google.com/run/pricing) | 2 million requests, 180,000 seconds | $0.40 a million, $0.000024 a second | 20,000 requests, 1,000 seconds* |
| [Data to visitors](https://cloud.google.com/vpc/network-pricing) | 1 GB | $0.12 a GB, more to a few countries | 1 GB* |
| [Keeping files](https://cloud.google.com/storage/pricing) | 5 GB | $0.02 a GB | 0.02 GB, 0.3 GB after a year* |
| [Saving and listing files](https://cloud.google.com/storage/pricing) | 5,000 requests | $0.005 a thousand | 450* |
| [Opening files](https://cloud.google.com/storage/pricing) | 50,000 requests | $0.0004 a thousand | 60,000 for visits, about 3,000 for collecting and review* |
| [Collecting job](https://cloud.google.com/run/pricing) | 240,000 seconds | $0.000018 a second | 30 runs × 10 min* = 18,000 seconds |
| [Cloud Scheduler](https://cloud.google.com/scheduler/pricing) | 3 timers | $0.10 each | 1 |
| [Cloud Build](https://cloud.google.com/build/pricing) | 2,500 minutes | $0.006 a minute | 30 minutes* |
| [Artifact Registry](https://cloud.google.com/artifact-registry/pricing) | 0.5 GB | $0.10 a GB | 0.3 GB* |
| [Failure alert](https://cloud.google.com/stackdriver/pricing) | Free until 1 September 2027 at the earliest | $0.35 | 1 |

Traffic from storage to Cloud Run in the same region is free. Storage's free amounts apply only in Iowa,
Oregon and South Carolina.

**Free amounts are shared across the whole billing account,** not given to each project. If other use had
already taken all of them, a quiet month would still cost under $1.

### Being public

- **Bots count as visits.** They find every public address, and some ignore `robots.txt`. One that downloads all
  57 photos (about 6 MB*) every day adds about 0.2 GB a month, or $0.02.
- **The limit on running copies holds down computer time, not data.** Two copies can still send a lot of photos.
- **Keeping photos in the browser helps with people who come back,** not with new visitors or bots.
- **When the $5 stop would act** depends on whether it counts data, which isn't confirmed. It uses list prices
  before free amounts: about $0.32 for the job, $0.00016 a visit for running and $0.0006 a visit for data.
  - If it counts data: at about 6,000 visits, with a real bill of about $4.
  - If it doesn't: at about 29,000 visits, with a real bill of about $21.
- A month of 50,000 visits needs a higher stop, or the website pauses partway.

## Limits

- **Mounted buckets have no file locking:** the last write wins. So the website only reads, and the job and
  the review use the storage API, not a mount.
- **Folder guessing (`implicit-dirs`) is on by default** and adds a list request, over ten times the price
  of a read, to each file lookup. Turn it off. Then `site/` and `site/img/` need empty folder objects, or
  the website won't find the photos.
- **The spend cap isn't instant,** counts list prices before free amounts, and leaves out storage.
- **Being held is a matter of folders.** The website's identity could read `held/`, but only `site/` is mounted.
  The check in the build order proves nothing held gets out.
- **Unreviewed stories disappear after 90 days** in the waiting bucket.
- **Undo doesn't cover losing the whole Google account or project.** A deleted project's storage is kept
  only for the shorter of the 90 days and Google's project recovery period.

## Moving today's stories in

The only complete copy is the owner's private preview: 132 articles and 213 photos, about 23 MB.

1. Save the preview's `items.json` and `img/`, and note each file's SHA-256 from the preview's file list.
2. Split `items.json` by the rule above: 39 articles for `site/`, 93 for `held/`. Write `held/sites.json`.
3. Copy the photos to the matching folder: 57 to `site/img/` and 156 to `held/img/`. One held photo,
   `de919e2c03-big.jpg`, isn't marked in `items.json`, so go by the file names. Then copy the two lists.
4. Download everything again. All 213 photos must match their SHA-256, and the two lists together must hold
   the same 132 articles, unchanged, with none in both.
5. Test the undo: overwrite a test file, delete it, and restore it.
6. Keep the preview untouched until steps 4 and 5 and the first weekly review have worked. Google Cloud is
   then the content's home.

## Build order

Nothing below starts before the owner's OK.

1. Write the website server, the job and the build file. Change `collect.py`. In `site/index.html`, hide a room
   with no stories everywhere: today its door is hidden, but the menu inside the other rooms still lists it and
   its address stops with an error. The six chosen door photos are all from held stories, so pick new ones
   from the shown stories. Add the takedown contact. Change `tests/check.js`, which expects stories in
   every room. Test without touching Google.
2. The owner pastes one prompt into Claude in Chrome. It makes a separate project for Vitrine in the owner's
   existing Google Cloud account and links it to the billing account already there. It sets up the buckets,
   identities, timer, alerts and spend stop, connects GitHub, saves the reviewer's key and tests it all. It
   touches no other project, and stops only for passwords and codes, or for a card if none is on file.
3. Move the stories in, split into shown and held, and check every file. Then, before the website opens to
   anyone, write our own headlines for the 16 Addicted 2 Decorating stories: they still use the site's, and its
   rules forbid copying its text. New ones arrive as "[Write our own headline]", to be written at review.
4. Check, without signing in to anything:
   - the page, `items.json` and a shown photo open;
   - `items.json` has no story from a held site;
   - all 156 held photos, `held/items.json`, `held/sites.json` and `rejected.json` give "not found" at the
     website's address;
   - neither bucket opens a file or a list at Google's own storage address.
5. Run the first collection, then do the first weekly review with the owner. Move one story to `held/` and
   back, and check that the website follows.
6. Record the host, address and deploy steps in `AGENTS.md`.
7. Suggest deleting the old, unused Meta key from GitHub and cancelling it in Meta. The owner decides.

Permission requests can go out at any time. The website doesn't wait for the answers.

## What `collect.py` needs

- **Know what to skip:** IDs in `site/items.json`, `held/items.json`, finished waiting folders and
  `rejected.json`. Without the held list, held stories would come back every day.
- **Save only new stories,** in a new folder, with `items.json` last. Today it rewrites one whole list.
- **Work on a temporary local copy,** then upload with the storage API.
- **Report a failing feed.** Today it prints the error and exits normally. It should save the other feeds'
  stories, then exit with an error.
- **Keep working locally** with `content/` and `CONTENT_DIR`.

## Options rejected

- **A login in front of the website:** not needed for a site anyone may read. Google's
  [Identity-Aware Proxy](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run) can be
  turned on later, at the same address.
- **[Firebase Hosting](https://firebase.google.com/docs/hosting):** made for public static sites, with a
  worldwide network and [more free data](https://firebase.google.com/docs/hosting/usage-quotas-pricing), 10 GB a
  month. But its files change only when the site is published again, so every weekly review and takedown would
  need that. It can pass visitors on to Cloud Run instead, which only adds a part. Nothing here needs accounts
  or a database. Worth another look if visitors get accounts or saved articles.
- **Photos inside the website's build:** every weekly review would mean rebuilding the site.
- **Collecting weekly:** would have missed about half of Apartment Therapy's posts. That reason went away with
  the new source list; see "Collecting job".
- **Review on a private page where the owner approves each story:** needs no key, but is a weekly chore for
  the owner and more to build. It is the fallback if the reviewer's key can't be saved.
- **GitHub Actions sending code to Google:** possible [without a stored key](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines),
  but more to set up.
- **Review through a GitHub branch:** stories and photos don't belong on GitHub.

## Not confirmed

- **Nobody has tested whether Claude in Chrome can create the reviewer's key and save it in Claude's
  settings in one go.**
- Whether the owner's Claude settings offer the type "GCP access token (with Service Account Key)".
  [Claude's documentation](https://claude.com/docs/claude-tag/admins/add-connections) lists it, but
  [some account roles get a shorter form](https://code.claude.com/docs/en/cloud-environments#add-network-secrets).
- The rules of Dezeen and Apartment Therapy were seen only in search results, because both refuse automated
  readers.
- **Addicted 2 Decorating's 16 stories may need a yes too.** [Its rules](https://www.addicted2decorating.com/terms-conditions)
  allow its own photos with a credit and link, but not edited or altered without written approval. We resize
  photos, and the page crops some. Ask, and hold them if the answer is no. They also forbid copying its text,
  and all 16 headlines are the site's own; see step 3 of the build order.
- Which address the takedown contact uses. The owner chooses it at build time.
- That the existing billing account is a paid one, not a trial, with a card on file. It very likely is.
- Whether the spend cap counts data sent to visitors, the biggest public cost.
- How many storage requests each photo takes. Three is assumed, with nothing reused.
