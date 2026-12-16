"""The README inside a built package names the release it ships with (#3057)."""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest
from scripts.check_package_readme import check_dist, readme_pin_problems
from scripts.release_pin import pin_repository

ROOT = Path(__file__).resolve().parents[1]
SNIPPET = """# Immich Memories

   ```bash
   VERSION={pin}
   curl -fLO "https://github.com/sam-dumont/immich-memories/releases/download/v${{VERSION}}/docker-compose.yml"
   curl -fLO "https://github.com/sam-dumont/immich-memories/releases/download/v${{VERSION}}/example.env"
   ```
"""


def _readme(pin: str) -> str:
    return SNIPPET.format(pin=pin)


def _write_dist(dist: Path, readme: str, sdist_readme: str | None = None) -> None:
    """A wheel and an sdist shaped like `uv build`'s, carrying `readme` as the description."""
    dist.mkdir(parents=True, exist_ok=True)
    metadata = (
        "Metadata-Version: 2.4\nName: immich-memories\nVersion: 1.2.0rc1\n"
        "Description-Content-Type: text/markdown\n\n" + readme
    )
    with zipfile.ZipFile(dist / "immich_memories-1.2.0rc1-py3-none-any.whl", "w") as wheel:
        wheel.writestr("immich_memories-1.2.0rc1.dist-info/METADATA", metadata)
    with tarfile.open(dist / "immich_memories-1.2.0rc1.tar.gz", "w:gz") as sdist:
        for name, text in (
            ("immich_memories-1.2.0rc1/PKG-INFO", metadata),
            ("immich_memories-1.2.0rc1/README.md", sdist_readme or readme),
        ):
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            sdist.addfile(info, io.BytesIO(data))


def test_a_readme_pinned_to_its_own_release_passes():
    assert readme_pin_problems(_readme("1.2.0-rc.1"), "1.2.0-rc.1") == []


def test_a_readme_pinned_to_the_previous_release_fails():
    problems = readme_pin_problems(_readme("1.1.0"), "1.2.0-rc.1")

    assert problems and "1.1.0" in problems[0]


def test_a_literal_download_url_naming_another_release_fails():
    readme = _readme("1.1.1") + (
        "\n   curl -fLO https://github.com/sam-dumont/immich-memories/releases/download/"
        "v1.1.0/docker-compose.gpu.yml\n"
    )

    problems = readme_pin_problems(readme, "1.1.1")

    assert len(problems) == 1 and "v1.1.0" in problems[0]


def test_a_readme_without_the_download_recipe_fails():
    assert readme_pin_problems("# Immich Memories\n", "1.1.1")


def test_check_dist_reads_the_wheel_description_and_the_sdist_readme(tmp_path):
    _write_dist(tmp_path, _readme("1.2.0-rc.1"))

    assert check_dist(tmp_path, "1.2.0-rc.1") == []


def test_check_dist_names_every_artifact_that_lags(tmp_path):
    _write_dist(tmp_path, _readme("1.1.0"), sdist_readme=_readme("1.2.0-rc.1"))

    problems = check_dist(tmp_path, "1.2.0-rc.1")

    assert {problem.split(":")[0] for problem in problems} == {
        "immich_memories-1.2.0rc1-py3-none-any.whl METADATA",
        "immich_memories-1.2.0rc1.tar.gz PKG-INFO",
    }


def test_check_dist_fails_without_a_wheel_or_an_sdist(tmp_path):
    assert check_dist(tmp_path, "1.1.1")


@pytest.mark.parametrize("version", ["1.1.1", "1.2.0-rc.1"])
def test_pinning_the_build_tree_makes_the_repository_readme_pass(tmp_path, version):
    """The release pins a copy of main's tree before `uv build`; the README then passes."""
    for name in ("README.md", "docker-compose.yml"):
        (tmp_path / name).write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")

    pin_repository(tmp_path, version)

    assert readme_pin_problems((tmp_path / "README.md").read_text(encoding="utf-8"), version) == []
