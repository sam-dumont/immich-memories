"""Which home a test run lives in: a throwaway one, unless it is known to need another.

Unit runs always leave the account's home. Integration runs used to keep it, and wrote test tracks,
fonts and kernels into the caches under it. They leave it too, with two exceptions:

- a launcher that already pointed HOME elsewhere (the Immich gates, the GPU runner) keeps its choice;
- the files named here need something of the account's. In a run that selects one of them, only
  that file sees the account's home; every other module gets a throwaway one.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

# These find the live Immich they read in the account's config, most of them while they are
# imported, to decide whether to skip.
READS_THE_ACCOUNTS_CONFIG = (
    "tests/integration/automation/test_auto_suggest.py",
    "tests/integration/cli/test_generate.py",
    "tests/integration/cli/test_generate_e2e.py",
    "tests/integration/live_photos/test_merge.py",
    "tests/integration/photos/test_photo_pipeline.py",
    "tests/integration/photos/test_render_real.py",
    "tests/integration/pipeline/test_clip_extraction_real.py",
    "tests/integration/pipeline/test_full_pipeline.py",
    "tests/integration/pipeline/test_generate_real.py",
    "tests/integration/pipeline/test_mega_flows.py",
    "tests/integration/pipeline/test_perf_pipeline.py",
    "tests/integration/pipeline/test_scenarios.py",
)
# These drive the docker command, which finds its server and logins under the account's home.
_DRIVES_DOCKER = ("tests/container",)
_NEEDS_THE_ACCOUNT = tuple(_REPO / name for name in (*READS_THE_ACCOUNTS_CONFIG, *_DRIVES_DOCKER))

# What these tools download is large and the same for everyone: it stays where it is.
_DOWNLOAD_FOLDERS = {
    "HF_HOME": ".cache/huggingface",
    "ACESTEP_CHECKPOINTS_DIR": ".cache/ace-step/checkpoints",
    "IMMICH_TEST_SCRIPT_FONTS": ".cache/immich-memories-tests/noto",
}


def needs_the_account(path: Path) -> bool:
    """Whether this test file is one of those named above."""
    return any(path.is_relative_to(named) for named in _NEEDS_THE_ACCOUNT)


def stays_in_the_accounts_home(selected: Iterable[Path], home: Path, account: Path) -> bool:
    """Whether the run keeps the account's home while it imports: a named file is selected."""
    return home == account and any(
        needs_the_account(path) or any(named.is_relative_to(path) for named in _NEEDS_THE_ACCOUNT)
        for path in selected
    )


def selected_paths(arguments: Iterable[str], started_in: Path) -> list[Path]:
    """The files and folders a pytest command names, without their `::test` part."""
    return [(started_in / argument.split("::")[0]).resolve() for argument in arguments]


def home_variables(home: Path) -> dict[str, str]:
    """The variables that make ``home`` the home."""
    return {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
    }


def download_folders(account: Path, environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """Where the download folders are, for the tools whose variable isn't set already."""
    return {
        key: str(account / folder)
        for key, folder in _DOWNLOAD_FOLDERS.items()
        if key not in environ
    }
