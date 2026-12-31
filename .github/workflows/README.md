# GitHub Actions Workflows

These workflow files and templates need to be manually added to your repository.

## Quick Setup

```bash
# Create directories
mkdir -p .github/workflows
mkdir -p .github

# Copy workflows
cp docs/github-workflows/ci.yml .github/workflows/
cp docs/github-workflows/release.yml .github/workflows/
cp docs/github-workflows/pr-automation.yml .github/workflows/

# Copy templates
cp docs/github-templates/labeler.yml .github/
cp docs/github-templates/pull_request_template.md .github/

# Commit and push (requires write access to workflows)
git add .github/
git commit -m "ci: Add GitHub Actions workflows and templates"
git push
```

## Workflow Descriptions

### `ci.yml` - Continuous Integration

Runs on pull requests, on every push to `main`, and when the release (a nightly included) calls it. All jobs use `make` targets as the single source of truth for commands.

A pull request runs only the jobs its changes can break: the `changes` job runs `make ci-scope` (`scripts/ci_scope.py`), which answers one output per heavy job, and every other job reads its output in its `if:`. Build and dependency files, workflows and unknown paths run everything. A push to `main` and a release are never scoped: every job runs, in a concurrency group of its own so no merge cancels another's run. The table of what runs when is in `docs-site/docs/contribute/ci.md`. The render worker's suite is a job here too (it used to be `render-worker.yml`).

The long suites run as matrix jobs over one make target each, a shard per leg: the unit suite (`test`, every Ubuntu cell in three shards and every macOS cell in two, `make test-junit TEST_SHARD=i/N`, or `test-cov-xml` on the cell whose coverage counts; `make ci-scope` answers the matrix as `unit_matrix`), the hermetic launch check (`launch-check`, two e2e shards per store backend, `make launch-check-ci E2E_SHARD=i/2`) and the feature tests (`features`, thirty-two shards, `make test-features FEATURE_SHARD=i/32`). `scripts/shard_tests.py` picks each shard's files from `tests/shard_durations.json`. The launch-check and feature jobs set up through `.github/actions/setup-launch-suite`, which restores the built web client from a cache keyed on `web/`; only the e2e one asks it for Chromium.

On a pull request, `integration-coverage` runs one job per FFmpeg integration suite the diff reaches (`integration_suites` from `make ci-scope`). `integration-macos` runs the assembly suite on macOS with Homebrew's current FFmpeg (`make test-integration-assembly`) when the diff reaches it, and on every push to `main` and release. `integration-image-ffmpeg` runs the audio mixing suite and the framing check for cropped iPhone clips (`make test-container-crop`) the same way on the images' own FFmpeg (Debian's, on `docker/Dockerfile`'s runtime base, `make test-integration-audio-mixing-image-ffmpeg`), since the Ubuntu runners' FFmpeg 6.1 hid joins the image's FFmpeg 7 cut short and ignores the clips' crop. `.github/actions/install-ffmpeg` installs Homebrew's `ffmpeg` on macOS and switches to `ffmpeg-full` when the bottle has no `zscale`, the setup the Mac install docs give users. `coverage` waits for every unit shard and those suites: `make coverage-combine` merges the 3.12 Ubuntu shards' coverage data and checks the 65% floor on the whole suite, then diff-cover checks 80% of the changed lines with the integration XMLs merged in.

`CI Success` rolls every job up and is the check branch protection requires; a job the scope skipped counts as passing there, a failed, timed-out or cancelled one does not.

Run the full CI pipeline locally with `make ci`, and `make ci-scope` to see what your branch would run.

### `immich-gate.yml` - Real-Immich Gate

Runs on pull requests, on every push to `main`, and when the release calls it. The gate on Immich v2, 3.2 and v3 and the feature tests on a real Immich (two shards per major, `FEATURE_SHARD=i/2`, each seeding its own Immich) run when the scope's `immich` output says the app, the fakes, the seeding or these suites changed; on `main` and in a release, always. `Immich Gate` is the required rollup: it passes a skipped gate only when the scope said nothing it reads changed.

The rc leg (`rc-resolve`, `rc`, `rc-report`) runs both gates on Immich's newest release candidate when one is ahead of its newest release (`scripts/immich_latest_rc.py`, `make test-immich-gate-rc`): on pull requests in the `immich` scope, and alone on a daily schedule and on `workflow_dispatch`. The rollup doesn't wait for it, so an upstream candidate's bug never blocks a merge. A red scheduled run opens or comments on the issue "Immich <tag> breaks the gate" (the only job with `issues: write`, which is why the release and the nightly grant it on their call).

