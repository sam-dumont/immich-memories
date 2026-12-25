"""Decide whether tonight's build of `main` has anything to publish, and under what name.

The marker for "the last nightly" is the commit named in the body of the rolling
`nightly` GitHub prerelease. The body is written last, by the step that publishes
the release, so a run that failed half-way leaves the old marker and the next run
builds again.

Usage (from the nightly workflow):
    python3 scripts/nightly.py plan [--date YYYYMMDD]   # writes GITHUB_OUTPUT
    python3 scripts/nightly.py last-commit             # prints the marker, or nothing
    python3 scripts/nightly.py notes VERSION COMMIT TAG
    python3 scripts/nightly.py check-images VERSION IMAGE...   # fails when a label differs
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime

try:  # run as a script, `scripts/` is on the path; imported by tests, it is a package
    from release_analyze import sort_version_tags
except ModuleNotFoundError:
    from scripts.release_analyze import sort_version_tags

RELEASE = "nightly"
_MARKER = re.compile(r"(?m)^Commit: ([0-9a-f]{40})\s*$")
_IMAGE_TAG = re.compile(r"immich-memories:(nightly-\d{8})\b")
VERSION_LABEL = "org.opencontainers.image.version"
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?$")


@dataclass(frozen=True)
class NightlyPlan:
    """What tonight's run builds, and why."""

    build: bool
    reason: str


def last_nightly_commit(body: str | None) -> str | None:
    """The commit the published nightly was built from, if its release says so."""
    match = _MARKER.search(body or "")
    return match[1] if match else None


def last_nightly_tag(body: str | None) -> str | None:
    """The dated image tag the published nightly pushed, as its notes name it."""
    match = _IMAGE_TAG.search(body or "")
    return match[1] if match else None


def nightly_version(tags: list[str], day: str) -> str:
    """A PEP 440 dev version that sorts after the last release and before the next.

    After a final X.Y.Z it is X.Y.(Z+1).devDAY; after a candidate X.Y.Z-rc.N it is
    X.Y.ZrcN+1.devDAY. No local `+g<sha>` part: GitHub renames release assets that
    contain `+`, which would break the wheel's file name. The notes name the commit.
    """
    ordered = sort_version_tags(tags)
    if not ordered:
        return f"0.0.1.dev{day}"
    match = _TAG.match(ordered[0])
    assert match is not None  # sort_version_tags keeps only matching tags
    major, minor, patch, candidate = match.groups()
    if candidate:
        return f"{major}.{minor}.{patch}rc{int(candidate) + 1}.dev{day}"
    return f"{major}.{minor}.{int(patch) + 1}.dev{day}"


def plan(*, head: str, previous: str | None, force: bool) -> NightlyPlan:
    """Build when main moved since the last nightly, or when asked to.

    Every build makes every image, the inference ones included: each carries the nightly's
    own dev version, and the render worker refuses an app whose version differs (#3214).
    """
    if previous is None:
        return NightlyPlan(True, "No published nightly yet: building everything.")
    if previous != head:
        return NightlyPlan(True, f"main moved since the nightly of {previous[:12]}.")
    if force:
        return NightlyPlan(True, "Nothing new on main; building anyway on request.")
    return NightlyPlan(False, f"Nothing new on main since {head[:12]}; nothing to publish.")


def image_versions(inspected: dict) -> list[str | None]:
    """The version label of every platform in `imagetools inspect --format '{{json .Image}}'`.

    A multi-platform image answers with one config per platform; a single-platform one with
    the config itself. A platform without the label counts as None, so it can never pass.
    """
    configs = [inspected] if "config" in inspected else list(inspected.values())
    return [(config.get("config") or {}).get("Labels", {}).get(VERSION_LABEL) for config in configs]


def image_version_problems(version: str, inspected: dict[str, dict]) -> list[str]:
    """One line per image that does not report `version`; empty when they all do.

    The render worker refuses an app of another version, so a nightly whose app and
    inference images disagree must not publish (#3214).
    """
    problems = []
    for image, config in inspected.items():
        found = image_versions(config)
        if not found or any(label != version for label in found):
            shown = ", ".join(sorted({str(label) for label in found})) or "no platform"
            problems.append(f"{image} reports {shown}, not {version}")
    return problems


def nightly_notes(version: str, commit: str, tag: str) -> str:
    """The release body. Its `Commit:` line is the marker the next run compares against."""
    image = "ghcr.io/sam-dumont/immich-memories"
    return (
        f"Nightly build of `main`, version `{version}`. For testing what is on `main`; "
        "not for production. Replaced by the next nightly.\n\n"
        f"- App image: `{image}:{tag}` (also `:nightly`)\n"
        f"- Inference images: `{image}/inference:{tag}` and `{tag}-cuda`\n"
        "- Wheel and Compose files: attached below. Not published to PyPI.\n\n"
        f"Commit: {commit}\n"
    )


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def _published_body() -> str | None:
    result = subprocess.run(
        ["gh", "release", "view", RELEASE, "--json", "body"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return json.loads(result.stdout).get("body")


def _known(commit: str) -> bool:
    return (
        subprocess.run(
            ["git", "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, check=False
        ).returncode
        == 0
    )


def _write_outputs(outputs: dict[str, str]) -> None:
    destination = os.environ.get("GITHUB_OUTPUT")
    lines = "".join(f"{key}={value}\n" for key, value in outputs.items())
    if destination:
        with open(destination, "a", encoding="utf-8") as stream:
            stream.write(lines)
    else:
        print(lines, end="")


def _plan_command(day: str) -> int:
    head = os.environ["GITHUB_SHA"]
    previous = last_nightly_commit(_published_body())
    # A marker the checkout cannot see (a rewritten history) counts as no marker.
    if previous is not None and not _known(previous):
        previous = None
    decision = plan(head=head, previous=previous, force=os.environ.get("FORCE") == "true")
    print(decision.reason, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"## Nightly\n\n{decision.reason}\n")
    _write_outputs(
        {
            "build": str(decision.build).lower(),
            "version": nightly_version(_git("tag", "--list", "v*").splitlines(), day),
            "tag": f"nightly-{day}",
            "previous": previous or "",
        }
    )
    return 0


def _inspect_image(image: str) -> dict:
    out = subprocess.check_output(
        ["docker", "buildx", "imagetools", "inspect", image, "--format", "{{json .Image}}"],
        text=True,
    )
    return json.loads(out)


def _check_images_command(version: str, images: list[str]) -> int:
    problems = image_version_problems(version, {image: _inspect_image(image) for image in images})
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan_parser = commands.add_parser("plan")
    plan_parser.add_argument("--date", default=datetime.now(UTC).strftime("%Y%m%d"))
    commands.add_parser("last-commit")
    commands.add_parser("last-tag")
    notes = commands.add_parser("notes")
    notes.add_argument("version")
    notes.add_argument("commit")
    notes.add_argument("tag")
    check = commands.add_parser("check-images")
    check.add_argument("version")
    check.add_argument("images", nargs="+")
    args = parser.parse_args()
    if args.command == "plan":
        return _plan_command(args.date)
    if args.command == "last-commit":
        print(last_nightly_commit(_published_body()) or "")
        return 0
    if args.command == "last-tag":
        print(last_nightly_tag(_published_body()) or "")
        return 0
    if args.command == "check-images":
        return _check_images_command(args.version, args.images)
    print(nightly_notes(args.version, args.commit, args.tag), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
