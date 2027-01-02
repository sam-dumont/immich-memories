"""Share frames among photos before the joins move onto the beat."""

from __future__ import annotations

from collections.abc import Sequence
from math import ceil
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.beat_cuts import Shot
    from immich_memories.processing.song_cues import SongCues


def _photo(clip: AssemblyClip) -> bool:
    if clip.is_title_screen or clip.shows_map or clip.moments is not None:
        return False
    return all(cell.is_photo for cell in clip.cells) if clip.cells else clip.is_photo


def _request(shot: Shot, second: float, middle: float, beat: int, cues: SongCues) -> int | None:
    """Frames asked for, or None for a plain photo that can pay the balance."""
    if any(start <= second < end for start, end in cues.quiet):
        return 2 * beat if shot.frames <= middle else 0
    if any(start <= second < end for start, end in cues.chorus):
        return -min(beat, shot.shrink) if shot.frames >= middle else 0
    return None


def _balance(
    shots: Sequence[Shot], plain: list[int], frames: int, beat: int
) -> dict[int, int] | None:
    """Spread the balance over the plain photos, each giving or taking at most a beat."""
    room = {i: min(beat, shots[i].grow if frames > 0 else shots[i].shrink) for i in plain}
    left = abs(frames)
    if sum(room.values()) < left:
        return None
    changes = {}
    while left:
        # A fade can leave less than a beat to give. Spread any remainder the same way.
        available = [i for i, amount in room.items() if amount]
        count = ceil(left / beat)
        for n in range(count):
            i = available[int((n + 0.5) * len(available) / count)]
            change = min(room.pop(i), left)
            changes[i] = change if frames > 0 else -change
            left -= change
    return changes


def paced_frames(
    clips: Sequence[AssemblyClip],
    shots: Sequence[Shot],
    bounds: Sequence[float],
    fps: int,
    beat: int,
    cues: SongCues,
) -> list[int]:
    """Give quiet photos two beats and take one from each chorus photo, keeping the total.

    The bounds are the film's joins in frames, with its start and end included. A photo
    already longer or shorter than the median doesn't get the same change twice.
    """
    frames = [shot.frames for shot in shots]
    photos = [i for i, shot in enumerate(shots) if (shot.shrink or shot.grow) and _photo(clips[i])]
    if not photos:
        return frames
    middle = median(frames[i] for i in photos)
    asks = {}
    plain = []
    for i in photos:
        second = (bounds[i] + bounds[i + 1]) / (2 * fps)
        ask = _request(shots[i], second, middle, beat, cues)
        if ask is None:
            plain.append(i)
        elif ask:
            asks[i] = ask

    while asks:
        total = sum(asks.values())
        changes = _balance(shots, plain, -total, beat)
        if changes is not None:
            for i, change in (asks | changes).items():
                frames[i] += change
            break
        # Drop the last request on the side asking for more than the other photos have.
        del asks[next(i for i in reversed(asks) if asks[i] * total > 0)]
    return frames
