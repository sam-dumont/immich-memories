# Security Policy

## Supported Versions

Only the latest release receives security fixes. The project follows semantic
versioning and ships from `main`; upgrade to the newest tag on
[GitHub Releases](https://github.com/sam-dumont/immich-memories/releases)
before reporting.

| Version | Supported          |
| ------- | ------------------ |
| [latest release](https://github.com/sam-dumont/immich-memories/releases) | :white_check_mark: |
| older   | :x:                |

## Reporting a Vulnerability

If you discover a security vulnerability in Immich Memories, please report it responsibly:

1. **Do NOT** open a public GitHub issue for security vulnerabilities
2. Use [GitHub's private vulnerability reporting](https://github.com/sam-dumont/immich-memories/security/advisories/new) (preferred), or email the maintainer at the address on the [GitHub profile](https://github.com/sam-dumont)
3. Include:
   - Description of the vulnerability
   - Steps to reproduce
   - Potential impact
   - Suggested fix (if any)

I'm a solo maintainer on a hobby project, so there is no SLA. Security reports go to the front
of the queue, but "the front of the queue" realistically means a few days, sometimes longer. If a
week passes with no reply, open a public issue asking me to check my inbox, without describing
the vulnerability.

The [threat model](docs/security/threat-model.md) describes assets, trust boundaries and accepted limits.

## Deployment posture (short version)

- Sign-in is **on by default**. With basic sign-in and no password set, the first start
  generates one and prints it once to the console; only its hash is kept. Outside Docker,
  `immich-memories ui` listens on `127.0.0.1` unless you name another address. The container
  listens on `0.0.0.0:8080` and the shipped [Compose file](docker-compose.yml) publishes it only
  on host address `127.0.0.1`. Turning sign-in off (`auth.enabled: false`) is a choice you make on
  purpose, and the UI then answers on localhost only. Keep
  [sign-in](https://sam-dumont.github.io/immich-memories/docs/run/authentication) on and put a
  TLS reverse proxy in front before exposing the port beyond localhost.
- The UI never sends the saved Immich key to a URL typed into it: a new server URL needs its key
  typed in too. Whoever reaches an unauthenticated UI can still use your library through it.
- Read access is enough to generate a local video. Upload-back needs upload/album scopes.
  Cleanup can also move an older generated copy to Immich's trash when the album, filename
  and this app's own upload identity all match; it requires delete permission and never
  hard-deletes. Anything without that upload identity is left alone, unmarked Immich v3
  uploads included.
- What leaves your network (geocoding, map tiles, LLM, music, notifications) is listed on the
  [network & privacy page](https://sam-dumont.github.io/immich-memories/docs/run/privacy).
- CI runs five security scans on every change: Bandit, Semgrep, pip-audit, Gitleaks and Hadolint.
  OpenSSF Scorecard runs on its schedule, branch-protection changes and manual dispatch, not pushes to `main`. The Docker image is
  digest-pinned and runs as a non-root user.

## Security Considerations

### API Keys

- Never commit API keys to the repository
- Use environment variables or the config file (which should be in `.gitignore`)
- The config file is stored in `~/.immich-memories/config.yaml`

### Network Security

- All communication with Immich should be over HTTPS
- Verify your Immich server's SSL certificate is valid

### Local Storage

- Downloaded videos are cached locally
- Cache directory: `~/.immich-memories/cache/`
- Clear cache periodically if disk space is a concern

## Verifying a release

Releases carry SLSA build provenance, signed through Sigstore by the GitHub
Actions workflow that produced them: nothing is built on a laptop. A release
that carries it has a `.sigstore.json` asset alongside the wheel.

Choose a release that actually has a `.sigstore.json` asset. This verifies the downloaded
wheel against that bundle; release tags and wheel versions differ for release candidates:

```bash
# Set this to an existing release tag whose assets include the bundle.
TAG=vX.Y.Z
mkdir release-verification
cd release-verification
gh release download "$TAG" --repo sam-dumont/immich-memories \
  --pattern '*.whl' --pattern '*.sigstore.json'
# Use actual filenames, including Python's normalized RC version.
set -- ./*.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL=$1
set -- ./*.sigstore.json
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
gh attestation verify "$WHEEL" \
  --repo sam-dumont/immich-memories --bundle "$1" \
  --signer-workflow sam-dumont/immich-memories/.github/workflows/release.yml
```

For releases signed before the repository rename, use
`sam-dumont/immich-video-memory-generator` for the repository and signer workflow
checks below. A rename does not rewrite existing attestations. Historical
container addresses remain available after the namespace migration.

The current Release workflow attests both application and inference platform images, then
attests the final application, inference CPU and inference CUDA manifests. This applies to
images published by that workflow; it does not add attestations to older releases.
The namespace migration copies existing images without rebuilding them. Copied
`0.103.0` images retain their historical provenance; use the old-release
verification example below for that release.

For a release built with that workflow, select the image and tag from this table. Replace
`X.Y.Z` with its published version, without the leading `v`:

| Image | Repository | Tag |
|---|---|---|
| Application | `ghcr.io/sam-dumont/immich-memories` | `X.Y.Z` |
| Inference CPU | `ghcr.io/sam-dumont/immich-memories/inference` | `X.Y.Z` |
| Inference CUDA | `ghcr.io/sam-dumont/immich-memories/inference` | `X.Y.Z-cuda` |

Use Bash, Docker Buildx, jq and GitHub CLI. The tag locates the manifest; verification uses its
immutable digest and requires this repository's release workflow as signer:

```bash
set -euo pipefail
REPO=sam-dumont/immich-memories
IMAGE=ghcr.io/sam-dumont/immich-memories
TAG=X.Y.Z
DIGEST=$(docker buildx imagetools inspect "$IMAGE:$TAG" --format '{{json .Manifest}}' | \
  jq -er '.digest | select(test("^sha256:[0-9a-f]{64}$"))')
gh attestation verify "oci://$IMAGE@$DIGEST" --repo "$REPO" \
  --signer-workflow "$REPO/.github/workflows/release.yml"
```

GitHub CLI needs access to GitHub and GHCR; use your existing registry credentials when
authentication is requested. A missing attestation is a verification failure, not proof of a
trusted build. Do not substitute another release's digest or bundle to make it pass.

Older releases such as `0.103.0` attest only the application's platform images. For that
release's Linux amd64 image, select exactly one platform digest:

```bash
set -euo pipefail
IMAGE=ghcr.io/sam-dumont/immich-video-memory-generator:0.103.0
DIGEST=$(docker buildx imagetools inspect "$IMAGE" --raw | jq -er \
  '[.manifests[] | select(.platform.os == "linux" and .platform.architecture == "amd64")] |
   select(length == 1) | .[0].digest | select(test("^sha256:[0-9a-f]{64}$"))')
gh attestation verify "oci://${IMAGE%:*}@$DIGEST" \
  --repo sam-dumont/immich-video-memory-generator \
  --signer-workflow sam-dumont/immich-video-memory-generator/.github/workflows/release.yml
```

The `.intoto.jsonl` asset is the same statement as a bare in-toto envelope, for
tools that expect the SLSA layout rather than a Sigstore bundle.

## Dependencies

`make pip-audit` checks the locked development dependencies and the `all` extra used by the
application image. It excludes the local music package itself from PyPI resolution, while
including its exported dependencies. Findings fail unless they match one of the exact reviewed
packages, versions and advisories below (NLTK, Pillow) with no fix available. `make npm-audit` checks the full web
client dependency tree (its build dependencies become shipped assets) and the docs runtime tree.
GitHub dependency review checks newly introduced high/critical advisories on PRs. Dependabot's
weekly configuration proposes dependency updates; alerts and security updates also require the
repository settings to be enabled.

The separate [Image Maintenance workflow](.github/workflows/image-maintenance.yml) rebuilds and
audits what the images actually install: application amd64/arm64, inference CPU amd64/arm64 and
inference CUDA amd64. It runs weekly, manually and on relevant PRs. Run the same checks locally
with `make image-audit-build image-audit`; the [image maintenance guide](docs/security/image-maintenance.md)
lists variant selection and output files. Artifacts retain exact installed Python versions,
the advisory lookup input and results, image identity, and an OS package inventory. Only official
Torch CPU/CUDA version suffixes are mapped to their public release for advisory lookup.

OS package inventory is not an OS vulnerability scan, and Python advisory lookup does not cover
variant-specific native binary vulnerabilities. Scheduled builds do not publish or move release
tags. Review their results, then publish updated images through the Release workflow.

To pick up patches, upgrade:

```bash
uv tool upgrade immich-memories        # or: pip install --upgrade immich-memories
docker compose pull                    # Docker installs
```

### Reviewed NLTK advisory

NLTK 3.10.3 remains affected by [GHSA-8mgp-746c-j5xp](https://github.com/advisories/GHSA-8mgp-746c-j5xp),
with no official patched release as of September 30, 2026. The app actively uses NLTK for WordNet:
it reads the corpus file once, refuses it when another account could have written it, verifies the
pinned hash on those bytes and gives the reader the same bytes from memory, and request words enter
read-only dictionary lookups. The supported WordNet and ACE-Step routes do not call the affected model
save/load APIs. This is a reviewed reachability finding, not a patched package or a blanket
scanner exception. Keep the advisory tracked and re-audit any new NLTK training or export integration.

### Reviewed Pillow advisory

Pillow 13.0.0 is affected by CVE-2026-137940
([GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)), published December 22,
2026: `ImageMath` integer divide or modulo of INT32_MIN by -1 on a mode-I image raises SIGFPE and
kills the process, and a crafted TIFF can supply that image. Every release up to 13.0.0 is affected
and none is patched yet; the upstream fix is merged for 13.1.0.

Nothing here calls `ImageMath`. `git grep -i imagemath` over `src/`, `services/`, `scripts/`,
`tests/` and `web/` finds nothing, and across the project environment (dev plus every extra the
application and inference images install) the only Python file naming `ImageMath` is
`PIL/ImageMath.py` itself. We decode Immich previews with `Image.open`, which never loads it.

The exception covers Pillow 13.0.0 and this advisory only. Once a release ships the fix, pip-audit
lists it as fixable and the gate fails until we upgrade. A new Pillow version, a new advisory or a
new `ImageMath` caller, ours or a dependency's, needs a new review.

### Client and docs advisory reviews

`make npm-audit` and CI run the client audit (`web/`, dev dependencies included) and the docs
audit (`docs-site/`, runtime dependencies) through `scripts/npm_docs_audit.py`. A high or
critical advisory fails both unless it matches an open, dated review. `make npm-audit-strict`
runs the same audits with no review.

One review is open, for the documentation build only, until January 22, 2027. The owner approved
it on December 22, 2026. It covers these exact locked versions and advisories:

- domutils 2.8.0 and 3.2.2: [GHSA-42h4-gpjh-8xhf](https://github.com/advisories/GHSA-42h4-gpjh-8xhf) and
  [GHSA-67qx-9g9r-35qr](https://github.com/advisories/GHSA-67qx-9g9r-35qr) (high),
  [GHSA-qx47-vpjg-465w](https://github.com/advisories/GHSA-qx47-vpjg-465w),
  [GHSA-f3vc-4w2g-4762](https://github.com/advisories/GHSA-f3vc-4w2g-4762),
  [GHSA-5pwf-qwq7-cwxj](https://github.com/advisories/GHSA-5pwf-qwq7-cwxj) and
  [GHSA-pvqx-4ghw-x6gp](https://github.com/advisories/GHSA-pvqx-4ghw-x6gp) (moderate);
- css-what 6.2.2: [GHSA-4x64-245j-54h4](https://github.com/advisories/GHSA-4x64-245j-54h4),
  [GHSA-2xp8-p559-r942](https://github.com/advisories/GHSA-2xp8-p559-r942) and
  [GHSA-9j36-46c5-8qff](https://github.com/advisories/GHSA-9j36-46c5-8qff) (moderate).

All nine are slow or crashing runs on hostile documents, feeds or selectors, except
GHSA-4x64-245j-54h4, which lets a crafted selector escape its scope. The fixes are domutils 4.1.0
and css-what 8.1.0, ESM-only majors. The Docusaurus 3.10.2 chain does not work with them: with
domutils 4, every cheerio selector throws, also on cheerio 1.2.0 and cheerio-select 2.1.0, the
newest.

Both packages run only while the docs are built, on our own files: in cheerio (the blog plugin,
which we turn off), in css-select under svgo (svgr and cssnano) and in pretty-error
(html-webpack-plugin). No visitor input reaches them. The app and `web/` do not depend on them, and
the images leave `docs-site/` out. The review goes as soon as a cheerio and css-select chain
accepts the fixed versions, and on its expiry date at the latest.

Each review carries its own expiry date and is removed on that date at the latest, never extended.

A review checks the locked leaf versions and exact advisory URLs, and follows each transitive
finding to its advisory leaves. A dependent flagged only because it depends on a reviewed
package passes; a dependent with an advisory of its own fails. New high advisories, critical
advisories, changed reviewed versions, expired reviews and inconclusive audit output fail.

npm marks some dependents `fixAvailable: true` without naming a replacement; that is accepted
only when every leaf matches the review. When an advisory has no patched release, npm can also
offer an older major of a direct dependency (for the client: vite 8.3.7 back to 6.2.7,
svelte-check 4.7.8 back to 3.8.6). That drops the dependent and patches nothing, so the review
accepts a concrete offer only when it is older than the locked version. Any upgrade offer, and
`fixAvailable: true` on the advisory leaf itself, is a real fix and fails. Cycles without advisory
evidence are refused.

Moderate advisories sit below the gate on their own. The css-what ones are in the review because
css-select, flagged high through domutils, depends on css-what too.

Past reviews: picomatch 2.3.2 and 4.0.7
([GHSA-fc5q-39xc-vjpf](https://github.com/advisories/GHSA-fc5q-39xc-vjpf)) were reviewed for the
client and the docs build until December 17, 2026, and the review was removed on that date, once
neither audit reported it. braces 3.0.3
([GHSA-vfj7-8cjw-p6xm](https://github.com/advisories/GHSA-vfj7-8cjw-p6xm)) was reviewed for the
docs until November 16, 2026, and retired once GitHub withdrew the advisory. http-cache-semantics
was reviewed until 4.3.0 shipped the fix for
[GHSA-ch52-4w7c-c8xp](https://github.com/advisories/GHSA-ch52-4w7c-c8xp) on October 4, 2026.
