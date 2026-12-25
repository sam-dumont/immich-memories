"""CI draws the docs diagrams from a kept image, and installs nothing to do it.

On main, 2026-12-18, `apk add` could not reach Alpine's mirror while the renderer was being
built, and a gate that compares committed pictures went red. These run the real make target
and Dockerfile command with a stand-in for Docker and apk.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "docs-site/diagrams/Dockerfile"


def _stand_in(directory: Path, name: str, body: str) -> None:
    command = directory / name
    command.write_text(f"#!/bin/sh\n{body}\n")
    command.chmod(0o755)


def _env(directory: Path) -> dict[str, str]:
    return {**os.environ, "PATH": f"{directory}{os.pathsep}{os.environ['PATH']}"}


@pytest.fixture
def docker(tmp_path: Path):
    """`make docs-diagrams-image` against a Docker that keeps images as one file."""
    present, log, archive = tmp_path / "present", tmp_path / "log", tmp_path / "image.tar"
    # WHY: replaces the Docker daemon; it records what it is asked and can refuse to build.
    _stand_in(
        tmp_path,
        "docker",
        f"""echo "$1" >> "{log}"
case "$1" in
  image) [ -e "{present}" ] ;;
  load) [ -s "$4" ] && touch "{present}" ;;
  build) [ -z "$REFUSE_BUILD" ] && touch "{present}" ;;
  save) echo image > "$3" ;;
esac""",
    )

    def make(*, refuse_build: bool = False) -> tuple[int, list[str]]:
        log.write_text("")
        done = subprocess.run(
            ["make", "docs-diagrams-image", f"DIAGRAMS_ARCHIVE={archive}"],
            cwd=ROOT,
            env=_env(tmp_path) | ({"REFUSE_BUILD": "1"} if refuse_build else {}),
            check=False,
            capture_output=True,
        )
        return done.returncode, log.read_text().split()

    make.present = present  # type: ignore[attr-defined]
    make.archive = archive  # type: ignore[attr-defined]
    return make


def test_the_renderer_is_built_once_then_loaded_from_what_ci_kept(docker) -> None:
    assert docker() == (0, ["image", "build", "save"])
    assert docker() == (0, ["image"])

    docker.present.unlink()  # The next runner starts without the image, but with the archive.

    assert docker() == (0, ["image", "load", "image"])


def test_an_archive_that_does_not_load_is_built_again(docker) -> None:
    docker.archive.write_text("")

    code, asked = docker()

    assert (code, "build" in asked) == (0, True)


def test_a_renderer_that_does_not_build_fails_and_is_not_kept(docker) -> None:
    code, asked = docker(refuse_build=True)

    assert code != 0
    assert "save" not in asked


@pytest.mark.parametrize(("failures", "expected"), [(0, (0, 1)), (2, (0, 3)), (9, (1, 3))])
def test_the_download_is_tried_three_times_and_a_missing_version_still_fails(
    tmp_path: Path, failures: int, expected: tuple[int, int]
) -> None:
    install = re.search(r"^RUN (for .*?)(?=\n\n)", DOCKERFILE.read_text(), re.M | re.S)
    assert install is not None
    calls = tmp_path / "calls"
    calls.touch()
    # WHY: replaces Alpine's package manager and the wait between attempts.
    _stand_in(tmp_path, "apk", f'echo x >> "{calls}"; [ "$(wc -l < "{calls}")" -gt {failures} ]')
    _stand_in(tmp_path, "sleep", "true")

    done = subprocess.run(["sh", "-c", install[1]], env=_env(tmp_path), check=False)

    assert (done.returncode, len(calls.read_text().splitlines())) == expected
