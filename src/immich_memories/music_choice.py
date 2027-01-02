"""What ``--music`` can say besides naming a file, read one way by the CLI and the web client."""

from __future__ import annotations

from pathlib import Path

# Whether the film plays on the music recorded there: as configured, always, never.
_WORDS: dict[str, bool | None] = {"auto": None, "recordings": True, "song": False}


def is_file(music: str | None) -> bool:
    """Whether the choice names a track; a file called like a word is given as ``./song``."""
    return bool(music) and music not in _WORDS


def music_file(music: str | None) -> Path | None:
    return Path(music) if music and is_file(music) else None


def plays_recordings(music: str | None, configured: str = "auto") -> bool | None:
    """True requests recordings and False requests a song. None leaves the choice to the cut.

    What the run says comes first, then ``audio.soundtrack``. A supplied file plays directly.
    """
    if is_file(music):
        return None
    asked = _WORDS.get(music) if music else None
    return _WORDS.get(configured) if asked is None else asked
