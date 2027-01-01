"""The cut in shot order, read from an attempt directory: what the video will play.

The story view ranks stories by weight, which is how the editor thinks. The video
plays in the order saved with the cut. This module reads the
`plan.private.json` every attempt writes, lays the renderer's intervals from
`render-projection.private.json` over it, and yields one shot per carrier in the
order they will play: capture day, the story each was granted to, the moment it
depicts, its length, and a running timecode. Lengths and timecodes are the
film's, not the plan's: the renderer squeezes the granted seconds into the
timeline's content budget and the opening card plays before the first picture,
so a shot is timed and placed the way it will be watched. A month change gets a chapter
divider, the way the title planner puts one divider per month shown; a day change
under one story title is marked so a loose grouping reads as one.

It lives outside the UI package because the terminal reads the same record:
`runs story` prints it, and the end-of-run summary prints its first lines.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from babel.dates import format_skeleton

from immich_memories.analysis.dynamic.units import DynamicPlan
from immich_memories.analysis.facts.shot_reason import reads_as_telemetry, shot_reason_of_row
from immich_memories.generate_privacy import extract_trip_pins
from immich_memories.operations.groups_in_cut import effects_in_cut, groups_in_cut
from immich_memories.operations.groups_on_film import with_groups
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.processing.location_card_route import home_area
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.processing.timeline_preview import preview_timeline, seconds_on_screen

PLAN_FILE = "plan.private.json"
PROJECTION_FILE = "render-projection.private.json"
TRACE_FILE = "selection-trace.private.json"

# Carrier kinds the planner writes for moving pictures; anything else is held as a still.
MOTION_KINDS = frozenset({"video", "live-motion", "motion"})


_TITLE_PARTS = 2

NOT_IN_FILM = "not in the film: it could not be rendered"


def carrier_reason(row: Mapping[str, Any], title: str) -> str:
    """The editor's reason for a carrier, in words, without the story title in front.

    A plan written before #2487 stored the story title, then the no-model reader's
    "capture group" or a raw annotation line; such a reason is rebuilt from the shot's own
    facts, so `runs story` and the review page read the same either way.
    """
    text = str(row.get("why") or "").strip()
    text = text.removeprefix(f"{title}: ") if title else text
    if not text or reads_as_telemetry(text):
        return shot_reason_of_row(row, story_title=title)
    return text


def short_story_title(title: str) -> str:
    """A story named by its first two labels and how many more it joins.

    A no-model story joins every moment's label with " / ", five to ten places long.
    """
    parts = list(dict.fromkeys(part.strip() for part in title.split(" / ") if part.strip()))
    if len(parts) <= _TITLE_PARTS:
        return title
    return f"{' / '.join(parts[:_TITLE_PARTS])} and {len(parts) - _TITLE_PARTS} more"


@dataclass(frozen=True)
class Shot:
    asset_id: str
    taken: str
    day: str
    story_key: str
    story_title: str
    moment: str
    seconds: float
    start: float
    motion: bool
    new_day: bool
    chapter: str
    reason: str
    # What became of a Live Photo planned as motion that plays as its still, and why.
    note: str = ""
    # Whether it plays on the same screen as the shot before it, at the same time.
    beside: bool = False
    # The other shots of the screen it shares, as selection decided it.
    shared_with: tuple[str, ...] = ()
    # How many pictures the cut doesn't have are shown with it, in a group.
    together: int = 0

    @property
    def timecode(self) -> str:
        return _clock(self.start)


@dataclass(frozen=True)
class Storyboard:
    thesis: str
    shots: tuple[Shot, ...]
    film_seconds: float | None = None
    # The seconds of pictures and video the titles leave room for; an edit may not exceed it.
    content_budget_seconds: float | None = None
    # Whether the times are the finished film's own, or what its render is expected to give.
    rendered: bool = False

    @property
    def total_seconds(self) -> float:
        """Seconds of pictures and video: shots that share a screen count once."""
        return round(sum(shot.seconds for shot in self.shots if not shot.beside), 2)

    def as_rendered(
        self, times: Mapping[str, tuple[float, float]], film_seconds: float
    ) -> Storyboard:
        """This cut with the times its finished film recorded, beat moves included.

        A shot the film has no time for left it (a source that could not be prepared): it
        stays in the list, holding nothing.
        """
        shots: list[Shot] = []
        last: tuple[float, float] | None = None
        for shot in self.shots:
            played = times.get(shot.asset_id)
            if played is None:
                end = round(sum(last), 2) if last else 0.0
                shots.append(replace(shot, start=end, seconds=0.0, note=NOT_IN_FILM, beside=False))
                continue
            start, held = round(played[0], 2), round(played[1], 2)
            shots.append(replace(shot, start=start, seconds=held, beside=played == last))
            last = played
        return replace(self, shots=tuple(shots), film_seconds=film_seconds, rendered=True)

    @property
    def total_label(self) -> str:
        return _clock(self.total_seconds)

    @property
    def summary_label(self) -> str:
        """The pictures and video, and beside them the whole film the title cards make.

        The film's length is an estimate while the file does not exist: the music's
        beat still moves its joins.
        """
        count = len(self.shots)
        noun = "picture" if count == 1 else "pictures"
        pictures = f"{count} {noun}, {self.total_label} of pictures and video"
        if self.film_seconds is None:
            return pictures
        about = "" if self.rendered else "about "
        return f"{pictures}, {about}{_clock(self.film_seconds)} of film"


def _clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _month(taken: str) -> str:
    # The terminal's words are English; strftime would follow whatever C locale the host set.
    # The web client words the chapter itself from `taken`, in the reader's language.
    try:
        return format_skeleton("yMMMM", datetime.fromisoformat(taken), locale="en")
    except ValueError:
        return ""


def _interval_seconds(projection: Mapping[str, Any] | None, asset_id: str) -> float | None:
    intervals = (projection or {}).get("intervals") or {}
    bounds = intervals.get(asset_id)
    if not isinstance(bounds, list | tuple) or len(bounds) != 2:
        return None
    try:
        return round(float(bounds[1]) - float(bounds[0]), 2)
    except (TypeError, ValueError):
        return None


def _recorded_timeline(plan: Mapping[str, Any]) -> TimelinePlan | None:
    timeline = (plan.get("render_timing") or {}).get("timeline")
    if not isinstance(timeline, Mapping):
        return None
    try:
        return TimelinePlan(**timeline)
    except TypeError:
        # A record written against a timeline this version no longer knows: the
        # shot order is still readable, so report it untimed rather than nothing.
        return None


def _content_budget(plan: Mapping[str, Any], timeline: TimelinePlan | None) -> float | None:
    recorded = (plan.get("duration_realization") or {}).get(
        "content_budget_seconds", plan.get("content_cap_seconds")
    )
    if recorded is not None:
        return float(recorded)
    return timeline.content_budget if timeline is not None else None


def _trip_pins(clips: list[AssemblyClip], extras: Mapping[str, Any]) -> list[tuple[float, float]]:
    """The places a trip's map visits, one pin per spot, home left off: the render's own rule."""
    home = home_area(extras.get("home_lat"), extras.get("home_lon"), extras.get("home_radius_km"))
    pins, _ = extract_trip_pins(
        [c for c in clips if home is None or not home.holds(c.latitude, c.longitude)]
    )
    return pins


def _cut_clips(plan: Mapping[str, Any], rows: list, granted: list[float]) -> list[AssemblyClip]:
    locations = plan.get("locations") or {}
    return [
        AssemblyClip(
            Path(),
            seconds,
            asset_id=str(row["asset_id"]),
            date=row.get("taken"),
            is_photo=str(row.get("kind", "")).endswith("still"),
            **(locations.get(row["asset_id"]) or {}),
        )
        for row, seconds in zip(rows, granted, strict=True)
    ]


def _film_timing(
    plan: Mapping[str, Any],
    rows: list,
    granted: list[float],
    title_extras: Mapping[str, Any] | None = None,
    effects: DynamicPlan | None = None,
) -> tuple[float, dict[str, tuple[float, float]], float | None]:
    """The renderer's content squeeze, the opening card's offset and the film's length.

    The squeeze is what `apply_final_content_budget` will apply: a selection over
    its content budget is scaled down to fit, so a shot is held for less than the
    editor granted it. Shots that share a screen count once, as they do there. The groups of
    `effects` are laid over that cut, at their own length.
    """
    timeline = _recorded_timeline(plan)
    budget = _content_budget(plan, timeline)
    slots = [slot for row in rows if len(slot := row.get("slot") or ()) > 1]
    clips = _cut_clips(plan, rows, granted)
    content_seconds = seconds_on_screen(clips, slots)
    squeeze = 1.0
    if budget is not None and 0.0 < budget < content_seconds:
        squeeze = budget / content_seconds
    if timeline is None:
        return squeeze, {}, None
    policy = (plan.get("render_timing") or {}).get("policy") or {}
    options = json.loads(policy.get("title_settings_json") or "null") or {}
    # What the policy leaves out (the maps, the home base) is the caller's: the render takes it
    # from the config and the cut's memory, and the plan never recorded it. The film's length
    # stays the renderer's own layout either way.
    extras = dict(title_extras or {})
    if policy.get("memory_type") == "trip" and extras.get("map_tiles"):
        extras.setdefault("trip_locations", _trip_pins(clips, extras) or None)
    clips = [replace(clip, duration=clip.duration * squeeze) for clip in clips]
    clips, shown_by = with_groups(clips, effects) if effects else (clips, {})
    # The film runs past its cut for its groups: nothing is shortened a second time.
    held = max(timeline.content_budget, seconds_on_screen(clips, slots) if effects else 0.0)
    timeline = replace(timeline, content_budget=held)
    positions, film = preview_timeline(
        clips,
        timeline,
        TitleScreenSettings(**options, **extras, memory_type=policy.get("memory_type")),
        policy.get("transition", "none"),
        float(policy.get("transition_duration") or 0.0),
        slots,
    )
    positions |= {key: positions[first] for key, first in shown_by.items()}
    return squeeze, positions, film


def _granted_seconds(projection: Mapping[str, Any] | None, row: Mapping[str, Any]) -> float:
    seconds = _interval_seconds(projection, str(row.get("asset_id", "")))
    return float(row.get("seconds") or 0.0) if seconds is None else seconds


# A shot's shared screen, and where a film with a length has it: its start and its seconds.
_OnFilm = tuple[tuple[str, ...], tuple[float, float] | None]


def _on_one_screen(shot: _OnFilm, before: _OnFilm) -> bool:
    """Whether a shot plays with the one before it: in one slot, or as shots of one group."""
    (slot, place), (slot_before, place_before) = shot, before
    return (len(slot) > 1 and slot == slot_before) or (place is not None and place == place_before)


def _episode_titles(story: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(episode.get("episode") or episode.get("key") or ""): str(episode.get("title") or "")
        for episode in story.get("episodes") or ()
    }


def playback_rows(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Use the order bound to the render, including its opening and closing screens.

    An older plan without a binding or a revision that adds pictures still needs
    its rows placed on the camera clock.
    """
    rows = list(plan.get("carriers") or ())
    binding = plan.get("render_timing")
    if isinstance(binding, dict) and binding.get("source_ids") == [r.get("asset_id") for r in rows]:
        return rows
    return sorted(rows, key=lambda row: str(row.get("taken") or ""))


