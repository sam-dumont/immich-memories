"""What the finished film spends its seconds on: content, titles, and map time on top.

A trip's maps fly and then hold (6 to 8 s), where the card or title they replace
costs its regular length (the divider or title duration). The film's budget only
ever reserved the regular length, so the difference is extra: it goes on top of
the requested length rather than out of the pictures, and is reported as such.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.join_policy import edge_seconds, overlap_frames, overlap_seconds
from immich_memories.shot_lengths import MIN_MOTION_SECONDS

# When each shot starts in a film and how long it is on screen, by asset id.
ShotTimes = dict[str, tuple[float, float]]


@dataclass(frozen=True)
class FilmTimeline:
    """Seconds of content, of titles at their regular cost, and of map time past it."""

    content_seconds: float
    title_seconds: float
    map_extra_seconds: float
    # Slots where two or three shots share the canvas, and the shots they show (#2468).
    shared_slots: int = 0
    shared_shots: int = 0

    def as_dict(self) -> dict[str, float]:
        """The rounded numbers a run record keeps; shared slots only when the film has some."""
        kept = {key: round(value, 1) for key, value in asdict(self).items()}
        if not self.shared_slots:
            del kept["shared_slots"], kept["shared_shots"]
        return kept

    def describe(self) -> str:
        """One line for a log or a run summary."""
        shared = (
            f" ({self.shared_shots} shots in {self.shared_slots} shared slots)"
            if self.shared_slots
            else ""
        )
        return (
            f"{self.content_seconds:.1f}s content{shared} + {self.title_seconds:.1f}s titles"
            f" + {self.map_extra_seconds:.1f}s map extra"
        )


def _regular_seconds(clip: AssemblyClip, title_settings: Any) -> float | None:
    """What a map-capable screen costs in the budget, or None for any other clip."""
    if clip.asset_id == "title_screen":
        return float(title_settings.title_duration)
    if clip.asset_id.startswith("location_"):
        return float(title_settings.month_divider_duration)
    return None


def lay_out(
    clips: Sequence[AssemblyClip],
    transitions: Sequence[str],
    fade_seconds: float,
    fps: float | None = None,
) -> tuple[ShotTimes, float]:
    """When each shot of a composed sequence plays, and the film's length.

    The preview of a cut and the record of a rendered film are both laid out here. With
    ``fps`` the clips and joins count whole frames, as the assembler plays them. Shots on
    one shared screen share its start and its time.
    """
    starts, end = _starts(clips, transitions, fade_seconds, fps)
    times: ShotTimes = {}
    for clip, (start, held) in zip(clips, starts, strict=True):
        if not (clip.is_title_screen or clip.extra):
            for shot in clip.cells or (clip,):
                times[shot.asset_id] = (start, held)
    return times, end


def film_parts(
    clips: Sequence[AssemblyClip],
    transitions: Sequence[str],
    fade_seconds: float,
    fps: float | None = None,
    pictures: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Everything the film plays, in order, each with the join it leaves by; None for the last.

    Kept with the run, so that somebody who marks "the join after 12" or "the map" is
    answered with what was drawn there, long after the film was made. A drawn unit goes by its
    first shot's id, which is also that shot's own when the unit was left out: only a part with a
    `unit` is the unit, and `pictures` says how many it shows in this film.
    """
    shown = pictures or {}
    starts, _ = _starts(clips, transitions, fade_seconds, fps)
    joins: list[str | None] = [*transitions[: max(0, len(clips) - 1)]]
    joins += [None] * (len(clips) - len(joins))
    for index, clip in enumerate(clips[:-1]):
        if drawn := clip.drawn_join or clips[index + 1].entered_by:
            joins[index] = drawn.effect
    return [
        {
            # A card's own key can hold the name of a place, so a card says only what it is.
            "key": "" if clip.is_title_screen else clip.asset_id,
            "start": round(start, 2),
            "seconds": round(held, 2),
            "card": clip.is_title_screen,
            "title": clip.asset_id == "title_screen",
            "map": clip.shows_map,
            "unit": None if clip.moments is None else {"pictures": shown.get(clip.asset_id)},
            "shots": []
            if clip.is_title_screen or clip.extra
            else [shot.asset_id for shot in clip.cells or (clip,)],
            "join": join,
        }
        for clip, (start, held), join in zip(clips, starts, joins, strict=True)
    ]


