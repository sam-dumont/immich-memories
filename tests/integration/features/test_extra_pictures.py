"""Groups with extra pictures, from the search beside a real film to its finished file.

The child gets a simple maker and drawer so the test knows exactly when each photo appears. A group is
one photo of the film and one extra picture that comes in over its right half.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    FilmSlice,
    click_track,
    colour_share,
    make_film,
    slice_library,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_GROUPS = """
import subprocess
from dataclasses import replace

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.rules import wall_clock
from immich_memories.analysis.dynamic.units import Need, Picture, Unit
from tests.integration.features.film_slice import COLOURS


class Groups:
    switch = None
    extra_pictures = ()

    def units(self, cut):
        shots, last = cut.shots, None
        starred = {row.asset_id: row.starred for row in cut.material.photos}
        # Give each group a preceding shot. The opening title has a fixed length,
        # so its cut to the first photo cannot move to the beat.
        for at, shot in enumerate(shots[1:], 1):
            # The shots around a group stay, so that it stands beside them. A silent Live Photo could
            # be in a group: here it plays beside one.
            if shot.asset_id not in starred or shot.moving or at - 1 == last:
                continue
            following = shots[at + 1] if at + 1 < len(shots) else None
            ends = following is not None and following.card
            # Past a place card on either side, an extra picture would be from another place.
            fits = [
                row for row in cut.material.extras if row.beside == shot.asset_id
                # The test reads the two photos by colour. The palette repeats after 24 stills.
                and COLOURS.get(row.asset_id) != COLOURS.get(shot.asset_id)
                and not (shot.card and wall_clock(row.taken.isoformat()) < shot.taken_at)
                and not (ends and wall_clock(row.taken.isoformat()) > shot.taken_at)
            ]
            if not fits:
                continue
            last, extra = at, fits[0]
            pictures = (
                Picture(shot.asset_id, enters=0.0, starred=starred[shot.asset_id]),
                Picture(extra.asset_id, "extra", 3.0, extra.taken.isoformat()),
            )
            beside = {"card"} if shot.card or ends else set()
            for near in [*shots[max(0, at - 1) : at], *shots[at + 1 : at + 2]]:
                beside.add("pair" if len(near.slot) > 1 else "video" if near.moving else "photo")
            yield Unit(
                "group", pictures, "halves", needs=(Need(2, 4, 6),),
                options={"beside": sorted(beside)},
            )


def halves(asked, clips, studio):
    # The film's photo comes in its clip, the extra one as a file. That one covers the right half
    # from its own moment on.
    [extra] = asked.unit.extra
    path = studio.directory / f"{asked.unit.key}.mp4"
    layers = (
        f"[0:v]scale=1280:720,fps=25,tpad=stop_mode=clone:stop_duration={asked.seconds}[whole];"
        "[1:v]scale=640:720,fps=25[half];"
        f"[whole][half]overlay=640:0:enable='gte(t,{asked.enters[1]})',format=yuv420p"
    )
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(clips[0].path), "-loop", "1", "-i"]
    command += [str(studio.pictures[extra].path), "-filter_complex", layers]
    subprocess.run([*command, "-t", str(asked.seconds), str(path)], check=True)
    return replace(clips[0], path=path, duration=asked.seconds)


# WHY: the right half must stay empty until the third beat of every group.
step._MAKERS = (lambda _film: Groups(),)
generate_dynamic._DRAWERS = {"halves": halves}
"""


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with slice_library(tmp_path_factory.mktemp("library"), fake_immich) as server:
        yield server


def _assert_every_group_plays(film: FilmSlice) -> None:
    photos = {row["asset_id"] for row in film.cut["carriers"]}
    assert film.plan.units, film.result.explain()
    for unit in film.plan.units:
        [photo], [extra] = unit.chosen, unit.extra
        assert photo in photos and extra not in photos
        assert film.shows(unit), f"{unit.key} isn't in the film: {film.result.explain()}"
        # The extra picture comes in at beat 3 of 6, beside the photo.
        assert film.pictures_at(unit, 2.0) == {photo}
        assert film.pictures_at(unit, 4.0) == {photo, extra}


def test_groups_beside_a_photo_a_pair_and_a_card_play_in_the_film_and_when_it_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    # The short trip can have only wide stills, leaving no pair beside a group.
    trip = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", "--duration", "120")
    film = make_film(
        tmp_path, library, *trip, "--include-photos", effects=_GROUPS, env=outbound_trap.env()
    )

    beside = {near for unit in film.plan.units for near in unit.options["beside"]}
    assert beside >= {"photo", "pair", "card"}, film.plan.units
    _assert_every_group_plays(film)
    _assert_every_group_plays(film.again())


@pytest.mark.parametrize("bpm", [100, 126])
def test_groups_beside_a_video_come_in_on_the_beat_of_the_song(
    tmp_path, library, outbound_trap: OutboundTrap, bpm: int
):
    song = tmp_path / "song.wav"
    beats = click_track(song, bpm)
    # Leave room for both video and groups in the year. A short cut can miss that join.
    year = ("--memory-type", "year_in_review", "--year", "2025", "--duration", "75")
    film = make_film(
        tmp_path, library, *year, "--include-photos",
        effects=_GROUPS, music=song, env=outbound_trap.env(),
    )  # fmt: skip

    assert any("video" in unit.options["beside"] for unit in film.plan.units), film.plan.units
    _assert_every_group_plays(film)
    rows = film.cut["carriers"]
    before, after = next(
        (one["asset_id"], two["asset_id"])
        for one, two in pairwise(rows)
        if one["kind"] == two["kind"] == "still"
    )
    cut = film.around_cut(before, after)
    assert colour_share(cut[0], before) > 0.3 and colour_share(cut[-1], after) > 0.3
    kinds = {row["asset_id"]: row["kind"] for row in rows}
    earlier = {two["asset_id"]: one["asset_id"] for one, two in pairwise(rows)}
    for unit in film.plan.units:
        opens, *comes = film.enters_at(unit)
        # A video plays all that was chosen of it and at most 0.15 s more, so the cut after it can
        # miss the beat. What comes in later in the group never does.
        after_a_video = kinds.get(earlier.get(unit.chosen[0], "")) == "video"
        for at in comes if after_a_video else (opens, *comes):
            # Two frames of the film, which is also how closely it can be read.
            assert min(abs(at - beat) for beat in beats) <= 0.08, (unit.key, at)
