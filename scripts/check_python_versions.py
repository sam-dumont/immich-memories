"""Fail when the images, CI's default and the checkout's default name different Pythons.

`.python-version` is the reference. The app image once ran 3.11 while CI ran 3.13 and a
checkout 3.12, so tests passed on an interpreter no user got. Every place below sets the
Python something ships or is tested as; the 3.11/3.12 test cells in `scripts/ci_scope.py`
stay, since they test the floor `requires-python` promises, and so does the separate
ACE-Step environment (`make install-acestep`).

The native install follows the same default: the `uv tool install --python` command the
update check prints and the setup builder generates, every `--python 3.N` in the docs pages and
the Python `make install-resolve-check` resolves the documented installs for. 3.11 and 3.12 keep
working there (`requires-python`); they are just not what anyone is told to install.

A source that stops naming its Python fails too: a silent pass would hide the drift.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REFERENCE = ".python-version"
_VERSION = r"(3\.\d+)"


@dataclass(frozen=True)
class Source:
    """One file and the pins it must carry, each a regex whose group 1 is `3.N`."""

    path: str
    pins: dict[str, str]


SOURCES = (
    Source("docker/Dockerfile", {"python base image": rf"^FROM python:{_VERSION}-"}),
    Source(
        "docker/Dockerfile.inference",
        {
            "PYTHON_BASE": rf"^ARG PYTHON_BASE=python:{_VERSION}-",
            # The CUDA base ships no Python of its own; this is the one the builder installs.
            "CUDA_PYTHON": rf"^ARG CUDA_PYTHON={_VERSION}\.\d+",
        },
    ),
    Source(
        "scripts/ci_scope.py",
        {
            "ONE_CELL": rf'^ONE_CELL = \(\("[^"]+", "{_VERSION}"\),\)',
            "COVERAGE_CELL": rf'^COVERAGE_CELL = \("[^"]+", "{_VERSION}"\)',
        },
    ),
    Source(
        "Makefile",
        {
            # The image's Torch/Demucs locks are compiled for the image's Python.
            "demucs-locks": rf"demucs-requirements\.in .*--python-version {_VERSION}\b",
            # The documented native installs resolve on the Python they install with.
            "install-resolve-check": rf'--python-version {_VERSION} --python-platform "\$\$platform"',
        },
    ),
    # What a native install runs: the upgrade command the app prints, the setup builder's.
    Source("src/immich_memories/update_check.py", {"native install": rf"--python {_VERSION}\b"}),
    Source(
        "docs-site/src/components/SetupBuilder/recipes.ts",
        {"native install": rf"--python {_VERSION}\b"},
    ),
)
# A literal version in a workflow or a composite action; `${{ ... }}` expressions are skipped
# because they read one of these or a matrix cell.
_WORKFLOW_PIN = re.compile(
    rf"""(?:\b(?:PYTHON_VERSION|UV_PYTHON|python-version):\s*["']?|uv python install\s+["']?){_VERSION}\b"""
)
_WORKFLOW_GLOBS = (".github/workflows/*.yml", ".github/actions/*/action.yml")
# `--python 3.N` in a docs page: an install, upgrade or rollback command a reader copies.
_DOCS_PIN = re.compile(rf"--python {_VERSION}\b")
_DOCS_GLOBS = ("docs-site/docs/**/*.md", "docs-site/docs/**/*.mdx")


def _minor(text: str) -> str:
    return ".".join(text.strip().split(".")[:2])


def _pins(root: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Every `(file:line, 3.N)` pin found, and a message for each expected pin that is missing."""
    found: list[tuple[str, str]] = []
    missing: list[str] = []
    for source in SOURCES:
        lines = (root / source.path).read_text().splitlines()
        for name, pattern in source.pins.items():
            hits = [
                (f"{source.path}:{number}", match.group(1))
                for number, line in enumerate(lines, start=1)
                if (match := re.search(pattern, line))
            ]
            if not hits:
                missing.append(f"{source.path}: no {name} pin found")
            found.extend(hits)
    for globs, pin in ((_WORKFLOW_GLOBS, _WORKFLOW_PIN), (_DOCS_GLOBS, _DOCS_PIN)):
        found.extend(_scan(root, globs, pin))
    return found, missing


def _scan(root: Path, globs: tuple[str, ...], pin: re.Pattern[str]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            relative = path.relative_to(root).as_posix()
            for number, line in enumerate(path.read_text().splitlines(), start=1):
                found.extend(
                    (f"{relative}:{number}", match.group(1)) for match in pin.finditer(line)
                )
    return found


def disagreements(root: Path) -> list[str]:
    """One message per pin that differs from `.python-version` or could not be found."""
    expected = _minor((root / REFERENCE).read_text())
    found, missing = _pins(root)
    wrong = [
        f"{where} says {version}, {REFERENCE} says {expected}"
        for where, version in found
        if version != expected
    ]
    return wrong + missing


def main() -> int:
    problems = disagreements(REPO)
    for problem in problems:
        print(problem)
    if problems:
        print(f"Move every pin above to the Python in {REFERENCE}, or change it there first.")
        return 1
    print(f"every shipped, CI and native-install Python matches {REFERENCE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
