#!/usr/bin/env python3
"""Print the digest-pinned image of Immich's newest release candidate, if one is ahead.

The rc leg of the real-Immich gate (`make test-immich-gate-rc`, the `rc` jobs in
.github/workflows/immich-gate.yml) runs on whatever candidate Immich shipped last, so
support for the next Immich is known before its release day. This asks GitHub for
immich-app/immich's releases, keeps the newest release candidate whose version is above
the newest final release, and resolves its immich-server image to a digest on GHCR.

Prints one line, `ghcr.io/immich-app/immich-server:<tag>@sha256:<digest>`, or nothing
when no candidate is ahead of the newest release (the leg then has nothing to test).
Exits non-zero only when GitHub or GHCR can't be read. Standard library only, so it runs
before any project setup. GITHUB_TOKEN, when set, is sent to the GitHub API only.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections.abc import Iterable, Mapping

RELEASES_URL = "https://api.github.com/repos/immich-app/immich/releases?per_page=50"
IMAGE = "ghcr.io/immich-app/immich-server"
_REPOSITORY = "immich-app/immich-server"
_TOKEN_URL = f"https://ghcr.io/token?scope=repository:{_REPOSITORY}:pull"
_MANIFEST_URL = f"https://ghcr.io/v2/{_REPOSITORY}/manifests/{{tag}}"
# The multi-arch index first: its digest is the one a pin names, whatever the host's arch.
_MANIFEST_TYPES = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_TIMEOUT_S = 30


def version_key(tag: str) -> tuple[int, int, int, int, int] | None:
    """Sort key for `vX.Y.Z` and `vX.Y.Z-rc.N`; a final sorts above its candidates."""
    match = _TAG.match(tag)
    if match is None:
        return None
    major, minor, patch, candidate = match.groups()
    if candidate is None:
        return int(major), int(minor), int(patch), 1, 0
    return int(major), int(minor), int(patch), 0, int(candidate)


def latest_candidate(releases: Iterable[Mapping[str, object]]) -> str | None:
    """The newest release candidate's tag when it is above the newest final, else None.

    Compared by version, not by date: Immich ships patch releases of the old line
    (3.4.3) after a candidate of the next one (4.0.0-rc.3).
    """
    finals: list[tuple[tuple[int, int, int, int, int], str]] = []
    candidates: list[tuple[tuple[int, int, int, int, int], str]] = []
    for release in releases:
        tag = release.get("tag_name")
        if release.get("draft") or not isinstance(tag, str):
            continue
        key = version_key(tag)
        if key is None:
            continue
        is_candidate = key[3] == 0
        if bool(release.get("prerelease")) != is_candidate:
            continue  # a tag and a flag that disagree: not something to test against
        (candidates if is_candidate else finals).append((key, tag))
    if not candidates:
        return None
    newest_key, newest_tag = max(candidates)
    if finals and max(finals)[0] > newest_key:
        return None
    return newest_tag


def _request(url: str, headers: Mapping[str, str], method: str = "GET") -> tuple[bytes, dict]:
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-https URL: {url}")
    request = urllib.request.Request(url, headers=dict(headers), method=method)  # noqa: S310
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:  # noqa: S310
        return response.read(), dict(response.headers.items())


def fetch_releases() -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "immich-memories-ci"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body, _ = _request(RELEASES_URL, headers)
    releases = json.loads(body)
    if not isinstance(releases, list):
        raise ValueError("GitHub did not answer a list of releases")
    return releases


def image_digest(tag: str) -> str:
    """The digest GHCR serves for the server image's tag (anonymous pull token)."""
    body, _ = _request(_TOKEN_URL, {"User-Agent": "immich-memories-ci"})
    token = json.loads(body)["token"]
    _, headers = _request(
        _MANIFEST_URL.format(tag=tag),
        {"Authorization": f"Bearer {token}", "Accept": _MANIFEST_TYPES},
        method="HEAD",
    )
    digest = {name.lower(): value for name, value in headers.items()}.get(
        "docker-content-digest", ""
    )
    if not _DIGEST.match(digest):
        raise ValueError(f"GHCR gave no sha256 digest for {IMAGE}:{tag}")
    return digest


def main() -> int:
    try:
        tag = latest_candidate(fetch_releases())
        if tag is None:
            print("No Immich release candidate is ahead of the newest release", file=sys.stderr)
            return 0
        print(f"{IMAGE}:{tag}@{image_digest(tag)}")
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not resolve Immich's latest release candidate: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
