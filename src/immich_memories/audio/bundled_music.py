"""Bundled royalty-free music, used when no generation backend is available.

The music-v5 library (``models fetch``, built into the Docker image) plays when it
is installed; until then a music-v4 library already on the disk does. Without either,
the older tracks of the separate ``immich-memories-music`` distribution (the ``music``
extra) play, so a plain install stays small and the Docker image has music without a
GPU or a music server.

Your own folder (``audio.local_music_dir``), laid out the same way, takes the
bundle's place for every mood it has a folder for.
"""

from __future__ import annotations

import json
import logging
import random
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from immich_memories.audio.mood_analyzer import MOOD_FOLDERS
from immich_memories.audio.style_gate import StyleGate, canonical_style
from immich_memories.cache.file_facts import remembered_fact

logger = logging.getLogger(__name__)

_SUFFIXES = (".opus", ".mp3", ".m4a", ".flac", ".ogg", ".wav")

# The package ships five folders; the analyser's mood families are wider than
# that. A near neighbour is better music for the memory than the flat pool, so
# the families with no folder of their own borrow the closest one that has.


def bundled_library() -> Path | None:
    """Directory of bundled tracks: music-v5 when installed, else music-v4, else the 0.1.0 package.

    Reads the disk only. A film never downloads music; ``models fetch`` and the
    image build put music-v5 in place ahead of time.
    """
    from immich_memories.music_library import installed_music_v4, installed_music_v5

    installed = installed_music_v5()
    if installed is not None:
        return installed
    previous = installed_music_v4()
    if previous is not None:
        logger.info("music-v5 is not installed; using the music-v4 library (run `models fetch`)")
        return previous
    try:
        from immich_memories_music import tracks_dir
    except ImportError:
        logger.info("music-v5 is not installed and the music package is absent; no bundled music")
        return None
    directory = tracks_dir()
    if not directory.is_dir():
        return None
    logger.info("music-v5 is not installed; using the 0.1.0 tracks (run `models fetch`)")
    return directory


def music_library_for_mood(
    mood: str | None,
    own_library: Path | None,
    bundled: Path | None,
    *,
    own_library_named: bool = True,
) -> Path | None:
    """The library a film of this mood picks its music from: your folder, else the bundle.

    Your folder wins for every mood it has tracks for. A mood it lacks plays the
    bundled tracks for that mood; a mood neither has a folder for picks from all
    of your folder, since any track of yours is closer to what you want than any
    bundled one. The log names the mood, never the folder: the path comes from
    the config.
    """
    family = (mood or "").lower()
    if own_library is None or not _all_tracks(own_library):
        # The default folder rarely exists; only a folder someone named is worth a warning.
        log = logger.warning if own_library_named else logger.debug
        log("Your music folder is missing or has no tracks; films use the bundled music")
        return bundled
    if not family or _mood_folder_tracks(family, own_library):
        logger.info("Picking %s music from your music folder", family or "any")
        return own_library
    if bundled is not None and bundled.is_dir() and _mood_folder_tracks(family, bundled):
        logger.info("Your music folder has no %s tracks; using the bundled ones", family)
        return bundled
    # Neither library has the mood: any track of yours is closer to what you want.
    logger.info("No library has %s tracks; picking from all of your music folder", family)
    return own_library


def bundled_track_for_mood(
    mood: str | None,
    library: Path | None = None,
    cadence_seconds: float | None = None,
    gate: StyleGate | None = None,
    film_seconds: float | None = None,
    seed: int | None = None,
) -> Path | None:
    """Pick a bundled track for a mood: always the same one for a `seed`, else at random.

    A track the library tags with a style the film has not earned (`StyleGate`: post-rock,
    drum and bass, funk) is left out, as it is from the generator's styles. A library without
    tags, which is every library today, is unaffected.

    Falls back to any bundled track when the mood has no folder of its own: some
    music beats silence, and the analyser's mood vocabulary is wider than the set
    of moods we ship.

    With a photo cadence, the pick is among the tracks whose beat divides that
    cadence -- the bundled counterpart to asking a generator for a beat-aligned
    tempo (#312). Without photos there is no rhythm to sync to, so every track of
    the mood is in.

    A film whose length is known (``film_seconds``) takes one of the short songs while one
    lasts until its end, and a long one above that (`_songs_for_length`). Mood and style come
    before the length, the beat after it.
    """
    root = library if library is not None else bundled_library()
    if root is None or not root.is_dir():
        return None

    gate = gate or StyleGate()
    candidates = _gated(_mood_candidates(mood, root), root, gate)
    # Another mood's track is nearer than silence.
    candidates = candidates or _gated(_all_tracks(root), root, gate)
    if not candidates:
        return None

    songs = _songs_for_length(candidates, film_seconds)
    rng = random.Random(seed)  # noqa: S311  # nosec B311 - a musical choice, not a secret
    chosen = rng.choice(_fitting_tracks(songs, cadence_seconds) or songs)
    logger.info("Using music track: %s/%s", chosen.parent.name, chosen.name)
    return chosen