def storyboard_from_plan(
    plan: Mapping[str, Any],
    projection: Mapping[str, Any] | None,
    *,
    title_extras: Mapping[str, Any] | None = None,
    effects: DynamicPlan | None = None,
) -> Storyboard:
    """Every carrier in play order, timed and placed the way the renderer will play it.

    `title_extras` are the title settings a render adds from the config and the cut's memory
    (the maps, the home base); without them the film is laid out with plain cards.
    `effects` is the plan of its groups, which take time of their own.
    """
    story = plan.get("story") or {}
    titles = _episode_titles(story)
    rows = playback_rows(plan)
    granted = [_granted_seconds(projection, row) for row in rows]
    squeeze, positions, film_seconds = _film_timing(plan, rows, granted, title_extras, effects)
    start = 0.0
    shots: list[Shot] = []
    previous_day = previous_month = ""
    previous: _OnFilm = ((), None)
    for row, seconds in zip(rows, granted, strict=True):
        taken = str(row.get("taken") or "")
        day, month = taken[:10], _month(taken)
        key = str(row.get("story_episode") or "")
        title = titles.get(key, key)
        slot = tuple(row.get("slot") or ())
        held = round(seconds * squeeze, 2)
        place = positions.get(str(row["asset_id"]))
        start, held = place or (start, held)
        shots.append(
            Shot(
                asset_id=str(row.get("asset_id", "")),
                taken=taken,
                day=day,
                story_key=key,
                story_title=title,
                moment=str(row.get("depicted_moment") or ""),
                seconds=round(held, 2),
                start=round(start, 2),
                motion=str(row.get("kind", "")) in MOTION_KINDS,
                new_day=day != previous_day,
                chapter=month if month != previous_month else "",
                reason=carrier_reason(row, title),
                note=str(row.get("live_note") or ""),
                beside=_on_one_screen((slot, place), previous),
                shared_with=tuple(str(key) for key in slot if key != row.get("asset_id")),
            )
        )
        start += held
        previous_day, previous_month, previous = day, month, (slot, place)
    return Storyboard(
        thesis=str(story.get("thesis") or ""),
        shots=tuple(shots),
        film_seconds=film_seconds,
        content_budget_seconds=_content_budget(plan, _recorded_timeline(plan)),
    )


