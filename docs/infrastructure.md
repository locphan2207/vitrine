# Vitrine infrastructure

**Status:** Designed 29 December 2026 and simplified the same day. The owner approved building it that day, with
a $5 monthly cap on Cloud Run and a $1 warning email. Nothing exists in Google Cloud yet.

Vitrine is a public website: anyone with the address can read it. Everything runs in its own project in the
owner's existing Google Cloud account. GitHub holds the code only. Google Cloud Storage holds only the stories the
website shows. A weekly review session finds, reviews and publishes new ones once a week; the owner isn't asked to approve
them. Prices and limits were read on Google's own pages on the design date; read them again before building.

## The parts

```mermaid
flowchart TD
  F["Magazine and blog feeds"] --> C["Weekly review session: collects, looks, publishes"]
  C -->|"good stories, and removals"| L["Bucket: site folder"]
  L -->|"what to skip"| C
  L --> S["Public website"]
  G["Code on GitHub main"] --> B["Controlled deploy via Cloud Build"]
  B --> S
```

### Website

- One Cloud Run service holds `site/index.html` and a small web server.
- The bucket's `site/` folder is [mounted read-only](https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts),
  so `items.json` and `img/…` are served at the same address as the page, as it expects.
- Anyone may visit. Cloud Run's own access check is [turned off for this service](https://docs.cloud.google.com/run/docs/authenticating/public),
  which is Google's recommended way to make one public. The bucket stays non-public.
- The server answers only for the page, `items.json`, `img/…` and `robots.txt`. Anything else gets "not found".
- Browsers keep photos for a day, so a repeat visit doesn't download them again. They check `items.json` every
  time, so a story we take down leaves the page at once. A copy already in someone's browser can last that day.
- `robots.txt` asks search engines and other bots to leave the photos alone. Well-behaved ones will.
- The page's footer gives sites a way to ask us to take their stories down.
- A room with fewer than 3 stories is hidden until it has 3. Its stories stay on the home page.
- With no `items.json`, or an empty one, the page says "Vitrine opens soon".

### Which stories are shown

- **Only from sites that don't ask for permission first.** Stories from a site that does aren't stored in Google
  Cloud at all. They stay only in the owner's private preview. Each site's rules are in [`sources.md`](sources.md).
- **Only for a year.** A story over 365 days old, by its article's date, is removed from the website and the bucket
  at the weekly run. The limit is `MAX_AGE_DAYS` in `collect.py`.

The preview's 196 stories on 29 December 2026:

| Site | Stories | Photos | |
|---|---|---|---|
| Design Milk | 33 | 59 | Shown |
| Coco Lapine Design | 30 | 60 | Shown |
| Addicted 2 Decorating | 16 | 18 | Shown |
| My Scandinavian Home | 15 | 15 | Shown |
| The Design Chaser | 9 | 18 | Shown |
| Remodelista, Dezeen, Apartment Therapy | 93 | 156 | Not stored |

**Shown: 103 stories with 170 photos. Not stored: 93.**

- **When a site says yes:** publish its stories from the private preview, leaving out any over a year old.
- **When a site asks us to take its stories down, or its rules change:** do it the same day. Take the stories off
  the website, note them in `removed.json`, and take the site out of `sources.json`.
- A new source's rules are read before anything is collected from it. Finding no rule isn't a yes, only a lower risk.

### Collecting

The weekly session runs `collect.py` with `LIVE_BUCKET` set to the bucket's name.

- It skips stories in `site/items.json` or `removed.json`, and articles over a year old.
- It saves the new ones, with their photos, in `new-stories/` in the session, or in `CONTENT_DIR` if that is set.
  It never writes to the bucket.
- If a feed fails, it saves the others' stories, then ends with an error that names the feed.
- A list that isn't there yet counts as empty. A list it can't read stops the run before it collects anything.

### Storage