def _starts(
    clips: Sequence[AssemblyClip],
    transitions: Sequence[str],
    fade_seconds: float,
    fps: float | None,
) -> tuple[list[tuple[float, float]], float]:
    """When each clip starts and how long it holds, and the film's length."""
    starts: list[tuple[float, float]] = []
    start = 0.0
    fade_frames = int(fade_seconds * fps) if fps else 0
    for index, clip in enumerate(clips):
        held = int(clip.duration * fps) / fps if fps else clip.duration
        starts.append((start, held))
        start += held
        if index < len(transitions):
            kind = transitions[index]
            start -= (
                overlap_frames(kind, fade_frames) / fps
                if fps
                else overlap_seconds(kind, fade_seconds)
            )
    return starts, max(0.0, start)


def _trimmable(
    clips: list[AssemblyClip],
    transitions: Sequence[str],
    fade_seconds: float,
    fps: float | None,
    certified: Collection[str],
) -> list[float]:
    edges = [0.0, *(2 * edge_seconds(kind, fade_seconds) for kind in transitions), 0.0]
    spare = []
    for i, clip in enumerate(clips):
        floor = max(MIN_MOTION_SECONDS, edges[i], edges[i + 1])
        if clip.is_title_screen or clip.cells or clip.moments or clip.asset_id in certified:
            spare.append(0.0)
        elif fps:
            spare.append(max(0, int(clip.duration * fps) - math.ceil(floor * fps)))
        else:
            spare.append(max(0.0, clip.duration - floor))
    return spare


def fit_finished_film(
    clips: list[AssemblyClip],
    transitions: Sequence[str],
    fade_seconds: float,
    *,
    requested: float | None,
    fps: float | None = None,
    certified: Collection[str] = (),
) -> list[AssemblyClip]:
    """Fit the composed film, cards and joins included. Honour a longer explicit request.

    With a frame rate, spend whole frames: rounding a fade down can leave the film
    longer than its preview. Only ordinary shots pay, and both joins still fit.
    """
    from immich_memories.planning.memory_length import LONGEST_FILM_SECONDS

    if requested is not None and requested > LONGEST_FILM_SECONDS:
        return clips
    _, seconds = _starts(clips, transitions, fade_seconds, fps)
    excess = seconds - LONGEST_FILM_SECONDS
    if fps:
        excess = round(seconds * fps) - int(LONGEST_FILM_SECONDS * fps)
    if excess <= 0:
        return clips

    spare = _trimmable(clips, transitions, fade_seconds, fps, certified)
    room = sum(spare)
    if excess > room + 1e-9:
        raise ValueError(
            "The film still exceeds ten minutes with every ordinary shot at its minimum"
        )
    if not room:
        return clips
    # Leave a nanosecond for adding up the resulting holds in preview.
    if not fps:
        excess += 1e-9
    # Round the cumulative cut, not each shot's share: a one-frame excess in a
    # film of hundreds of shots must cost exactly one frame.
    share = min(1.0, excess / room)
    spent = removed = 0.0
    fitted = []
    for clip, available in zip(clips, spare, strict=True):
        spent += available
        due = round(spent * share) if fps else spent * share
        take = due - removed
        if take:
            length = (int(clip.duration * fps) - take + 0.5) / fps if fps else clip.duration - take
            clip = replace(clip, duration=length)
        fitted.append(clip)
        removed = due
    return fitted


def shots_shown(clips: Iterable[AssemblyClip]) -> int:
    """How many of the cut's shots the film shows: a shared slot counts each of its shots."""
    return sum(len(clip.cells) or 1 for clip in clips if not (clip.is_title_screen or clip.extra))


def measure_film_timeline(final_clips: list[AssemblyClip], title_settings: Any) -> FilmTimeline:
    """Split a composed clip list into content, regular title time and map extra."""
    content = titles = extra = 0.0
    shared = [clip for clip in final_clips if clip.cells]
    for clip in final_clips:
        if not clip.is_title_screen:
            content += clip.duration
            continue
        regular = _regular_seconds(clip, title_settings)
        over = max(0.0, clip.duration - regular) if regular is not None else 0.0
        titles += clip.duration - over
        extra += over
    return FilmTimeline(content, titles, extra, len(shared), sum(len(c.cells) for c in shared))
