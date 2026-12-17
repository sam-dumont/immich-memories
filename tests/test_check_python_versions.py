"""The Python the images ship, the checkout's default and CI's default stay one version."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_python_versions.py"


@pytest.fixture(scope="module")
def checker():
    spec = importlib.util.spec_from_file_location("check_python_versions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # dataclasses resolve the owning module by name
    spec.loader.exec_module(module)
    return module


def _tree(root: Path, overrides: dict[str, str] | None = None) -> Path:
    files = {
        ".python-version": "3.13\n",
        "docker/Dockerfile": (
            "FROM node:26-slim@sha256:aa AS web-client\n"
            "FROM python:3.13-slim@sha256:bb AS builder\n"
            "FROM python:3.13-slim@sha256:bb\n"
        ),
        "docker/Dockerfile.inference": (
            "ARG PYTHON_BASE=python:3.13-slim@sha256:bb\nARG CUDA_PYTHON=3.13.16\n"
        ),
        ".github/workflows/ci.yml": (
            "env:\n"
            '  PYTHON_VERSION: "3.13"\n'
            "jobs:\n"
            "  test:\n"
            "    env:\n"
            "      UV_PYTHON: ${{ matrix.python-version }}\n"
            "    steps:\n"
            "      - with:\n"
            "          python-version: ${{ env.PYTHON_VERSION }}\n"
            "      - run: uv python install 3.13\n"
        ),
        "scripts/ci_scope.py": (
            'ONE_CELL = (("ubuntu-24.04", "3.13"),)\n'
            'PULL_REQUEST_CELLS = (("ubuntu-24.04", "3.11"),)\n'
            'COVERAGE_CELL = ("ubuntu-24.04", "3.13")\n'
        ),
        "Makefile": (
            "install-resolve-check:\n"
            '\t\t--python-version 3.13 --python-platform "$$platform" >/dev/null\n'
            "demucs-locks:\n"
            "\tuv pip compile docker/demucs-requirements.in --python-version 3.13 \\\n"
            "\t  -o docker/demucs-cpu-requirements.txt\n"
        ),
        "src/immich_memories/update_check.py": (
            '        "uv tool install --python 3.13 --prerelease if-necessary-or-explicit "\n'
        ),
        "docs-site/src/components/SetupBuilder/recipes.ts": (
            "  return `uv tool install --python 3.13 --prerelease if-necessary-or-explicit`;\n"
        ),
        "docs-site/docs/run/uv-pip.md": (
            "Python 3.13 is the default; 3.11 and 3.12 still work.\n"
            "uv pip install --python .venv/bin/python laya-mlx\n"
        ),
    }
    files.update(overrides or {})
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_a_tree_that_agrees_passes(checker, tmp_path: Path) -> None:
    assert checker.disagreements(_tree(tmp_path)) == []


def test_an_image_on_another_python_is_named_with_its_line(checker, tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "docker/Dockerfile": "FROM python:3.13-slim@sha256:bb AS builder\nFROM python:3.11-slim@sha256:cc\n"
        },
    )

    assert checker.disagreements(root) == [
        "docker/Dockerfile:2 says 3.11, .python-version says 3.13"
    ]


def test_the_cuda_interpreter_and_ci_defaults_are_checked(checker, tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "docker/Dockerfile.inference": "ARG PYTHON_BASE=python:3.13-slim@sha256:bb\nARG CUDA_PYTHON=3.12.9\n",
            ".github/workflows/ci.yml": 'env:\n  PYTHON_VERSION: "3.12"\n',
        },
    )

    assert checker.disagreements(root) == [
        "docker/Dockerfile.inference:2 says 3.12, .python-version says 3.13",
        ".github/workflows/ci.yml:2 says 3.12, .python-version says 3.13",
    ]


def test_the_coverage_cell_and_the_image_locks_follow_too(checker, tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "scripts/ci_scope.py": 'ONE_CELL = (("ubuntu-24.04", "3.13"),)\nCOVERAGE_CELL = ("ubuntu-24.04", "3.12")\n',
            "Makefile": (
                "install-resolve-check:\n"
                '\t\t--python-version 3.13 --python-platform "$$platform" >/dev/null\n'
                "demucs-locks:\n"
                "\tuv pip compile docker/demucs-requirements.in --python-version 3.11 \\\n"
            ),
        },
    )

    assert checker.disagreements(root) == [
        "scripts/ci_scope.py:2 says 3.12, .python-version says 3.13",
        "Makefile:4 says 3.11, .python-version says 3.13",
    ]


def test_the_native_install_default_follows_too(checker, tmp_path: Path) -> None:
    """The command the docs, the setup builder and the update check print installs one Python."""
    root = _tree(
        tmp_path,
        {
            "src/immich_memories/update_check.py": '"uv tool install --python 3.12 --prerelease "\n',
            "docs-site/docs/reference/llm-providers.md": (
                'Intro\n\n```bash\nuv tool install --python 3.12 "immich-memories[all-mac]"\n```\n'
            ),
            "Makefile": (
                "install-resolve-check:\n"
                '\t\t--python-version 3.12 --python-platform "$$platform" >/dev/null\n'
                "demucs-locks:\n"
                "\tuv pip compile docker/demucs-requirements.in --python-version 3.13\n"
            ),
        },
    )

    assert checker.disagreements(root) == [
        "Makefile:2 says 3.12, .python-version says 3.13",
        "src/immich_memories/update_check.py:1 says 3.12, .python-version says 3.13",
        "docs-site/docs/reference/llm-providers.md:4 says 3.12, .python-version says 3.13",
    ]


def test_the_update_check_must_keep_naming_its_python(checker, tmp_path: Path) -> None:
    root = _tree(
        tmp_path, {"src/immich_memories/update_check.py": '"uv tool install --prerelease "\n'}
    )

    assert checker.disagreements(root) == [
        "src/immich_memories/update_check.py: no native install pin found",
    ]


def test_a_source_that_stops_naming_its_python_fails_instead_of_passing(
    checker, tmp_path: Path
) -> None:
    root = _tree(
        tmp_path, {"docker/Dockerfile.inference": "ARG PYTHON_BASE=python:3.13-slim@sha256:bb\n"}
    )

    assert checker.disagreements(root) == [
        "docker/Dockerfile.inference: no CUDA_PYTHON pin found",
    ]


def test_the_repository_agrees_with_itself() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stdout + result.stderr