def read_storyboard(
    attempt_dir: Path, *, title_extras: Mapping[str, Any] | None = None
) -> Storyboard | None:
    """The storyboard for a finished attempt, or None when it left no plan behind."""
    plan_path = Path(attempt_dir) / PLAN_FILE
    if not plan_path.is_file():
        return None
    board = storyboard_from_plan(
        json.loads(plan_path.read_text()),
        _read_projection(attempt_dir),
        title_extras=title_extras,
        effects=effects_in_cut(Path(attempt_dir)),
    )
    shown_with = {key: len(g.extra) for g in groups_in_cut(Path(attempt_dir)) for key in g.shots}
    if not shown_with:
        return board
    return replace(
        board,
        shots=tuple(replace(s, together=shown_with.get(s.asset_id, 0)) for s in board.shots),
    )


def _read_projection(attempt_dir: Path) -> dict[str, Any] | None:
    path = Path(attempt_dir) / PROJECTION_FILE
    return json.loads(path.read_text()) if path.is_file() else None


def moment_alternatives(attempt_dir: Path) -> dict[str, list[str]]:
    """Each carrier's other pictures of its moment, as the planner kept them for a later swap."""
    path = Path(attempt_dir) / PLAN_FILE
    if not path.is_file():
        return {}
    return {
        str(row.get("asset_id")): [str(asset) for asset in row.get("moment_alternatives") or ()]
        for row in json.loads(path.read_text()).get("carriers") or ()
    }


