# Vitrine infrastructure

**Status:** Designed 29 December 2026. Not approved for building; nothing exists in Google Cloud yet.

Everything runs in the owner's Google Cloud, privately at first. GitHub holds the code only. Stories and
photos live in Google Cloud Storage. Prices and limits were read on Google's own pages on the design date;
read them again before building.

## The parts

```mermaid
flowchart TD
  F["Magazine and blog feeds"] --> J["Collecting job, daily"]
  J --> W["Waiting bucket"]
  W --> R["Weekly review, owner says OK"]
  R --> L["Live bucket"]
  L --> S["Website, behind a login"]
  G["Code on GitHub main"] --> B["Cloud Build"]
  B --> S
  B --> J
```

### Website

- One Cloud Run service holds `site/index.html` and a small web server.
- The live bucket is [mounted read-only](https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts),
  so `items.json` and `img/…` are served at the same address as the page, as it expects.
- [Identity-Aware Proxy](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run),
  turned on directly on the service, asks for a Google login. It covers the page, stories and photos.
  Guests use their own Google account once added.
- Going public later means turning the login off. The host and address stay the same.

### Collecting job

- One Cloud Run job runs `collect.py`, started [once a day by Cloud Scheduler](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule).
  Daily, because one feed held only 3.4 days of posts when checked.
- Each run writes a new folder in the waiting bucket, named by date and run. Photos go first and the
  folder's `items.json` goes last. **A folder without `items.json` is unfinished and is ignored.**
- The job can't replace or delete files and can't write to the live bucket, so a broken or repeated run
  can't damage existing stories.

### Storage

