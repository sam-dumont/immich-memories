"""What the film's cuts take from its song, beyond the beat (#3136)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SongCues:
    """Places in the film's song, in seconds of the film, which starts where the song does.

    ``bars`` are its bar lines, kept only where the song's map confirmed the downbeat.
    """

    bars: tuple[float, ...] = ()
    # The song's peak, and the shot that opens the film's biggest moment. Both or neither.
    peak: float | None = None
    moment: str | None = None
    # Each chapter's first shot and the second a section of the song starts.
    chapters: tuple[tuple[str, float], ...] = ()
    # Stretches of the song that change how long photos hold.
    quiet: tuple[tuple[float, float], ...] = ()
    chorus: tuple[tuple[float, float], ...] = ()
