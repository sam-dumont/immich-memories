"""Where ACE Music V1 Flash lives on this machine, and what its licence asks us to say.

Flash runs from a sibling `.venv-flash` that `make install-flash` creates next to each checkout,
the way ACE-Step runs from `.venv-acestep`. Its weights are shared between checkouts in one
models folder: `ACEMUSIC_MODELS_DIR`, else the folder Flash's own tools use.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# The weights licence asks every product that runs Flash to show the text "ACE Music" linked to
# this address: in the interface where users create or play music, in help or version output
# and in the docs (https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE).
ACE_MUSIC_NAME = "ACE Music"
ACE_MUSIC_URL = "https://acemusic.ai"
# One line for help and version output: the text and the address, as the licence words it.
ATTRIBUTION_TEXT = f"{ACE_MUSIC_NAME} ({ACE_MUSIC_URL})"

MUSIC_DOCS = "https://sam-dumont.github.io/immich-memories/docs/better/music"
DEFAULT_MODELS_DIR = Path.home() / ".local" / "share" / "acemusic" / "models"
# What a load needs on disk: the DiT and the audio decoder, and one language model folder.
_REQUIRED_FOLDERS = ("dit", "decoder")
_LANGUAGE_MODEL_FOLDERS = ("lm-mlx-4bit", "lm-mlx-8bit", "lm-int4", "lm-int8", "lm-fp8", "lm")


def flash_python() -> Path | None:
    """Find the sibling environment installed by make install-flash."""
    candidate = Path(sys.prefix).parent / ".venv-flash" / "bin" / "python"
    # Checking the prefix avoids recursion; both environments can symlink one Python binary.
    if candidate.is_file() and candidate.parent.parent != Path(sys.prefix):
        return candidate
    return None


def models_dir() -> Path:
    """The folder holding Flash's weights."""
    configured = os.environ.get("ACEMUSIC_MODELS_DIR", "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_MODELS_DIR


def is_ready() -> bool:
    """Whether Flash's environment is installed and its weights are in the models folder."""
    return flash_python() is not None and not missing_weights(models_dir())


def missing_weights(folder: Path) -> list[str]:
    """The parts of Flash's weights this folder lacks; empty when a load can start."""
    missing = [name for name in _REQUIRED_FOLDERS if not (folder / name / "config.json").is_file()]
    if not any((folder / name / "config.json").is_file() for name in _LANGUAGE_MODEL_FOLDERS):
        missing.append("lm")
    return missing


def install_hint(prefix: str | None = None) -> str:
    """What to do about a missing Flash, said for where this is installed."""
    makefile = Path(prefix or sys.prefix).parent / "Makefile"
    if makefile.is_file() and "install-flash" in makefile.read_text(errors="ignore"):
        return "Run make install-flash in this checkout (every new clone or worktree needs it)"
    return f"Flash music is not part of this install; see {MUSIC_DOCS}"
