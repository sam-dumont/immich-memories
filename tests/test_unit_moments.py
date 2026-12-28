"""A unit's joins and the moments inside it land on the song's real beats, whatever its tempo."""

from __future__ import annotations

import random
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.beat_cuts import on_the_beat
from immich_memories.processing.beat_layout import drawn_in_full, lengths_on_the_beat
from immich_memories.processing.timeline_preview import film_sequence
from immich_memories.processing.unit_moments import UnitMoments

FPS = 30


def beats_of(period: float, start: float = 0.2) -> tuple[float, ...]:
    return tuple(start + n * period for n in range(int(80 / period)))


class Redraw:
    """Draws anything at the length asked for, and remembers what it was asked."""

    def __init__(self) -> None:
        self.asked: list[AssemblyClip] = []

    def can(self, clip):
        return True

    def get_ready(self, clips):
        assert not self.asked

    def __call__(self, clip):
        self.asked.append(clip)
        return replace(clip, path=Path("redrawn.mp4"))


class NeverDraws(Redraw):
    def __call__(self, clip):
        return None


@pytest.mark.parametrize("period", [0.5, 0.72])
@pytest.mark.parametrize("transition", [TransitionType.CUT, TransitionType.CROSSFADE])
def test_borders_and_inner_entries_land_on_the_beat_at_two_tempos(period, transition):
    beats = beats_of(period)
    # Ten planned beats of 0.6 s, the pictures coming in on 0, 2, 4 and 6, all leaving on 9.
    moments = UnitMoments(10, (0, 2, 4, 6, 9), least_seconds=4.8).spread(6.0)
    photos = [AssemblyClip(Path(f"{n}.mp4"), 4.1, asset_id=f"p{n}", is_photo=True) for n in "abcd"]
    wall = AssemblyClip(Path("wall.mp4"), 6.0, asset_id="w", is_photo=True, moments=moments)
    units = Redraw()
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28),
        transition=transition,
        transition_duration=0.4,
        beat_times=beats,
        beat_period=period,
        still_lengths=Redraw(),
        unit_lengths=units,
    )

    timed = lengths_on_the_beat([*photos[:2], wall, *photos[2:]], settings, FPS)

    [drawn] = units.asked
    assert timed[2].path == Path("redrawn.mp4")
    assert timed[2].moments == drawn.moments
    assert drawn.duration >= 4.8
    fade = 0.4 if transition is TransitionType.CROSSFADE else 0.0
    start = sum(int(clip.duration * FPS) / FPS - fade for clip in timed[:2])
    end = start + int(drawn.duration * FPS) / FPS

    def off(time: float) -> float:
        return min(abs(time - beat) for beat in beats)

    assert off(start + fade / 2) <= 1.01 / FPS
    assert off(end - fade / 2) <= 1.01 / FPS
    inside = [start + at for at in drawn.moments.at]
    assert all(off(time) < 1e-3 for time in inside[1:])
    assert inside == sorted(set(inside))


def test_entries_closer_than_the_beat_go_on_halves_and_quarters():
    moments = UnitMoments(4, (0, 0.5, 1, 1.5))

    on_beat = moments.on_beats(10.0, 2.0, (10.0, 12.0), beats_of(0.5, start=0.0))

    assert on_beat.at == pytest.approx((0, 0.25, 0.5, 0.75))


def _on_whole_seconds(beats, offsets, length):
    """The moments of a unit this many beats long, with a beat every second from its start."""
    return (
        UnitMoments(beats, offsets)
        .on_beats(0.0, length, (0.0, length), beats_of(1.0, start=0.0))
        .at
    )


def test_moments_a_beat_apart_stay_on_whole_beats_in_a_shorter_unit():
    # 7 and 8 become 5.67 and 6.48: both nearest to 6, with room for each on a beat of its own.
    at = _on_whole_seconds(19.75, (0, 7, 7, 8, 8, 13.5), 16)

    assert at == (0, 6, 6, 7, 7, 11)


