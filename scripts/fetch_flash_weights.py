#!/usr/bin/env python3
"""Download the ACE Music V1 Flash weights this machine loads (`make install-flash` runs it).

Runs in the `.venv-flash` environment, which has huggingface_hub. Takes the models folder and the
language model folder this host loads (`flash_plan`: `lm-mlx-4bit` on Apple silicon, `lm-int4`,
`lm-int8` or `lm` on NVIDIA) and fetches only those and the shared ones, so a Mac gets about 10 GB
and not the whole repository. `lm-int4` is the folder an 8 GB NVIDIA card loads.

The weights licence (`LICENSE` in the repository) comes with them.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPOSITORY = "ACE-Music/ACE-Music-V1-Flash"
COMMON = ["dit/*", "decoder/*", "drafter/*", "config.json", "LICENSE", "LICENSE-APACHE-2.0.txt"]


def patterns_for(language_model_folder: str) -> list[str]:
    """What to fetch: the shared folders and only the language model folder the plan picks."""
    return [*COMMON, f"{language_model_folder}/*"]


def main() -> None:
    from huggingface_hub import snapshot_download

    folder = Path(sys.argv[1]).expanduser()
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    patterns = patterns_for(sys.argv[2])
    print(f"Fetching ACE Music V1 Flash weights into {folder} ({', '.join(patterns)})", flush=True)
    snapshot_download(REPOSITORY, local_dir=folder, allow_patterns=patterns)


if __name__ == "__main__":
    main()