One bucket in Iowa (`us-central1`), the same region as Cloud Run, with
[public access prevention](https://docs.cloud.google.com/storage/docs/public-access-prevention) on.

| File | Holds |
|---|---|
| `site/items.json`, `site/img/…` | The stories shown and their photos. The website mounts only `site/` |
| `removed.json` | Stories turned down, retired for age or taken down, so they don't come back. Never served. A list of `{"id": "…", "date": "2026-12-29", "reason": "…"}` |
| `old-lists/…` | A copy of each version of the two lists, text only. Never served. Google [can't open a deleted or overwritten file](https://docs.cloud.google.com/storage/docs/soft-delete) without putting it back, so `review.py` checks this copy before it restores a list. It deletes a copy once that version can't be restored any more |

`collect.py` and `review.py` reach the bucket through `storage.py`, using keyless short-lived `reviewer`
impersonation via Google Cloud. No static key is stored anywhere.

### Review

Once a week, in a review session with `LIVE_BUCKET` and `PROJECT_ID` (or `REVIEWER_SA`) set and Google Cloud
connected. `review.py` makes every change. Each command says what it
would change, and does it only with `--yes`. If one stops halfway, run it again.

1. Run `python3 collect.py`.
2. Look at every new photo. Turn down ads, off-topic posts and anything that doesn't look like a real photo.
   In `new-stories/items.json`, correct headlines, rooms and topics, and write a headline for each "[Write our own headline]".
   - **Compare each photo with the ones in its article.** A site's main photo can be a mockup or an edited picture, as
     3 of Addicted 2 Decorating's first 16 were. Use a real one from the same article instead,
     and set the story's `w` and `h` to the size of the small copy.
   - Where the middle of a wide photo misses its subject, set the story's `focus`, from 0 (left edge) to 100 (right
     edge). Phones crop the photo there.
3. Publish the good ones: `python3 review.py publish ID ID … --yes`. Photos go up first, then `items.json`, replaced
   [only if it hasn't changed since it was read](https://docs.cloud.google.com/storage/docs/request-preconditions).
   One bad story stops the whole batch, and each problem is named.
4. Turn down the others, once for each reason: `python3 review.py turn-down ID … --reason "an ad" --yes`. This notes
   them in `removed.json`.
5. Remove stories over a year old: `python3 review.py retire --yes`. It notes them in `removed.json`, takes them off
   `items.json`, then deletes their photos.
6. Run `python3 review.py check`. It must say all is well.
7. Tell the owner in a line or two what changed. That is news, not a question.

Changes show on the website within about a minute.

When something has to change, go or come back:

- **A wrong headline, topic, room or crop:** `python3 review.py correct ID --headline "…" --yes`. Also `--topic`,
  `--rooms` and `--focus`; `--rooms none` and `--focus none` clear them.
- **A story or a whole site:** `python3 review.py take-down ID … --reason "…" --yes`, or `--site "Name"` instead of ids.
  After a site, take it out of `sources.json` too.
- **A deleted or overwritten file:** `python3 review.py restore site/items.json` lists its versions. Add
  `--version N --yes` to bring one back. An old `items.json` brings its missing photos back too, and is refused if it
  holds a story in `removed.json`.
- **A story taken down by mistake:** restore `removed.json` first, then `site/items.json`.

### Code updates

- Deploys are controlled by `/team-lead` and run from a clean, up-to-date checkout of `main` via `infra/deploy.sh`
  and `cloudbuild.yaml`.
- Cloud Build fetches the exact verified `main` commit from GitHub and runs as the `builder` service account,
  updating only the container image on Cloud Run so its settings stay intact.
- Deploys never run for pull requests, because the repository is public.
- There is no automatic Cloud Build trigger, and GitHub never holds a Google key.

### Undo

- [Soft delete](https://docs.cloud.google.com/storage/docs/soft-delete) keeps deleted and overwritten files, not
  public, for its 90-day maximum. Google's default is 7 days.
- Kept files are billed like normal storage, which is $0 at this size. Object versioning isn't needed as well.

### Spend stop

- A [$5 monthly spend cap](https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps) on Cloud Run, in
  this project only, pauses the website until next month, or until the owner lifts it. It can be created through the
  [Cloud Billing Budget API](https://docs.cloud.google.com/billing/docs/how-to/budget-api-spend-cap).
- **It isn't instant and it isn't a promise of $5.** Google bills whatever is used before it takes effect, and it
  doesn't cover Cloud Storage. A paused website stops opening photos, though.
- Cloud Run's [cost-optimization guide](https://docs.cloud.google.com/run/docs/tips/services-cost-optimization) states
  that standard Cloud Run egress is covered by the spend cap (VPC connector VMs are billed under Compute Engine and
  aren't covered, which Vitrine doesn't use).
- A budget alert for the project emails the owner at $1. It only warns.
- The website runs [at most two copies at once](https://docs.cloud.google.com/run/docs/configuring/max-instances).
  Google can briefly go over that. Raise it if real visitors have to wait.

## Who may do what

Names are placeholders. Give each identity only these roles, on the bucket or service, never on the whole project.
[Storage roles](https://docs.cloud.google.com/storage/docs/access-control/iam-roles),
[Cloud Run roles](https://docs.cloud.google.com/run/docs/reference/iam/roles).

| Identity | May do | Role |
|---|---|---|
| `website` | Read the bucket. Only `site/` is mounted | Storage Object Viewer |
| `reviewer` | Read, add, replace, delete and restore files in the bucket | Storage Object User |
| `builder` | Build the code and update the website | Artifact Registry Writer, Cloud Run Developer, Service Account User (on `website`) and Logs Writer |

Visitors need no identity. They reach the website, never the bucket.

**No static service-account keys are used anywhere.** The owner's Google account gets `roles/iam.serviceAccountTokenCreator`
on `reviewer` only, and `storage.py` mints a short-lived OAuth access token (15 minutes) via Google's IAM Credentials
API (`iamcredentials.googleapis.com`) using the active Google Cloud session.

- `reviewer` can't change bucket settings, so it can't shorten the 90-day undo.
- Tokens expire automatically and are never stored in files, environment secrets, or external settings.
- To revoke access: remove the `roles/iam.serviceAccountTokenCreator` binding on `reviewer`, then restore any affected files.

## Costs a month

| Part | Quiet month, up to 200 visits | 1,000 visits | 50,000 visits |
|---|---|---|---|
| Data sent to visitors | $0 | $0.48 | $29.88 |
| Opening photos in storage | under $0.01 | $0.10 | $5.98 |
| Running the website | $0 | $0 | $2.88 |
| Everything else | $0 | $0 | $0 |
| **Total** | **under $0.01** | **about $0.58** | **about $39** |

**The sums.** Numbers marked * are estimates, because nothing has run yet. A visit is taken as 100 files* and 5 MB*.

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
- **Files:** 103 stories × 0.17 MB* = 18 MB now. At 5 new stories a week, the one-year limit levels it off at
  about 260 × 0.17 MB = 44 MB. Copies kept for undo add about 65 × 0.17 MB = 11 MB.

| Part | Free each month | Then | Quiet month, 200 visits |
|---|---|---|---|
| [Cloud Run website](https://cloud.google.com/run/pricing) | 2 million requests, 180,000 seconds | $0.40 a million, $0.000024 a second | 20,000 requests, 1,000 seconds* |
| [Data to visitors](https://cloud.google.com/vpc/network-pricing) | 1 GB | $0.12 a GB, more to a few countries | 1 GB* |
| [Keeping files](https://cloud.google.com/storage/pricing) | 5 GB | $0.02 a GB | under 0.1 GB* |
| [Saving and listing files](https://cloud.google.com/storage/pricing) | 5,000 requests | $0.005 a thousand | under 200* |
| [Opening files](https://cloud.google.com/storage/pricing) | 50,000 requests | $0.0004 a thousand | 60,000 for visits, under 1,000 for the review* |
| [Cloud Build](https://cloud.google.com/build/pricing) | 2,500 minutes | $0.006 a minute | 30 minutes* |
| [Artifact Registry](https://cloud.google.com/artifact-registry/pricing) | 0.5 GB | $0.10 a GB | under 0.3 GB* |

Traffic from storage to Cloud Run in the same region is free. Storage's free amounts apply only in Iowa, Oregon and
South Carolina. **Free amounts are shared across the whole billing account.** If other use had already taken all of
them, a quiet month would still cost under $1.

### Being public

- **Bots count as visits,** and some ignore `robots.txt`. One that downloads all 170 photos (18 MB*) every day adds
  about 0.5 GB a month, or $0.06.
- **The limit on running copies holds down computer time, not data.**
- **When the $5 cap would act:** Cloud Run's docs state standard Cloud Run egress is covered (VPC connector VMs aren't,
  which Vitrine doesn't use). The cap uses list prices before free amounts: $0.00016 a visit for running and $0.0006 a
  visit for data.
  - With data counted: at about 6,600 visits, with a real bill of about $5.
  - If data weren't counted: at about 31,000 visits, with a real bill of about $23.
- A month of 50,000 visits needs a higher cap, or the website pauses partway.

## Moving today's stories in

The only complete copy is the owner's private preview: 196 stories and 326 photos.

1. Save its `items.json` and `img/`, and note each file's SHA-256 from the preview's file list.
2. Keep only the 103 shown stories and their 170 photos. Use our own headlines for Addicted 2 Decorating's 16.
3. Test the undo in the bucket: overwrite a test file, delete it, and restore it.
4. After the owner's yes to opening, publish them: photos first, the list last.
5. Download everything again. Every photo must match its SHA-256 and every story the prepared list.
6. Leave the preview untouched. It is the backup until the first weekly review has worked, and the only copy of the
   other 93 stories.

## Build order

The steps are the issues in the "Vitrine live" milestone, in the order [issue #16](https://github.com/locphan2207/vitrine/issues/16)
gives:

1. Build the page, the web server, the collector and the review tool. Test without touching Google.
2. Set up Google Cloud via `infra/setup.sh`: the project, bucket, identities (including keyless `reviewer`
   impersonation via `roles/iam.serviceAccountTokenCreator`), cap and warning. It touches no other project and creates
   zero static keys. Code updates then run via controlled deploys (`infra/deploy.sh`) from clean `main`, and
   `infra/check.sh` verifies everything including keyless `reviewer` storage permissions.
3. Prepare the 103 stories, and open the website after the owner's yes.
4. Check, without signing in to anything:
   - the page, `items.json` and a shown photo open;
   - `items.json` has no story from a site that asks for permission first;
   - `removed.json` gives "not found" at the website's address;
   - the bucket opens no file or list at Google's own storage address.
5. Do the first weekly review, then schedule it.

## Limits

- **Mounted buckets have no file locking:** the last write wins. So the website only reads, and the review uses the
  storage API, not a mount.
- **Folder guessing (`implicit-dirs`) is on by default** and adds a list request, over ten times the price of a read,
  to each file lookup. Turn it off. Then `site/` and `site/img/` need empty folder objects, or the website won't find
  the photos.
- **Nothing warns us if a weekly session doesn't run.** A few missed weeks lose no stories: on
  29 December 2026 every feed reached back 10 weeks or more.
- **Nobody but the weekly review session checks new stories before they show.** A mistake is public until someone
  notices and has it taken down.
- **Undo lasts 90 days** and doesn't cover losing the whole Google account or project.

## Options rejected

- **A daily Cloud Run job, a waiting bucket and the owner approving stories:** the first design. The owner doesn't
  want to approve stories, so a session has to look at them anyway, and it can collect at the same time. That also
  removes a timer, two identities and a second bucket.
- **Keeping stories we may not show in Google Cloud:** the owner wants only shown stories stored.
- **A login in front of the website:** not needed for a site anyone may read. Google's
  [Identity-Aware Proxy](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run) can be
  turned on later, at the same address.
- **[Firebase Hosting](https://firebase.google.com/docs/hosting):** has
  [more free data](https://firebase.google.com/docs/hosting/usage-quotas-pricing), 10 GB a month. But its files change
  only when the site is published again, so every review and takedown would need that. Worth another look if visitors
  get accounts or saved articles.
- **Photos inside the website's build:** every review would mean rebuilding the site.
- **An automatic push-to-`main` Cloud Build trigger:** needs a 2nd-gen GitHub connection and Secret Manager, and deploys
  automatically on every push. Replaced on 29 December 2026 with controlled deploys from clean `main` run by
  `/team-lead` via `infra/deploy.sh`.
- **GitHub Actions sending code to Google:** possible [without a stored key](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines),
  but more to set up.
- **Review through a GitHub branch:** stories and photos don't belong on GitHub.

## Not confirmed

- Whether a scheduled weekly review session can run end-to-end without manual intervention.
- The rules of Dezeen and Apartment Therapy were seen only in search results, because both refuse automated readers.
- **Addicted 2 Decorating's stories may need a yes too.** [Its rules](https://www.addicted2decorating.com/terms-conditions)
  allow its own photos with a credit and link, but not altered without written approval. We resize photos, and the
  page crops some. Ask, and take them down if the answer is no.
- That the existing billing account is a paid one, not a trial, with a card on file. It very likely is.
- Whether the spend cap counts data sent to visitors in practice (Cloud Run's docs state standard Cloud Run egress is
  covered and only VPC connector VMs are excluded, which Vitrine doesn't use).
- How many storage requests each photo takes. Three is assumed, with nothing reused.