def source_intervals(attempt_dir: Path) -> dict[str, tuple[float, float]]:
    """The stretch of each source the render plays, in the source's own seconds."""
    intervals = (_read_projection(attempt_dir) or {}).get("intervals") or {}
    return {
        str(asset_id): (float(bounds[0]), float(bounds[1]))
        for asset_id, bounds in intervals.items()
        if isinstance(bounds, list | tuple) and len(bounds) == 2
    }


def storyboard_lines(board: Storyboard, *, limit: int | None = None) -> list[str]:
    """The storyboard as terminal lines: timecode, day, kind, length, story, reason.

    One line per shot, a chapter line where the month changes, so the terminal
    reads the cut the way the page shows it. Every shot names its day: a blank one
    read as a shot with no capture date.
    """
    lines: list[str] = []
    shots = board.shots if limit is None else board.shots[:limit]
    for shot in shots:
        if shot.chapter:
            lines.append(f"  {shot.chapter}")
        kind = "video" if shot.motion else "photo"
        story = short_story_title(shot.story_title)
        head = f"  {shot.timecode:>5}  {shot.day}  {kind:5}  {shot.seconds:>4g} s  {story}"
        lines.append(f"{head}: {shot.reason}" if shot.reason else head)
        if shot.note:
            lines.append(f"{'':9}{shot.note}")
        if shot.together:
            lines.append(f"{'':9}Shown with {shot.together} other pictures")
    return lines