@pytest.mark.parametrize(("length", "leaves"), [(13, 10), (12, 10), (11, 9), (10, 8)])
def test_a_shorter_unit_loses_its_ending_before_what_comes_earlier(length, leaves):
    """A moment that falls between two beats takes the next one: a group a beat shorter than
    planned still shows its picture on the same beat."""
    planned = UnitMoments(13.0, (1.0, 2.0, 3.0, 10.0))
    beats = [0.5 * n for n in range(40)]
    seconds = 0.5 * length
    landed = planned.on_beats(2.0, seconds, (2.0, 2.0 + seconds), beats)
    assert landed.at == pytest.approx([0.5, 1.0, 1.5, 0.5 * leaves])


def test_moments_that_do_not_fit_later_come_earlier():
    assert _on_whole_seconds(8, (0, 6, 7, 8), 5) == (0, 3, 4, 5)


def test_moments_planned_out_of_order_keep_their_own_beats():
    assert _on_whole_seconds(19.75, (8, 0, 7, 13.5), 16) == (7, 0, 6, 11)


@pytest.mark.parametrize("seed", range(400))
def test_moments_a_beat_apart_are_on_beats_of_their_own_whenever_there_are_enough(seed):
    rng = random.Random(seed)
    offsets = [0.0]
    for _ in range(rng.randint(1, 14)):
        offsets.append(offsets[-1] + rng.choice((1, 1, 2, rng.uniform(1, 7))))
    beats = offsets[-1] + rng.choice((0, 1, rng.uniform(0, 6)))
    length = rng.randint(max(1, round(beats * 0.5)), max(1, round(beats * 1.6)))

    at = _on_whole_seconds(beats, tuple(offsets), length)

    assert at[0] == 0
    assert list(at) == sorted(set(at))
    assert at[-1] <= length
    # What stands between two moments, or after the last, keeps its time but for part of a beat.
    planned = [b - a for a, b in pairwise([*(length * n / beats for n in offsets), length])]
    kept = [b - a for a, b in pairwise([*at, length])]
    assert all(now > before - 1 - 1e-6 for now, before in zip(kept, planned, strict=True))
    if sum(max(1, int(before + 1e-6)) for before in planned[:-1]) + int(planned[-1]) <= length:
        assert all(time == int(time) for time in at)


def test_moments_go_on_halves_before_a_picture_loses_its_time_to_stand():
    # Whole beats would leave the last one a single beat before the end instead of four.
    at = _on_whole_seconds(18, (0, *range(1, 12), 12), 12)

    assert at[-1] == 8
    assert {time % 1 for time in at} == {0, 0.5}


def test_a_burst_runs_evenly_through_its_beats():
    offsets = tuple(n * 0.17 for n in range(20))

    on_beat = UnitMoments(4, offsets).on_beats(0.0, 2.0, (0.0, 2.0), beats_of(0.5, start=0.0))

    assert on_beat.at == pytest.approx([offset * 0.5 for offset in offsets])


def test_without_a_beat_the_moments_keep_their_place_in_the_unit():
    moments = UnitMoments(10, (0, 5, 9))

    assert moments.spread(6.0).at == pytest.approx((0, 3.0, 5.4))
    assert moments.spread(6.0).on_beats(3.0, 6.0, (3.0, 9.0), ()).at == pytest.approx((0, 3, 5.4))


@pytest.mark.parametrize(("least", "seconds"), [(5.0, 5.8), (5.9, 6.2)])
@pytest.mark.parametrize("members", [0, 3])
def test_a_unit_moves_its_last_join_but_never_below_what_it_needs(least, seconds, members):
    # Its first join is on the beat at 4 s, its last at 10 s, between beats at 9.8 and 10.2.
    photo = AssemblyClip(Path("a.mp4"), 4.0, asset_id="a", is_photo=True)
    wall = replace(
        photo, duration=6.0, moments=UnitMoments(least_seconds=least), cells=(photo,) * members
    )

    timed = on_the_beat(
        [photo, wall, photo], ["cut", "cut"], FPS, 0, (4.0, 9.8, 10.2), 0.4, lambda _clip: True
    )

    assert int(timed[1].duration * FPS) == round(seconds * FPS)


