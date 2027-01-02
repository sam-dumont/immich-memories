"""The moment a song is shaped to is the second the film really lays it out at (#3136)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    TitleScreenSettings,
    transition_type,
)
from immich_memories.processing.assembly_engine import decide_transitions
from immich_memories.processing.beat_cuts import join_frames
from immich_memories.processing.join_policy import fit_joins
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.processing.timeline_preview import film_sequence, preview_layout

FPS = 30
FADE = 0.5


def _clips(count: int = 12) -> list[AssemblyClip]:
    return [
        AssemblyClip(
            Path(),
            4.0,
            asset_id=f"a{i}",
            is_photo=True,
            date=f"2001-{1 + i // 4:02d}-10",
            latitude=10.0,
            longitude=10.0,
        )
        for i in range(count)
    ]


def _plan(clips, *, divider: float = 2.0) -> TimelinePlan:
    return TimelinePlan(
        target_duration=60.0,
        title_budget=12.0,
        title_duration=3.5,
        ending_duration=4.0,
        content_budget=sum(clip.duration for clip in clips),
        divider_policy="all",
        max_dividers=12,
        divider_duration=divider,
        divider_month_keys=None,
    )


def _assembled_joins(clips, titles: TitleScreenSettings) -> dict[str, float]:
    """Each shot's join as the beat pass reads it off the sequence assembly composes."""
    sequence = film_sequence(clips, titles)
    kinds = fit_joins(
        decide_transitions(sequence, transition_type("crossfade"), FADE),
        [clip.duration for clip in sequence],
        FADE,
    )
    frames = [int(clip.duration * FPS) for clip in sequence]
    joins = join_frames(frames, kinds, int(FADE * FPS))
    return {
        clip.asset_id: joins[i - 1] / FPS
        for i, clip in enumerate(sequence)
        if i and not clip.is_title_screen
    }


@pytest.mark.parametrize(
    "titles",
    [
        TitleScreenSettings(divider_mode="none", show_month_dividers=False),
        TitleScreenSettings(divider_mode="month", show_month_dividers=True),
        TitleScreenSettings(
            memory_type="trip",
            trip_locations=[(48.0, 2.0)],
            trip_location_names=["Somewhere"],
            trip_title_text="A trip",
            home_lat=50.0,
            home_lon=4.0,
            map_move=MapMoveTiming(min_seconds=6.0, max_seconds=8.0),
        ),
    ],
    ids=["plain", "month-cards", "trip-map"],
)
def test_the_planned_join_is_where_assembly_puts_it(titles: TitleScreenSettings) -> None:
    clips = _clips()
    plan = _plan(clips)
    titles = replace(
        titles,
        title_duration=plan.title_duration,
        ending_duration=plan.ending_duration,
        month_divider_duration=plan.divider_duration,
        max_dividers=plan.max_dividers,
    )
    layout = preview_layout(clips, plan, titles, "crossfade", FADE)
    for asset_id, second in _assembled_joins(clips, titles).items():
        assert layout.joins[asset_id] == pytest.approx(second, abs=1.5 / FPS), asset_id
    assert layout.ending == plan.ending_duration
    assert layout.opening >= plan.title_duration


def test_two_shots_that_share_a_slot_take_its_time_once() -> None:
    clips = _clips()
    plan = _plan(clips)
    titles = TitleScreenSettings(divider_mode="none", show_month_dividers=False)
    alone = preview_layout(clips, plan, titles, "crossfade", FADE)
    paired = preview_layout(clips, plan, titles, "crossfade", FADE, [["a2", "a3"]])
    assert paired.joins["a2"] == paired.joins["a3"]
    assert paired.joins["a8"] < alone.joins["a8"]


def test_the_month_card_starts_halfway_through_its_fade() -> None:
    clips = _clips(8)
    titles = TitleScreenSettings(divider_mode="month", show_month_dividers=True)

    layout = preview_layout(clips, _plan(clips), titles, "crossfade", FADE)

    # A 3.5 s title, four shots (the title borrows 0.5 s), three fades and half a fade.
    assert layout.cards == {"a4": 17.25}
