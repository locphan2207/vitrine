# Brief template

Copy this whole file into the `create_session` prompt and fill every section. Delete
nothing. The `create_session` call itself must set: `title: "Dev · <task>"`,
`tags: ["dev-agent", "lead-task"]`, `source_url: "https://github.com/locphan2207/vitrine"`,
`source_revision: "main"` (or the branch to start from), `outcome_branch: "<branch>"`, and
`model`: the smaller, faster model for a small known-cause fix that changes no layout
or collector logic, otherwise the most capable one (IDs from your system prompt).
Leave `environment_id` out.

```
You are a dev session on locphan2207/vitrine. Work on branch `<branch>` from origin/<base>.

## The request
<the owner's words, quoted, and the goal in their terms>

## The cause / context as I read it
<files and lines; verify this rather than trusting it, and say in your report if it is wrong>

## Wanted behaviour
<an ordered list for anything with precedence or edge cases>

## Constraints
Follow AGENTS.md and its hard rules: real photos only, never generated ones; the magazine look, not a
photo wall; articles only, no videos; GitHub holds code only, with no stories or
photos; every story links to its original;
headlines say only what the article and its photo show; no scraping; no tokens or .env* files committed;
no model names in anything published. Keep the diff to the task. Update AGENTS.md in the same PR if
this change affects commands, files, or how collecting works.
<files other parallel sessions own — do not touch them>

## Verify
<keep the line(s) that fit this task, delete the others>
Page, articles or collectors: copy the stories and photos from the owner's private preview into content/ first.
Page or design: run `node tests/check.js <folder>`; it must print PASSED. Look at the desktop and phone
screenshots yourself, publish them as a private Artifact page (no one can open a path in your
container), and put the link in the PR and your report.
Articles: run the collector, look at every new picture, fix rooms and topics, and leave out
ads and loud lettering. Attach a contact sheet with headlines on a private Artifact page, then run
`node tests/check.js`. Don't put new stories on a branch or in a PR; report the link instead.
Collectors: show a real run and that existing stories were kept.
Deploy: from clean, up-to-date `main` matching `origin/main` (never a feature branch), discover the
`Vitrine` project's `PROJECT_ID` at runtime via `gcloud projects list` (never commit it), run
`PROJECT_ID=<vitrine-project> ./infra/deploy.sh`, verify the live Cloud Run URL at desktop and phone
sizes, and report the deployed revision and live URL.
Docs or skills only: no build or browser run.

## Git and PR
Commits are authored as `Loc Phan <locphan2207@gmail.com>`: no Co-Authored-By line, no
`Claude-Session:` line, no model names, in commit messages and PR descriptions. Run git with
`GIT_AUTHOR_NAME="Loc Phan" GIT_COMMITTER_NAME="Loc Phan"`; the environment sets them to `locphan2207`.
Push the branch after the first working commit and at each milestone. Merge commits, never
rebase; merge origin/main into your branch before opening the PR. Open the PR against main;
its description says what changed, why, and the verification results, in plain words.
<for a proposal instead: publish it as a private Artifact page that reads well at phone width,
do NOT open a PR; report the link and wait>

## Reporting back
When the PR is open (for articles, when the contact sheet is ready), or if you need a decision, call `send_message` with `session_id`
`@parent`: the PR link, what changed, the verification results, the Artifact link (if any), and
anything you did differently from this brief and why. Put any decision you need in the report
rather than stopping to wait.
```

After the batch's `create_session` calls: arm one `send_later` safety net, about two hours
out, naming every session in the batch. Don't poll them; they report back.