def test_a_drawn_video_is_drawn_again_when_the_beat_moves_its_join():
    photo = AssemblyClip(Path("a.mp4"), 4.0, asset_id="a", is_photo=True)
    slow = AssemblyClip(
        Path("slow.mp4"), 2.9, asset_id="v", tail_reach=1.0, moments=UnitMoments(least_seconds=2.4)
    )
    units = Redraw()
    settings = _cut_to((4.0, 7.0, 11.0), units)

    timed = lengths_on_the_beat([photo, slow, photo], settings, FPS)

    assert timed[1].duration == pytest.approx(3.0, abs=1.01 / FPS)
    assert timed[1].path == Path("redrawn.mp4")
    assert [clip.duration for clip in units.asked] == [timed[1].duration]


@pytest.mark.parametrize("beats", [(4.0, 7.0, 11.0), (4.0, 6.9, 10.9)])
def test_a_sketch_is_drawn_once_at_its_last_length_whether_the_beat_moves_it_or_not(beats):
    photo = AssemblyClip(Path("a.mp4"), 4.0, asset_id="a", is_photo=True)
    ride = AssemblyClip(Path("sketch.mp4"), 2.9, asset_id="r", moments=UnitMoments(), sketch=True)
    units = Redraw()
    settings = _cut_to(beats, units)

    timed = drawn_in_full(lengths_on_the_beat([photo, ride, photo], settings, FPS), settings)

    assert timed[1].path == Path("redrawn.mp4")
    assert [clip.duration for clip in units.asked] == [timed[1].duration]


def test_a_sketch_that_cannot_be_drawn_stands_still_and_says_so(caplog):
    ride = AssemblyClip(Path("sketch.mp4"), 2.9, asset_id="r", moments=UnitMoments(), sketch=True)
    settings = _cut_to((4.0,), NeverDraws())

    assert drawn_in_full([ride], settings) == [ride]
    assert "route map" in caplog.text and "it stands still" in caplog.text
    assert "sketch.mp4" not in caplog.text


def test_a_drawn_video_grows_no_further_than_its_source_reaches():
    photo = AssemblyClip(Path("a.mp4"), 4.0, asset_id="a", is_photo=True)
    slow = AssemblyClip(
        Path("slow.mp4"), 2.9, asset_id="v", tail_reach=0.05, moments=UnitMoments(least_seconds=2.4)
    )
    units = Redraw()

    timed = lengths_on_the_beat([photo, slow, photo], _cut_to((4.0, 7.0, 11.0), units), FPS)

    assert timed[1].duration <= 2.95 + 1e-6


@pytest.mark.parametrize("titled", [False, True])
def test_a_unit_that_opens_the_film_counts_from_what_the_title_played_of_it(titled):
    beats = beats_of(0.5, start=0.0)
    wall = AssemblyClip(
        Path("w.mp4"),
        5.5,
        asset_id="w",
        is_photo=True,
        moments=UnitMoments(10, (0, 4, 8), least_seconds=4.0).spread(5.5),
    )
    photo = AssemblyClip(Path("a.mp4"), 4.0, asset_id="a", is_photo=True)
    units = Redraw()
    settings = _cut_to(beats, units)
    settings.title_screens = TitleScreenSettings(enabled=titled)

    timed = lengths_on_the_beat([wall, photo], settings, FPS)

    at = timed[0].moments.at
    assert at[0] == 0.0
    # The title plays the unit's first half second, blurred; its clip goes on from there.
    title, first = film_sequence(timed, settings.title_screens)[:2]
    head = timed[0].duration - first.duration if titled else 0.0
    assert head == (0.5 if titled else 0.0)
    starts = title.duration - head if titled else 0.0
    for moment in at[1:]:
        assert min(abs(starts + moment - beat) for beat in beats) <= 1.01 / FPS


def _cut_to(beats, units) -> AssemblySettings:
    return AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28),
        transition=TransitionType.CUT,
        beat_times=beats,
        beat_period=0.5,
        still_lengths=Redraw(),
        unit_lengths=units,
    )
