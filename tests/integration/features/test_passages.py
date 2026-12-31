"""Passages between two shots, from a real `generate` to the finished file.

No effect of this version makes one, so the child gets a throwaway maker and drawer: a moving
pattern between two photos, or after the title and before the ending. This library fills its film,
so there is time for 8% more and no more. A passage between two days takes the second of their
long fade too: three of these beats or more, and there is no room for all three places at once.
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    click_track,
    colour_share,
    make_film,
    slice_library,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_PASSAGES = """
import subprocess
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.units import PASSAGE, Need, Unit
from immich_memories.processing.assembly_config import AssemblyClip


class Passages:
    switch = extra_pictures = None

    def units(self, cut):
        shots = cut.shots
        ends = [(shots[-1].asset_id, None)] if not shots[-1].moving else []
        starts = [(None, shots[0].asset_id)] if not (shots[0].card or shots[0].moving) else []
        plain = [
            (one.asset_id, two.asset_id) for one, two in pairwise(shots)
            if not (one.slot or two.slot or one.moving or two.moving or two.card)
        ]
        for number, beside in enumerate(PLACES):
            yield Unit(
                PASSAGE, (), "pattern", needs=(Need(0, 3, 8),), beside=beside,
                options={"hue": 90 * number},
            )


def pattern(asked, clips, studio):
    assert not clips
    path = studio.directory / f"{asked.unit.key}.mp4"
    source = f"testsrc2=size=1280x720:rate=25:duration={asked.seconds}"
    source += f",hue=h={asked.unit.options['hue']}"
    source += ",scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    # It says which colours it has, as the app's own drawings do: a reader guesses otherwise.
    for of in ("colorspace", "color_primaries", "color_trc"):
        command += [f"-{of}", "bt709"]
    subprocess.run([*command, "-color_range", "tv", str(path)], check=True)
    return AssemblyClip(path, asked.seconds)


# WHY: no maker or drawer of this version makes a passage.
step._MAKERS = (lambda _film: Passages(),)
generate_dynamic._DRAWERS = {"pattern": pattern}
"""
_BETWEEN = _PASSAGES.replace("PLACES", "plain[len(plain) // 2 :][:1]")
_AT_THE_ENDS = _PASSAGES.replace("PLACES", "[*starts, *ends]")

YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with slice_library(tmp_path_factory.mktemp("library"), fake_immich) as server:
        yield server


def _middle(film: FilmSlice):
    [unit] = [unit for unit in film.plan.units if None not in unit.beside]
    return unit


def _assert_all_play(film: FilmSlice) -> None:
    assert film.plan.units, film.result.explain()
    for unit in film.plan.units:
        assert film.shows(unit), f"{unit.key} isn't in the film: {film.result.explain()}"


def _assert_it_plays_between_its_photos(film: FilmSlice) -> None:
    _assert_all_play(film)
    unit = _middle(film)
    # It cuts from its one neighbour and into the other: all of it plays, first beat to last.
    assert film.shows(unit, 0.0, unit.beats)
    before, after = unit.beside
    starts = film.starts_at(unit)
    ends = starts + film.seconds_of(unit)
    assert colour_share(film.frame_at(starts - 0.2), before) > 0.3
    assert colour_share(film.frame_at(ends + 0.2), after) > 0.3


def test_a_passage_plays_between_its_two_photos_and_when_the_film_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *YEAR, "--duration", "60",
        effects=_BETWEEN, env=outbound_trap.env(),
    )  # fmt: skip

    _assert_it_plays_between_its_photos(film)
    _assert_it_plays_between_its_photos(film.again())


def test_passages_play_after_the_title_and_before_the_ending(
    tmp_path, library, outbound_trap: OutboundTrap
):
    from tests.integration.features.real_editor import SERVED

    # The pattern maker can only put a passage next to a still at either end.
    clips = (key for key, picture in SERVED.items() if picture.is_video)
    film = make_film(
        tmp_path, library, *YEAR, "--duration", "60",
        *(arg for key in clips for arg in ("--exclude", key)),
        effects=_AT_THE_ENDS, env=outbound_trap.env(),
    )  # fmt: skip

    first, last = (row["asset_id"] for row in (film.cut["carriers"][0], film.cut["carriers"][-1]))
    assert {unit.beside for unit in film.plan.units} == {(None, first), (last, None)}
    _assert_all_play(film)


def test_a_passage_starts_and_ends_on_the_beat_of_the_song(
    tmp_path, library, outbound_trap: OutboundTrap
):
    song = tmp_path / "song.wav"
    beats = np.array(click_track(song, 112))
    film = make_film(
        tmp_path, library, *YEAR, "--duration", "60",
        effects=_BETWEEN, music=song, env=outbound_trap.env(),
    )  # fmt: skip

    _assert_it_plays_between_its_photos(film)
    unit = _middle(film)
    starts = film.starts_at(unit)
    for at in (starts, starts + film.seconds_of(unit)):
        assert np.abs(beats - at).min() < 0.1, f"{at:.2f} s is between two beats"


def test_passages_change_no_shot_of_the_film(tmp_path, library, outbound_trap: OutboundTrap):
    args = (*YEAR, "--duration", "60")
    plain = make_film(tmp_path / "plain", library, *args, env=outbound_trap.env())
    film = make_film(tmp_path / "with", library, *args, effects=_BETWEEN, env=outbound_trap.env())

    shots = [[row["asset_id"] for row in one.cut["carriers"]] for one in (plain, film)]
    assert shots[0] == shots[1]
    assert set(_middle(film).beside) <= COLOURS.keys() & set(shots[0])
    _assert_it_plays_between_its_photos(film)
