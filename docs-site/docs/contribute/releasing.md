---
title: Releasing
---

# Releasing

## Merging and releasing

PRs are squash-merged with one commit each. To keep the commits of a large integration branch,
push them to a `history/` branch first, from the branch being merged:

```bash
git push origin HEAD:refs/heads/history/my-integration
```

Link that branch in the PR before squashing. Keep the archive when deleting the working branch.

Merging to `main` does not publish a release. The maintainer opens **Actions → Release → Run
workflow**, selects `main` (or a release branch, see [Patch releases](#patch-releases)), and
chooses the version bump. `auto` reads conventional commits,
including `!` and `BREAKING CHANGE:` markers in the squash message. Select **Dry run** to build
the candidate package without publishing tags, images, packages or docs.

A real release runs CI, builds the app images, renders a CPU smoke film in the exact amd64 image,
and publishes the tested multi-architecture image before the GitHub release and PyPI packages.
The package build must also pass before the Git tag is pushed. Release runs execute one at a time.

### Images without a release

For a merged container fix, dispatch **Actions → Release → Run workflow** on `main` and select
**app_only**. It runs CI, builds the main/render app image for both architectures, and renders
the smoke film before publishing `ghcr.io/sam-dumont/immich-memories:sha-<12-character-commit>`.
Pin that image by digest in your deployment.

Select **inference_only** instead for the standalone inference images. Choose one image-only
mode per run. These modes publish commit tags; they create no GitHub or PyPI release, do not
move `latest`, and do not deploy the docs site.

### Nightly builds

**Actions → Nightly** builds `main` every day at 03:17 UTC, but only when `main` has commits since
the last nightly. The marker is the `Commit:` line in the body of the rolling `nightly` GitHub
prerelease, written last; a run that failed half-way leaves the old one, so the next run tries
again. A day with nothing new ends green with "Nothing new on main" in the run summary.

To start one by hand, run the workflow on `main`. Tick **force** to build an unchanged `main`.
A forced nightly is the pre-tag rehearsal: it builds and smoke-tests everything a release does
without opening the RC series.

The nightly workflow only makes that check. The build is the **Release** workflow itself, called
with channel `nightly`: the same jobs in the same order (images by digest first; nothing public
until the wheel built and the app image passed its smoke film), after CI and the real-Immich gate
ran in full, as for every release. It publishes:

| | Nightly |
|---|---|
| Version | a dev version after the last release, `1.0.1.devYYYYMMDD` after `1.0.0`, `1.0.0rc9.devYYYYMMDD` after `1.0.0-rc.8`, shown by `immich-memories --version` |
| App image | `:nightly` and `:nightly-YYYYMMDD`, amd64 and arm64 |
| Inference images | `:nightly`, `:nightly-YYYYMMDD` and their `-cuda` twins, rebuilt every night, so they carry the nightly's own version; the nightly fails before it publishes when an image reports another one |
| GitHub release | one prerelease named `nightly` on the `nightly` tag, replaced each run, never "Latest". Wheel, sdist, provenance, Compose files pinned to `nightly-YYYYMMDD`, deployment bundle, `installation.json`, `SHA256SUMS` |
| PyPI, `latest`, `v*` tags | never touched |
| Docs site | `/dev/` |

**Image Maintenance** deletes image versions whose only tags are `nightly-YYYYMMDD` dates older
than 14 days. It never touches `nightly`, version tags, `latest` or commit builds.

The nightly runs without the `production` environment approval, since nobody is awake to give
it. Everything else is the release's own jobs: provenance on the wheel and every image, and
the same packaging for the setup files. **Release** dispatches offer only `stable` and `rc`.

Run the first-install checks against a forced nightly's public files and images. Record the
anonymous pulls, the exact host, service and Immich versions, cold or warm state, and the
playable film each one made: a published artifact that nobody installed proves nothing. After
tagging a candidate, check its real tags and links, and rerun the lanes whose artifacts differ
from the nightly's.

### Release candidates

The **Channel** input picks what a run publishes. `stable` (the default) is a final release; `rc`
is a release candidate, tagged `vX.Y.Z-rc.N`.

1. **Open a series.** Run with channel `rc` and choose the version bump for the candidate series. The workflow calculates and displays the candidate tag.
2. **Fix and repeat.** Merge fixes to `main`, then run with channel `rc` again: `v1.0.0-rc.2`,
   `rc.3` and so on. The bump input is ignored while a series is open. A run with no commit
   since the last candidate fails instead of publishing a duplicate.
3. **Promote.** Run with channel `stable`. It publishes `v1.0.0` from `main`, with notes covering the candidate series. The run fails if `main` gained a `feat`, `fix`,
   `perf`, `refactor`, `build`, `revert` or breaking commit since the last candidate: that code was
   in no candidate, so cut one more first. Docs, tests, CI and chores do not block promotion.

A candidate goes through the same CI, smoke film and approval gates as a final, and differs in
what it moves:

| | Candidate | Final |
|---|---|---|
| GitHub release | marked pre-release, not "Latest" | marked "Latest" if it is the newest final |
| App image | `:1.0.0-rc.1`, and `:beta` | `:1.0.0`, `:latest` and `:beta` |
| Inference images | the same, and each with `-cuda` | the same, and each with `-cuda` |
| PyPI | `1.0.0rc1`, installed only with `pip install --pre` | default install |
| Docs site | root before the first 1.x final; `/next/` afterward | root |

`latest` and `beta` never go back to an older version. `latest` holds the newest final, `beta` the newest
version of all, candidate or final. With 1.3.0-rc.1 out, 1.2.1 moves `latest` and leaves `beta`; after
1.3.0, 1.2.2 moves neither. `scripts/release_analyze.py` decides from the version tags. Nightlies and
image-only builds move neither.

Testers [follow `beta`](../run/beta.md) and can go back to the normal version at any time.

### Going back a version

Two lines live next to each other, and people switch between them on one store. Each upgrade notes in the
store the oldest schema revision that can still use it (`oldest_compatible_revision` in `db/migrate.py`).
An older app that has that revision opens the store as it is, without a migration.

So a migration only adds: tables, indexes, and columns that are nullable or have a server default. A test
compares the tables before and after each new migration, and fails on anything else. A migration that has to break this
says so with `oldest_compatible = revision` in its module: versions before it then refuse the store. That takes
away the way back, so it needs the maintainer's decision and a section in `upgrading.md`.

The same goes for what the app saves outside the schema. An older version ignores a settings key it doesn't know, but
refuses a cut with a selection field it doesn't know. Leave a new field out while it holds its default.

### Release notes

The workflow writes a plain commit list as the release body. A final release gets notes written
by hand instead, in the format the Immich app uses, and they replace that body once the release
exists. The notes cover what changed since the previous published release (for 1.0.0, since
rc.10), because that is what someone upgrading reads.

1. **Write the highlights** in a Markdown file, in the docs' voice
   ([Writing the docs](writing-docs.md)):
   - a `> [!WARNING]` box first, when upgrading needs an action: one line per change, linking the
     matching section of `run/maintenance/upgrading.md`;
   - a welcome line: what the app makes, and what these notes cover;
   - `## Highlights`: a bulleted list, then one `###` section per highlight, a few sentences and
     a screenshot from `docs-site/static/img/screenshots/` when the change shows in the UI.

   Take the highlights from `git log <previous>..main` (`feat`, `perf` and user-visible `fix`
   commits) and check every claim against the code, the same way a docs page is checked.
2. **Add the changes** with the script. It groups every commit under Immich's headings
   (security, features, performance, bug fixes, docs, cleanup, dependencies, build/CI/tests),
   links each to its pull request and ends with the full-changelog link:

   ```bash
   uv run python scripts/release_notes.py v1.0.0-rc.10 v1.0.0 --highlights highlights.md > notes.md
   ```

3. **Check it**: `uv run python scripts/private_terms_gate.py --require-terms --text-file notes.md`.
4. **After the release run publishes**, replace the body:

   ```bash
   gh release edit v1.0.0 --notes-file notes.md
   ```

### Patch releases

A patch for an older line is for a fix that can't wait for the next minor while `main` already
carries work that isn't ready to ship. 1.1.2 is the example: Immich 4.0 came out, 1.1.1 refused to
write to it, and `main` was halfway to 1.2.0.

1. **Branch from the tag.** The line gets one branch, `release/X.Y.x`, made from its last release:

   ```bash
   git push origin 'v1.1.1^{commit}:refs/heads/release/1.1.x'
   ```

2. **Land fixes through PRs into it.** Branch from `origin/release/1.1.x`, open the PR against
   `release/1.1.x`, and backport only what the fix needs. The release branch has no required
   checks, so auto-merge merges at once: wait for `CI Success` before you merge. A fix that `main`
   also needs lands on `main` in its own PR.
3. **Dispatch the release from the branch**, dry run first:

   ```bash
   gh workflow run release.yml --ref release/1.1.x -f channel=stable -f force_version=patch -f dry_run=true
   gh workflow run release.yml --ref release/1.1.x -f channel=stable -f force_version=patch
   ```

   The run is the same as one from `main`: full CI, the real-Immich gate, the smoke film, the tag
   on the branch's commit, PyPI. A patch moves "Latest" and the `latest` image tags only while its
   line has the newest final. The docs site is the exception: the `github-pages`
   environment deploys from `main` only, so the run skips **Deploy Docs**, and the root picks up
   the patch at `main`'s next deploy (the next nightly), which builds stable from the newest tag.
4. **Write the notes** as for any final ([Release notes](#release-notes)), from the previous
   release of the line: `scripts/release_notes.py v1.1.1 v1.1.2`.

A line with a branch is released from that branch only. `release/1.2.x` makes 1.2 versions, its
candidates included, and nothing else. `main` makes the versions after it, and opens the next line
(channel `rc`, bump `minor`) once 1.2 has a final. So a 1.2 patch can come out while a 1.3 candidate is
open, and the next 1.3 candidate can follow a 1.2 patch. A run on the wrong branch fails and says where
to go. The release scripts come from the branch being released, so a fix to them goes on both.

`main` keeps its own pins, and a release branch pins only its own line. Nothing on the release branch touches it; the first commit on `main`
after the patch moves its setup files to the patch through the pin hook, and the next release
from `main` refuses to start until it has.

### Docs tracks

Pages serves one site, so every deploy (a release, a nightly or a manual **Deploy Docs** run)
rebuilds all of it, each part from its own ref:

| Path | Track | Built from |
|---|---|---|
| `/` | stable | the newest final release; before the first 1.x final, main's current commit, labelled with the newest release candidate |
| `/next/` | next | the newest release candidate, only when it is newer than stable |
| `/dev/` | dev | the commit of the latest nightly |

`scripts/docs_release.py` picks the refs from the published GitHub releases and the nightly
marker. A release deploy rebuilds the current dev tree from the nightly's commit; a nightly
deploy rebuilds stable and next from their refs. `/next/` and `/dev/` are kept out of
search and carry a banner linking back to the stable docs.

Before 1.0 the candidate is the release, and its docs keep being finished on main after the tag
(install paths, first-run fixes, the privacy page). Built from the tag's tree, the root would
hide every one of those until the next candidate, so it follows main until the first 1.x final.

The three trees share large media. A static file over 256 KB whose bytes match the stable ref's
copy is linked from the root tree, and the `/next/` or `/dev/` copy is dropped at assembly. Films
remade since the final are not in the root tree, so `/dev/` links the copy in `/next/` instead. A
file that differs from both keeps its own copy. Media components resolve paths with `useMediaUrl`,
not `useBaseUrl`, so they pick the shared copy. The deploy prints each tree's size and fails when the
whole site passes 900 MB, under the 1 GB Pages limit. A full set of films is about 350 MB, so
two different sets fit and three don't. Films remade a second time between two finals fail the
deploy until a candidate carries them.

The files people copy from `main` (the Unraid template, the Compose files, `example.env`, the
README download recipe, the Kubernetes and Terraform image tags) name the last **final** release,
never `latest` and never a candidate: a beta is for people who choose it, and has
[a page of its own](../run/beta.md). Nobody pins them by hand: the pre-commit hook runs `make pin-latest`, so the first
commit after a final release moves every pin to it and stops, like a formatter; stage the files and
commit again. The hook reads the tags on `origin`, since CI tags the release and a clone may not
have it yet. A release refuses to start while main still pins an older one
(`release_pin.py --check`). The `/dev/` docs are built from a nightly's tree, so the deploy pins
that tree to the nightly's own images before building; nothing is committed for that. The `/next/` docs
are pinned to their candidate the same way. The
package works the same way: its README is the PyPI page, so a release or candidate pins its build
tree to its own version before `uv build`, and `make package-readme-check` fails the run if the
built wheel or sdist names any other release in the download recipe. A nightly keeps main's pin,
since it never reaches PyPI. A test
fails if any pinned file says `latest` or the pins disagree. The pin also points the README's
browser URLs at the host port of the Compose file that release ships. The release assets are
stamped with their own version regardless.

CI uses `make secret-scan` for both PRs and release runs: all commits since the latest version
tag, or all history for the first release. It also catches secrets removed by a later commit in
that range. Install Gitleaks 8.24.3 to run the same scan locally; pre-commit uses that version too.

## Household validation before release

Before tagging, validate the exact commit against the private test households. Check people and groups, selection, titles, wording and the celebrations that apply, including the cases where no film is the right answer. Report the tiers you actually checked: an older report does not validate a new commit.

Private validation media and detailed reports stay private. Publish only anonymous aggregate results. Public screenshots and demos use the separate [demo fixture library](./demo-assets.md#fixture-and-asset-contracts).

The private households do not cover every family or culture. Contributor examples help extend that coverage; see [Households and cultures](./development-setup.md#households-and-cultures).

## Private terms gate

`make privacy-gate` blocks owner-defined private terms (family names, birth dates, GPS
coordinates) from diffs, commit messages and PR titles. Two pre-commit hooks run it as well.

The denylist never lives in this repo. It resolves from, in order: `--terms-file`, an env var named
by `--terms-env` (how CI reads the `PRIVATE_TERMS` secret), `$IMMICH_MEMORIES_PRIVATE_TERMS` (a
path), or `~/.config/immich-memories/private-terms.txt`. One term per line, `#` comments ignored, a
`re:` prefix for a regex. With none of those configured the gate prints a notice and exits clean,
which is the normal case for a contributor. Matches are masked to their first character, so a hit
report never contains the term it found.

## Build versions

Release builds stamp the selected version into the wheel, container labels and docs.
The app displays the packaged server version. Docs show their build version in the
navigation, footer and page metadata; `/next/` also includes it in the banner.
Release candidates keep their exact `vX.Y.Z-rc.N` tag. Unreleased builds include
the source commit, and version discovery ignores the separate `models-v*` tags.

## Repository name and search indexing

The repository is `sam-dumont/immich-memories`. The package and command remain
`immich-memories`. Container images use `ghcr.io/sam-dumont/immich-memories`
and `ghcr.io/sam-dumont/immich-memories/inference`. CPU tags are `X.Y.Z` and
`latest`; CUDA inference tags add `-cuda`. Model downloads use the renamed
repository with the same release tags, filenames and checksums.

A repository rename does not copy container tags. Run **Migrate Container Images**
on `main` to copy the existing `0.103.0` app, inference CPU and inference CUDA
manifests to the new packages, including their `latest` aliases. The workflow
checks source and destination digests and refuses to replace a different image.
It shares the release publication lock, so it cannot race a release.

After the first copy, set both new container packages to **Public** in their
GitHub package settings, then check that they can be pulled without signing in.
GHCR creates new packages as private, even for public repositories.
[GitHub package visibility](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility).

Old container packages remain available for existing installations and historical
releases. To switch an installation, download the current Compose files or change
its image repository to the new name, keeping its version tag. Historical build
attestations retain the original repository and signer identity; copying an image
does not create new build provenance. See [Security](https://github.com/sam-dumont/immich-memories/blob/main/SECURITY.md).

Before the next PyPI release, check the trusted publisher for **both**
`immich-memories` and `immich-memories-music`: owner `sam-dumont`, repository
`immich-memories`, workflow `release.yml`, environment `pypi`. Replace the old
publisher after adding the new one. [PyPI publisher setup](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).

The free docs address is `https://sam-dumont.github.io/immich-memories/`.
Docusaurus renders HTML, canonical links and `sitemap.xml`; each production build
checks the sitemap pages. Docs under `/next/` and `/dev/` are marked `noindex`.

To verify indexing in [Google Search Console](https://search.google.com/search-console):

1. Add a **URL prefix** property for `https://sam-dumont.github.io/immich-memories/`.
2. Choose **HTML tag** verification. Save just the tag's `content` value as the
   GitHub Actions repository variable `GOOGLE_SITE_VERIFICATION`.
3. Run **Deploy Docs** on `main`, then click **Verify** in Search Console. Keep the variable for future builds.
4. Submit `https://sam-dumont.github.io/immich-memories/sitemap.xml`.
5. Inspect the homepage and quick-start URL, run the live test, and request indexing.
   Check the Page indexing report after Google has crawled them.

A `robots.txt` inside this project's subdirectory would not control crawling:
Google reads it at `https://sam-dumont.github.io/robots.txt`. No file is required
to allow crawling. [Google's robots.txt rules](https://developers.google.com/crawling/docs/robots-txt/create-robots-txt).

GitHub redirects old repository links, but not the old Pages path. Update links
you control. Do not recreate the old repository to host redirects: it would
replace GitHub's repository redirects. Preserving the old docs paths needs a
separate redirect setup at the account site. [GitHub rename behavior](https://docs.github.com/en/repositories/creating-and-managing-repositories/renaming-a-repository).

Google decides whether and when to index a page. Submitting a sitemap or an
indexing request does not guarantee inclusion or ranking. The GitHub repository
itself is on GitHub's domain; this Search Console property covers the docs only.
