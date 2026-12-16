"""Check that the README inside a built package names the release it ships with.

The release builds from main's tree, whose pins name the previous release until that release
publishes; the workflow pins the build tree first (`release_pin.py`). This runs on what `uv build`
produced: the wheel's METADATA description (the PyPI page) and the sdist's PKG-INFO and README.md
must pin `VERSION=<version>` and name no other release in a download URL.
"""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import zipfile
from email.parser import Parser
from pathlib import Path

_PIN = re.compile(r"(?m)^\s*VERSION=(?P<value>\S+)$")
_DOWNLOAD = re.compile(r"releases/download/v(?P<value>\d[^/\s\"']*)/")


def readme_pin_problems(readme: str, version: str) -> list[str]:
    """What in `readme` names a release other than `version`; empty when it pins only that."""
    pins = [m["value"] for m in _PIN.finditer(readme)]
    if not pins:
        return ["no `VERSION=` download pin"]
    problems = [f"pins VERSION={pin}, expected {version}" for pin in pins if pin != version]
    problems += [
        f"downloads from v{m['value']}, expected v{version}"
        for m in _DOWNLOAD.finditer(readme)
        if m["value"] != version
    ]
    return problems


def _description(metadata: str) -> str:
    """The long description: the body of the core-metadata message (Metadata-Version 2.1+)."""
    message = Parser().parsestr(metadata)
    return str(message.get_payload()) or str(message.get("Description", ""))


def _wheel_readmes(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as wheel:
        names = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA")]
        return {f"{path.name} METADATA": _description(wheel.read(n).decode()) for n in names}


def _sdist_readmes(path: Path) -> dict[str, str]:
    found = {}
    with tarfile.open(path, "r:gz") as sdist:
        for member in sdist.getmembers():
            # Only the top-level files: `<name>-<version>/PKG-INFO` and `.../README.md`.
            if member.name.count("/") != 1:
                continue
            base = member.name.rpartition("/")[2]
            stream = sdist.extractfile(member) if base in ("PKG-INFO", "README.md") else None
            if stream is None:
                continue
            text = stream.read().decode()
            found[f"{path.name} {base}"] = _description(text) if base == "PKG-INFO" else text
    return found


def check_dist(dist: Path, version: str) -> list[str]:
    """Every README copy in the wheels and sdists under `dist` that does not pin `version`."""
    readmes: dict[str, str] = {}
    for wheel in sorted(dist.glob("*.whl")):
        readmes |= _wheel_readmes(wheel)
    for sdist in sorted(dist.glob("*.tar.gz")):
        readmes |= _sdist_readmes(sdist)
    if not readmes:
        return [f"{dist}: no wheel or sdist README to check"]
    return [
        f"{source}: {problem}"
        for source, text in readmes.items()
        for problem in readme_pin_problems(text, version)
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, help="the directory `uv build` wrote")
    parser.add_argument("version", help="the release being built, e.g. 1.1.1 or 1.2.0-rc.1")
    args = parser.parse_args()
    found = check_dist(args.dist, args.version)
    for problem in found:
        print(f"::error::{problem}")
    if not found:
        print(f"every package README pins v{args.version}")
    sys.exit(1 if found else 0)
