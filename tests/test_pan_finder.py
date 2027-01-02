"""A real pan in both videos can carry the film across the cut."""

from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.clips.shot_actions import ShotActions, ShotPart
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.found_joins import found_joins
from immich_memories.analysis.dynamic.looks import ShotLook
from immich_memories.analysis.dynamic.pan_finder import pans_on
from immich_memories.analysis.dynamic.shared_joins import CUTS_A_JOIN, shared_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.walk_finder import MovingVideo
from immich_memories.processing.drawn_joins import WHIP, DrawnJoin, played_join
from immich_memories.processing.join_canvas import Canvas
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset
from tests.panning_video import pan_video

FILM = FilmContext(Path(), "album", ())


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pans")
    moves = ("left", "right", "still", "square", "shake", "slow", "diagonal")
    return {
        move: pan_video(folder / f"{move}.mp4", move, seconds=4, trim=1).read_bytes()
        for move in moves
    }


def _cut(clips, one="left", other="left", *, reads=None):
    files = {"first": clips[one], "next": clips[other]}
    videos = {key: MovingVideo(make_asset(key), (1.0, 3.0), 4.0) for key in files}
    shots = (CutShot("start", 2), *(CutShot(key, 2, moving=True) for key in files))

    # WHY: a local playback range endpoint. Read and decode the two windows for real.
    def read(key, start, length):
        if reads is not None:
            reads.append(key)
        return files[key][start : start + length], len(files[key])

    actions = ShotActions(annotation_store(), read)
    return SettledCut(shots, 7.5, video=videos.get, camera_shifts=actions.camera_shifts), actions


@pytest.mark.parametrize(("move", "side"), [("left", -1), ("right", 1)])
def test_the_picture_keeps_moving_the_same_way_through_the_whip(clips, move, side):
    cut, _ = _cut(clips, move, move)
    [unit] = DynamicStep(9, (found_joins(FILM),)).plan(cut).units
    assert unit.effect == WHIP and unit.chosen == ("first", "next")
    assert unit.options["side"] == side and unit.options["slant"] == 0
    assert "seed" in unit.options

    # Panning left carries the outgoing picture to the right.
    join = played_join(DrawnJoin(unit.effect, "next", unit.options), Canvas(160, 90, 30))
    before = np.zeros((90, 160, 3), np.uint8)
    before[:, 75:85] = 255
    frame = join.draw(before, np.zeros_like(before), join.before - 2, np.empty_like(before))
    stripe = np.flatnonzero(frame[45, :, 0] > 30).mean()
    assert (stripe - 80) * side < -4


@pytest.mark.parametrize("other", ["right", "still", "square", "shake", "slow", "diagonal"])
def test_every_step_in_both_videos_must_pan_sideways_the_same_way(clips, other):
    cut, _ = _cut(clips, other=other)
    assert not list(pans_on(FILM)(cut))


def test_an_unreadable_pan_leaves_the_join_plain(clips, caplog):
    cut, actions = _cut(clips | {"broken": b"no video"}, other="broken")
    assert not list(pans_on(FILM)(cut))
    actions.flush()
    assert "could not be read for movement" in caplog.text


def test_a_short_window_never_borrows_a_pan_from_outside_the_cut(clips):
    reads = []
    cut, _ = _cut(clips, reads=reads)
    videos = {"first": replace(cut.video("first"), window=(2.7, 3.0)), "next": cut.video("next")}
    assert not list(pans_on(FILM)(replace(cut, video=videos.get)))
    assert not reads


def test_a_partial_decode_is_not_evidence_of_a_full_pan(clips):
    cut, actions = _cut(clips)
    part = ShotPart(cut.video("first").asset, 3.7, 4.2)
    assert actions.camera_shifts(part) == []


@pytest.mark.parametrize("live", [True, False], ids=["Live Photo", "photo"])
@pytest.mark.parametrize("index", [1, 2])
def test_a_photo_on_either_side_has_no_pan(clips, live, index):
    reads = []
    cut, _ = _cut(clips, reads=reads)
    shots = list(cut.shots)
    shot = shots[index] = replace(shots[index], moving=live, can_stand=live)
    videos = {s.asset_id: cut.video(s.asset_id) for s in shots if s != shot}
    assert not list(pans_on(FILM)(replace(cut, shots=tuple(shots), video=videos.get)))
    assert not reads


def test_the_bank_remembers_the_pan_only_in_the_part_shown(clips):
    reads = []
    cut, actions = _cut(clips, reads=reads)
    finder = pans_on(FILM)
    [join] = finder(cut)
    actions.flush()
    assert set(reads) == {"first", "next"}
    reads.clear()
    again, _ = _cut(clips, reads=reads)
    again = replace(again, video=cut.video)
    assert list(finder(again)) == [join] and not reads
    videos = {key: replace(cut.video(key), window=(0.0, 4.0)) for key in ("first", "next")}
    assert not list(finder(replace(again, video=videos.get)))
    assert reads


def test_a_real_pan_and_the_other_swings_are_at_least_seven_cuts_apart(clips):
    cut, _ = _cut(clips)
    more = tuple(CutShot(f"clip-{n}", 2, moving=True) for n in range(28))
    shots = (*more[:5], *cut.shots, *more[5:])
    cut = replace(cut, shots=shots, look=lambda _: ShotLook(16 / 9, lively=True))
    order = [shot.asset_id for shot in shots]
    for seed in range(10):
        units = DynamicStep(seed, (found_joins(FILM), shared_joins(FILM))).plan(cut).units
        assert len({unit.key for unit in units}) == len(units)
        swings = [unit for unit in units if unit.effect == WHIP]
        assert len(swings) >= 2
        assert [unit.key for unit in swings if not unit.options["slant"]] == ["first"]
        places = [order.index(unit.key) for unit in swings]
        assert all(b - a >= CUTS_A_JOIN for a, b in pairwise(places)), places