### `release.yml` - Release

Runs when dispatched (`stable` or `rc`) and when `nightly.yml` calls it (`nightly`).

**How it works:**
1. Analyzes commits AND merged branch names since last release
2. Determines version bump based on:

   **Branch names (checked first):**
   - `breaking/*` or `major/*` → Major version bump (0.1.0 → 1.0.0)
   - `feat/*`, `feature/*`, or `minor/*` → Minor version bump (0.1.0 → 0.2.0)
   - `fix/*`, `bugfix/*`, `patch/*`, or `hotfix/*` → Patch version bump (0.1.0 → 0.1.1)

   **Commit types (conventional commits):**
   - `feat!:` or `BREAKING CHANGE:` → Major version bump
   - `feat:` → Minor version bump
   - `fix:`, `perf:` → Patch version bump

3. Creates git tag and GitHub Release
4. Builds and pushes Docker images

> **Note:** Releases publish to GitHub Releases, GHCR (multi-arch Docker image) and [PyPI](https://pypi.org/project/immich-memories/) via OIDC trusted publishing.

**Environments required:**
- `production` - For minor/patch releases
- `production-major` - For major releases (add approval requirement)

**Credentials:** no stored token. The release job mints a one-hour token from the CI GitHub App (`immich-memories-ci-bot`, Contents and Workflows write on this repository) before its first write, and every write goes through it: the version tag or the moved `nightly` tag, the GitHub Release, the rolling `nightly` prerelease. GitHub refuses a tag the workflow's own token writes when the tagged commit's workflow files differ from `main`'s (#2615); the job's `GITHUB_TOKEN` only reads. It reads the variable `CI_APP_CLIENT_ID` and the secret `CI_APP_PRIVATE_KEY`, as `mirror.yml` does; called from `nightly.yml`, it gets both through `secrets: inherit` and the repository's variables. A release that token publishes fires `release: published`, which `docs.yml` skips: the release deploys the docs itself once it is complete.

### `mirror.yml` and `integration.yml` - GPU tests on the private mirror

`mirror.yml` force-pushes `main` (or the branch given by hand) to the private `sam-dumont/immich-memories-ci`, where `integration.yml` runs the FFmpeg and GPU suites on the self-hosted runner and posts the `Integration (GPU)` commit status back here. It also closes the Dependabot and Renovate PRs the mirror gets from the pushed `dependabot.yml`: merging one there does nothing, since the next push overwrites `main`.

**Credentials:** the GitHub App `immich-memories-ci-bot`, installed on both repositories. Each job mints a one-hour token scoped to the one repository and the permissions it needs (`actions/create-github-app-token`), so no token is stored that can expire:
- `mirror.yml`: the mirror, with Contents, Workflows and Pull requests write (the push carries workflow files; the dispatch needs Contents), and this repository with Commit statuses write alone, for the pending `Integration (GPU)` status. Its `GITHUB_TOKEN` only reads.
- `integration.yml`: this repository, with Commit statuses and Actions write (the status and the benchmark dispatch).

Set on both repositories: the variable `CI_APP_CLIENT_ID` and the secret `CI_APP_PRIVATE_KEY` (the app's private key). Rotate the key from the app's settings, then set the secret again on both.

### `dependabot-notices.yml` - Dependabot notices

Runs on Dependabot pull requests that change `uv.lock`. One job installs the PR's dependencies with every runtime extra (`make dev-notices`, so each licence comes from the installed package) and runs `make notices` with a read-only token; a second job, which runs no PR code, commits the regenerated `THIRD_PARTY_NOTICES` to the PR branch. The CI runs that push starts wait for "Approve workflows to run" on the PR, since a `GITHUB_TOKEN` push never starts CI unattended.

### `nightly.yml` - Nightly Build

Runs daily and on demand (`force` builds an unchanged `main`). It builds only when `main` has commits since the last nightly, read from the `Commit:` line of the rolling `nightly` prerelease (`scripts/nightly.py`). That check is all `nightly.yml` holds: the build is `release.yml` called with channel `nightly`, the same jobs in the same order as a stable or rc release. Where a nightly differs, it is an `if:` in `release.yml`: it runs CI and the Immich gate in full like every release, but skips the approval environment, rebuilds the inference images only when their inputs changed, tags `:nightly` and `:nightly-YYYYMMDD` instead of a version, moves the `nightly` tag instead of a `v*` tag, replaces the rolling `nightly` prerelease (wheel, sdist, provenance and Compose files, never "Latest") instead of creating a versioned release, and skips PyPI. The docs deploy lands it at `/dev/`. A **Release** dispatch offers only `stable` and `rc`; a nightly runs through **Nightly**, so it always passes the check.

### `docs.yml` - Deploy Docs

Called by the release and the nightly, or run by hand. A release published by hand deploys too; one the CI app published (the release and the nightly) is left to the deploy its workflow calls. Every deploy rebuilds all docs tracks, each from its own ref (`scripts/docs_release.py`): stable at the root, the newest newer release candidate at `/next/`, the latest nightly's commit at `/dev/`.

### `image-maintenance.yml` - Image Maintenance

Weekly: inventories and audits the packages in the built images. Daily: deletes image versions whose only tags are `nightly-YYYYMMDD` dates older than 14 days (`scripts/prune_nightly_images.py`).

### `pr-automation.yml` - PR Automation

Runs on pull request events.

**Features:**
- Auto-labels PRs based on files changed
- Validates PR title follows conventional commits
- Adds size labels (XS, S, M, L, XL)
- Flags breaking changes for maintainer review
- Welcomes first-time contributors

## GitHub Repository Setup

### 1. Create Environments

Go to Settings → Environments and create:

| Environment | Description | Protection Rules |
|-------------|-------------|------------------|
| `production` | Minor/patch releases | Optional: require approval |
| `production-major` | Major releases | **Required: require approval from maintainers** |

### 2. Configure Branch Protection

Go to Settings → Branches → Add rule for `main`:

- [x] Require a pull request before merging
- [x] Require approvals (1+)
- [x] Require status checks to pass
  - `CI Success`
  - `Immich Gate`
  - `Validate PR Title`
- [x] Require conversation resolution before merging
- [x] Require signed commits (optional but recommended)
- [x] Do not allow bypassing the above settings

### 3. Configure Labels

Create these labels in your repository (Settings → Labels):

**Type labels:**
- `breaking-change` (red)
- `needs-maintainer-review` (orange)
- `documentation` (blue)
- `tests` (green)
- `ci` (purple)
- `dependencies` (yellow)

**Size labels:**
- `size/XS`, `size/S`, `size/M`, `size/L`, `size/XL`

**Area labels:**
- `area/api`, `area/analysis`, `area/processing`, `area/ui`, `area/cli`

**Platform labels:**
- `platform/mac`, `platform/nvidia`

## Semantic Versioning

Version bumps are automatic based on **branch names** and **commit messages**.

### Branch Naming Conventions

Use descriptive branch names to automatically determine the release type:

| Branch Pattern | Examples | Version Bump |
|----------------|----------|--------------|
| `breaking/*`, `major/*` | `breaking/new-config-format` | Major (0.1.0 → 1.0.0) |
| `feat/*`, `feature/*`, `minor/*` | `feat/music-overlay` | Minor (0.1.0 → 0.2.0) |
| `fix/*`, `bugfix/*`, `patch/*`, `hotfix/*` | `fix/memory-leak` | Patch (0.1.0 → 0.1.1) |

### Commit Message Conventions

Commits are also analyzed using [Conventional Commits](https://www.conventionalcommits.org/):

| Commit Type | Example | Version Bump |
|-------------|---------|--------------|
| `fix:` | `fix: resolve memory leak` | Patch (0.1.0 → 0.1.1) |
| `perf:` | `perf: optimize video encoding` | Patch |
| `feat:` | `feat: add music overlay` | Minor (0.1.0 → 0.2.0) |
| `feat!:` | `feat!: change API response format` | Major (0.1.0 → 1.0.0) |
| `BREAKING CHANGE:` in body | Any commit with breaking change | Major |

> **Priority:** Branch names are checked first, then commit messages. The highest severity wins (major > minor > patch).

### Pre-release Versions

Pre-release versions are generated on non-main branches:
- `dev/*`, `feature/*` branches → `0.2.0.dev1`
- `rc/*` branches → `0.2.0rc1`

## Commit Message Format

```
<type>(<scope>): <description>

[optional body]

[optional footer(s)]
```

**Types:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`

**Examples:**
```
feat(ui): add dark mode toggle
fix(api): handle pagination correctly for large libraries
docs: update installation instructions
feat!: redesign configuration format

BREAKING CHANGE: Configuration file format has changed.
See migration guide in docs/migration.md
```