def _mood_candidates(mood: str | None, root: Path) -> list[Path]:
    """Tracks in the mood's own folder, or the whole library when it has none."""
    return _mood_folder_tracks((mood or "").lower(), root) or _all_tracks(root)


def _mood_folder_tracks(family: str, root: Path) -> list[Path]:
    """The tracks of a mood's folder: its own name first, then the near neighbour's.

    The bundle has no folder for some moods; a library of your own may.
    """
    for name in dict.fromkeys((family, MOOD_FOLDERS.get(family, family))):
        folder = root / name
        tracks = _tracks_in(folder) if folder.is_dir() else []
        if tracks:
            return tracks
    return []


def library_has_tracks(root: Path | None) -> bool:
    """Whether a music library holds at least one track in a mood folder."""
    return root is not None and bool(_all_tracks(root))


def _all_tracks(root: Path) -> list[Path]:
    """Every track in the library's mood folders."""
    if not root.is_dir():
        return []
    return sorted(
        track for child in root.iterdir() if child.is_dir() for track in _tracks_in(child)
    )


def _tracks_in(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in _SUFFIXES)


def _fitting_tracks(candidates: list[Path], cadence_seconds: float | None) -> list[Path]:
    """The candidates whose beat lands on the cadence, when there is one to land on."""
    if not cadence_seconds:
        return []
    from immich_memories.audio.track_tempo import tracks_on_cadence

    return tracks_on_cadence(candidates, cadence_seconds)


def _songs_for_length(tracks: list[Path], film_seconds: float | None) -> list[Path]:
    """The short songs that play until the film ends, else the long ones.

    This is the one place that splits short from long, and the split comes from the tracks:
    a song is short when it lasts less than half as long as the longest one here. The
    film moves to the long songs where the last short one would have to loop.
    Tracks of one length only (one style, an older library) are one group, whatever the film.
    """
    if film_seconds is None or len(tracks) < 2:
        return tracks
    # A track's length up to its outro never changes, and reading it is a full decode.
    lasts = {track: remembered_fact("track-plays", track, _plays_for) or 0.0 for track in tracks}
    half = max(lasts.values()) / 2
    short = [track for track in tracks if film_seconds <= lasts[track] < half]
    return short or [track for track in tracks if lasts[track] >= half]


def _plays_for(track: Path) -> float | None:
    """Seconds the track plays before its outro, or None when it cannot be read."""
    from immich_memories.audio.song_loop import plays_for

    try:
        return plays_for(track)
    except (subprocess.SubprocessError, OSError, ValueError):
        logger.debug("No length read from %s; other tracks go first", track.name)
        return None


# An optional `styles.json` at the library's root names the style of the tracks that have one:
# {"energetic/track.opus": "postrock"}, keys relative to the library. The music-v5 library ships it.
STYLES_FILE = "styles.json"


def track_styles(root: Path) -> dict[str, str]:
    """The library's per-track styles, or none when it ships no `styles.json`."""
    try:
        data = json.loads((root / STYLES_FILE).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): canonical_style(str(v)) for k, v in data.items()}


def track_map(track: Path, root: Path) -> dict[str, Any] | None:
    """The selected track's song map, if the library ships a readable one."""
    from pydantic import TypeAdapter

    from immich_memories.audio.song_map import SongMap

    try:
        library = json.loads((root / "maps.json").read_text(encoding="utf-8"))
        mapped = library["tracks"][track.relative_to(root).as_posix()]
        return asdict(TypeAdapter(SongMap).validate_python(mapped))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _gated(tracks: list[Path], root: Path, gate: StyleGate) -> list[Path]:
    """The tracks whose tagged style this film may have; an untagged track always may."""
    styles = track_styles(root)
    if not styles:
        return tracks
    return [
        t
        for t in tracks
        if gate.allows(styles.get(t.relative_to(root).as_posix(), ""), t.parent.name)
    ]
