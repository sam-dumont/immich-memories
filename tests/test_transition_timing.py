"""A saved cut has reproducible transitions on every assembly path, read from its shots."""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from immich_memories.config.models.render import DefaultsConfig
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
    transition_type,
)
from immich_memories.processing.assembly_engine import AssemblyEngine
from immich_memories.processing.clip_encoder import ClipEncoder
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.title_inserter import TitleInserter

# A beach and a town 30 km apart.
BEACH = (43.5300, 7.0300)
BEACH_STEPS_AWAY = (43.5310, 7.0310)
TOWN = (43.7000, 7.2600)


def assembly(mode):
    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(), transition=mode)
    prober = FFmpegProber(settings)
    return AssemblyEngine(settings, prober, ClipEncoder(settings, prober)), TitleInserter(
        settings, prober
    )


def shot(name, taken, place=None, **extra):
    lat, lon = place if place else (None, None)
    return AssemblyClip(
        path=Path(f"/one/{name}.mp4"),
        duration=4,
        asset_id=name,
        captured_at=taken,
        latitude=lat,
        longitude=lon,
        **extra,
    )


def card(name, **extra):
    return AssemblyClip(
        path=Path(f"/one/{name}.mp4"), duration=2, asset_id=name, is_title_screen=True, **extra
    )


def film():
    """A title, two days at the sea with a month divider, and the ending."""
    return [
        card("title_screen", outgoing_transition="cut"),
        shot("a", "2025-07-01T10:00:00+02:00", BEACH),
        shot("b", "2025-07-01T10:04:00+02:00", BEACH_STEPS_AWAY),  # same moment
        shot("c", "2025-07-01T10:30:00+02:00", BEACH),  # same place, 26 min later
        shot("d", "2025-07-01T10:33:00+02:00", TOWN),  # 3 min later, 30 km away
        shot("e", "2025-07-02T09:00:00+02:00", TOWN),  # the next day
        card("month_divider_08"),
        shot("f", "2025-08-03T18:00:00+02:00"),
        shot("g", "2025-08-03T18:05:00+02:00", outgoing_transition="cut"),
        card("ending_screen"),
    ]


SMART_JOINS = ["cut", "cut", "fade", "fade", "long_fade", "dip", "dip", "cut", "cut"]


def test_smart_joins_read_the_moment_the_place_the_day_and_the_cards(monkeypatch):
    # WHY: make accidental dependence on process-global randomness fail directly.
    monkeypatch.setattr("random.random", lambda: pytest.fail("unseeded transition choice"))
    engine, titles = assembly(TransitionType.SMART)

    assert engine.get_transition_types(film()) == SMART_JOINS
    # Same cut, rendered again from other files: the same joins, on every path.
    again = [replace(clip, path=Path(f"/two/{clip.asset_id}.mp4")) for clip in film()]
    assert titles._decide_transitions_for_final_clips(again) == SMART_JOINS


def test_a_shot_with_no_capture_time_fades_and_a_photo_date_still_counts():
    engine, _ = assembly(TransitionType.SMART)
    timeless = [shot("a", None), shot("b", None)]
    assert engine.get_transition_types(timeless) == ["fade"]
    # A photo clip banked before capture times were stamped still has its full time.
    photos = [
        AssemblyClip(Path("/p/1.mp4"), 4, date="2025-07-01T10:00:00+02:00", is_photo=True),
        AssemblyClip(Path("/p/2.mp4"), 4, date="2025-07-01T10:02:00+02:00", is_photo=True),
    ]
    assert engine.get_transition_types(photos) == ["cut"]


def test_a_card_that_is_not_a_chapter_fades():
    engine, _ = assembly(TransitionType.SMART)
    sequence = [card("title_screen"), shot("a", "2025-07-01T10:00:00+02:00"), card("ending")]
    assert engine.get_transition_types(sequence) == ["fade", "fade"]


def test_a_chapter_card_fades_into_a_shared_slot_and_still_dips_into_a_single_shot():
    """A shared slot (#2468) opens on its own colour wash: a dip would hold the screen on
    the fade colour before it, so a card fades into it. Every other card join keeps its
    dip."""
    engine, titles = assembly(TransitionType.SMART)
    single = shot("a", "2025-07-01T10:00:00+02:00", BEACH)
    slot = replace(
        shot("b", "2025-07-01T10:04:00+02:00", BEACH),
        cells=(single, shot("c", "2025-07-01T10:05:00+02:00", BEACH)),
    )
    for chapter in ("location_sceaux", "month_divider_08", "year_divider_2025"):
        into_slot = [card(chapter), slot, card("ending_screen")]
        into_shot = [card(chapter), single, card("ending_screen")]
        assert engine.get_transition_types(into_slot) == ["fade", "fade"]
        assert titles._decide_transitions_for_final_clips(into_slot) == ["fade", "fade"]
        assert engine.get_transition_types(into_shot) == ["dip", "fade"]
    # Out of a slot into a chapter card, the dip stays.
    assert engine.get_transition_types([slot, card("location_town")]) == ["dip"]


@pytest.mark.parametrize(
    "mode, expected",
    [
        (TransitionType.CUT, "cut"),
        (transition_type("none"), "cut"),
        (TransitionType.CROSSFADE, "fade"),
        (TransitionType.DIP, "dip"),
    ],
)
def test_composed_titles_respect_the_requested_transition_mode(mode, expected):
    engine, titles = assembly(mode)
    content = film()[1:4]
    content[0].is_title_screen = True
    assert engine.get_transition_types(content) == [expected, expected]
    assert titles._decide_transitions_for_final_clips(content) == [expected, expected]


def test_zero_duration_does_not_turn_into_a_half_second_fade():
    engine, titles = assembly(TransitionType.SMART)
    engine.settings.transition_duration = 0
    assert engine.get_transition_types(film()) == ["cut"] * 9
    assert titles._decide_transitions_for_final_clips(film()) == ["cut"] * 9


def test_a_join_too_long_for_its_clips_steps_down_to_what_fits():
    engine, _ = assembly(TransitionType.SMART)
    # A long fade takes 1 s from each side at 0.5 s; the first pair gives 0.6 s.
    fitted = engine._validate_fade_transitions(
        ["long_fade", "long_fade", "dip", "fade"], [1.2, 2.5, 2.5, 1.0, 0.8], 0.5
    )
    assert fitted == ["fade", "long_fade", "dip", "cut"]


def test_none_still_loads_as_cut_and_says_what_to_use(caplog):
    with caplog.at_level(logging.WARNING):
        defaults = DefaultsConfig(transition="none")
    assert defaults.transition == "cut"
    assert "use 'cut'" in caplog.text
    assert DefaultsConfig(transition="dip").transition == "dip"
    assert DefaultsConfig().transition == "smart"