Two buckets in Iowa (`us-central1`), the same region as Cloud Run. Both have
[public access prevention](https://docs.cloud.google.com/storage/docs/public-access-prevention) on.

| Bucket | Holds |
|---|---|
| Live | `site/items.json` and `site/img/` (the only folder the website mounts), and `rejected.json`, the IDs of stories turned down |
| Waiting | One folder per collecting run, deleted after 90 days by a lifecycle rule |

### Review

Once a week, in a Claude session:

1. Read the finished waiting folders. Leave out IDs already in the live list or in `rejected.json`.
2. Check photos, headlines, rooms and topics, and show the owner the picks in the chat.
3. After the owner's OK, copy the photos to the live bucket first.
4. Then replace the live `items.json`, [only if it hasn't changed since it was read](https://docs.cloud.google.com/storage/docs/request-preconditions).
   Update `rejected.json` the same way.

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
  Run pauses the website and the job until next month, or until the owner lifts it.
- It doesn't cover Cloud Storage, so a normal budget alert also emails the owner at $1.
- A limit on how many copies of the website run at once keeps computer time down.

## Who may do what

Names are placeholders. Give each identity only these roles, on the named bucket or service, never on the
whole project. [Storage roles](https://docs.cloud.google.com/storage/docs/access-control/iam-roles),
[Cloud Run roles](https://docs.cloud.google.com/run/docs/reference/iam/roles).

| Identity | May do | Role |
|---|---|---|
| `website` | Read the live bucket | Storage Object Viewer |
| `collector` | Read both buckets, add files to waiting | Storage Object Viewer on both, Storage Object Creator on waiting |
| `reviewer` | Read waiting; read, add, replace, delete and restore in live | Storage Object Viewer on waiting, Storage Object User on live |
| `timer` | Start the collecting job | Cloud Run Invoker on the job |
| `builder` | Build the code, update the website and job | The build and deploy roles in Google's guide above |
| Login service | Pass signed-in visitors to the website | Cloud Run Invoker on the website |
| Owner and guests | Open the website | IAP-secured Web App User |

**One key is needed: the reviewer's.** It is a service-account key, saved as a network secret in Claude's
settings, so sessions can use it without holding the key file.

- It can't change bucket settings, so it can't shorten the 90-day undo.
- Every session that uses those settings can use it, and it doesn't expire by itself.
- If it leaks: cancel it, then restore the live files.

No other identity needs a stored key, and we keep nothing in Secret Manager ourselves.

## Costs a month

| Part | Private | After a year | Public, 50,000 visits |
|---|---|---|---|
| Data sent to visitors | $0 | $0 | $29.88 |
| Opening photos in storage | $0 | $0 | $5.98 |
| Running the website | $0 | $0 | $2.88 |
| Failure emails | $0 | $0.35 | $0 |
| Everything else | $0 | $0 | $0 |
| **Total** | **$0** | **$0.35** | **about $39** |

**The sums.** Numbers marked * are estimates, because nothing has run yet.

- **Data, public:** 50,000 visits × 5 MB* = 250 GB. 1 GB is free, so 249 × $0.12 = $29.88.
- **Opening photos, public:** 50,000 visits × 100 files* × 3 storage requests* = 15 million. Minus
  50,000 free, at $0.0004 a thousand = $5.98.
- **Running, public:** 5 million requests minus 2 million free, at $0.40 a million = $1.20. Then
  50,000 visits × 5 seconds* = 250,000 seconds, minus 180,000 free, at $0.000024 = $1.68. Together $2.88.
- **Files after a year:** 23 MB now + 1,200 approved stories* × 0.17 MB (209 MB) + about 68 MB waiting = 0.3 GB.
- **More sources:** three times the stories is about 0.9 GB after a year, still free.

**Free amounts, and use while private**

| Part | Free each month | Then | Private use |
|---|---|---|---|
| [Cloud Run website](https://cloud.google.com/run/pricing) | 2 million requests, 180,000 seconds | $0.40 a million, $0.000024 a second | 6,000 requests* |
| [Data to visitors](https://cloud.google.com/vpc/network-pricing) | 1 GB | $0.12 a GB | 0.3 GB* |
| [Keeping files](https://cloud.google.com/storage/pricing) | 5 GB | $0.02 a GB | 0.02 GB, 0.3 GB after a year* |
| [Saving and listing files](https://cloud.google.com/storage/pricing) | 5,000 requests | $0.005 a thousand | 450* |
| [Opening files](https://cloud.google.com/storage/pricing) | 50,000 requests | $0.0004 a thousand | 21,000* |
| [Collecting job](https://cloud.google.com/run/pricing) | 240,000 seconds | $0.000018 a second | 30 runs × 10 min* = 18,000 seconds |
| [Cloud Scheduler](https://cloud.google.com/scheduler/pricing) | 3 timers | $0.10 each | 1 |
| [Cloud Build](https://cloud.google.com/build/pricing) | 2,500 minutes | $0.006 a minute | 30 minutes* |
| [Artifact Registry](https://cloud.google.com/artifact-registry/pricing) | 0.5 GB | $0.10 a GB | 0.3 GB* |
| [Failure alert](https://cloud.google.com/stackdriver/pricing) | Free until 1 September 2027 at the earliest | $0.35 | 1 |

The [login](https://cloud.google.com/iap/pricing) and traffic from storage to Cloud Run in the same region
are free. Storage's free amounts apply only in Iowa, Oregon and South Carolina. Free amounts are shared
with anything else on the same billing account.

## Limits

- **Mounted buckets have no file locking:** the last write wins. So the website only reads, and the job and
  the review use the storage API, not a mount.
- **Folder guessing (`implicit-dirs`) is on by default** and adds a list request, over ten times the price
  of a read, to each file lookup. Turn it off. Then `site/` and `site/img/` need empty folder objects, or
  the website won't find the photos.
- **The spend cap isn't instant,** and it counts list prices before free amounts. A public month like the
  one above needs a higher cap.
- **Unreviewed stories disappear after 90 days** in the waiting bucket.
- **Undo doesn't cover losing the whole Google account or project.** A deleted project's storage is kept
  only for the shorter of the 90 days and Google's project recovery period.
- **Turning the login on for the first time** needs the Google Cloud console if the project has no
  organization, and an "External" audience.
- **A free-trial account must be [moved to a paid one](https://docs.cloud.google.com/free/docs/free-cloud-features)**
  or everything stops when the trial ends. The free amounts stay.

## Moving today's stories in

The only complete copy is the owner's private preview: 132 articles and 213 photos, about 23 MB.

1. Save the preview's `items.json` and `img/`, and note each file's SHA-256 from the preview's file list.
2. Copy all 214 files to the live bucket.
3. Download them again and compare every SHA-256. All must match.
4. Test the undo: overwrite a test file, delete it, and restore it.
5. Keep the preview untouched until steps 3 and 4 and the first weekly review have worked. Google Cloud is
   then the content's home.

## Build order

Nothing below starts before the owner's OK, with a card on file and the $5 stop.

1. Write the website server, the job and the build file. Change `collect.py`. Test without touching Google.
2. The owner pastes one prompt into Claude in Chrome. It sets up the project, buckets, identities, login,
   timer, alerts and spend stop, connects GitHub, saves the reviewer's key and tests it all. It stops only
   for passwords, codes and card details.
3. Move the stories in and check every file.
4. Check that the page, `items.json` and a photo don't open without the login. Run the first collection.
5. Do the first weekly review with the owner.
6. Record the host, address and deploy steps in `AGENTS.md`.
7. Suggest deleting the old, unused Meta key from GitHub and cancelling it in Meta. The owner decides.

Photo rights must be settled before the site goes public.

## What `collect.py` needs

- **Know what to skip:** IDs in the live list, in finished waiting folders and in `rejected.json`.
- **Save only new stories,** in a new folder, with `items.json` last. Today it rewrites one whole list.
- **Work on a temporary local copy,** then upload with the storage API.
- **Report a failing feed.** Today it prints the error and exits normally. It should save the other feeds'
  stories, then exit with an error.
- **Keep working locally** with `content/` and `CONTENT_DIR`.

## Options rejected

- **Photos inside the website's build:** every weekly review would mean rebuilding the site.
- **Collecting weekly:** would miss about half of the busiest feed's posts.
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
- Whether the spend cap counts data sent to visitors, the biggest public cost.
- How many storage requests each photo takes. Three is assumed, with nothing reused.
