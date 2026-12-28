"""Who walks through a video: read from the file by byte range, once, and kept."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import numpy as np
import pytest

from immich_memories.analysis.clips.walk_readings import WalkedVideo, WalkReadings, second_of
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset
from tests.walking_figures import FindsTheFigure, save_video, walk_past

BRICK = (170, 120, 90)
TAKEN = datetime(2030, 6, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def videos(tmp_path_factory):
    folder = tmp_path_factory.mktemp("videos")
    walk = walk_past(10, BRICK)
    still = walk_past(4, BRICK, speed=0.0)
    empty = np.full((60, 480, 270, 3), 120, np.uint8)
    return {
        "walk": save_video(folder / "walk.mp4", walk).read_bytes(),
        "standing": save_video(folder / "standing.mp4", still).read_bytes(),
        "empty": save_video(folder / "empty.mp4", empty).read_bytes(),
        "damaged": b"no video at all",
    }


@pytest.fixture
def store():
    return annotation_store()


class _Playback:
    def __init__(self, videos):
        self.videos, self.asked = videos, 0

    def __call__(self, asset_id, start, length):
        self.asked += 1
        data = self.videos[asset_id]
        return data[start : start + length], len(data)


def _video(name="walk", window=(3.0, 7.0), seconds=10.0):
    return WalkedVideo(make_asset(name, file_created_at=TAKEN), window, seconds)


def test_a_long_video_is_read_around_what_the_film_shows_of_it():
    start, end = _video(window=(50.1, 54.0), seconds=90.0).read

    assert start < 50 and end > 54 and end - start == pytest.approx(30)
    # The same moments, whichever piece it is.
    assert start * 7.5 == pytest.approx(round(start * 7.5))
    assert _video(window=(88.0, 90.0), seconds=90.0).read[1] == pytest.approx(90, abs=0.2)


def test_somebody_is_read_through_the_whole_video(videos, store):
    eyes = FindsTheFigure()
    reading = WalkReadings(store, _Playback(videos), lambda: eyes)(_video())

    known = [second_of(reading, n) for n, one in enumerate(reading.walk.seen) if one is not None]
    assert known[0] < 0.2 and known[-1] > 9.7
    assert eyes.looked == len(known)
    box = next(one.box for one in reading.walk.seen if one is not None)
    assert box[1] == pytest.approx(0.35, abs=0.01) and box[3] == pytest.approx(0.8, abs=0.02)
    assert box[0] < 0.5 < box[2]


def test_how_the_ground_goes_by_under_them_is_read(videos, store):
    """The camera goes along: they stay in the middle of the picture, and the wall passes."""
    reading = WalkReadings(store, _Playback(videos), FindsTheFigure)(_video())

    # 0.66 widths a second, for somebody who is 207 rows high on a picture 270 wide.
    for passing in (reading.ground.until(5.0), reading.ground.since(5.0)):
        assert passing == pytest.approx([-0.66 * 270 / 207, 0], abs=0.05)
    # From one piece of the video to the next nothing is missing.
    assert np.isfinite(reading.ground.steps[10:-10]).all()


def test_where_the_scene_stands_still_nobody_is_looked_for(videos, store):
    """The models take nearly all of the time, and there is no movement to carry on."""
    eyes = FindsTheFigure()

    reading = WalkReadings(store, _Playback(videos), lambda: eyes)(_video("standing"))

    assert not eyes.looked and not any(reading.walk.seen)


def test_what_was_read_is_kept_for_the_next_film(videos, store):
    first = WalkReadings(store, _Playback(videos), FindsTheFigure)
    reading = first(_video())
    first.flush()
    playback, eyes = _Playback(videos), FindsTheFigure()
    second = WalkReadings(store, playback, lambda: eyes)

    again = second(_video())

    assert (playback.asked, eyes.looked) == (0, 0)
    assert np.array_equal(again.ground.steps, reading.ground.steps, equal_nan=True)
    for one, other in zip(reading.walk.seen, again.walk.seen, strict=True):
        assert (one is None) == (other is None)
        assert one is None or (np.allclose(one.box, other.box, atol=1e-4))
        assert one is None or (one.step == other.step).all()


def test_another_piece_of_the_video_needs_no_second_look(videos, store):
    first = WalkReadings(store, _Playback(videos), FindsTheFigure)
    first(_video())
    first.flush()
    playback = _Playback(videos)

    WalkReadings(store, playback, FindsTheFigure)(_video(window=(2.1, 6.3)))

    assert not playback.asked


def test_a_video_with_nobody_on_it_has_no_walk(videos, store):
    walks = WalkReadings(store, _Playback(videos), FindsTheFigure)

    reading = walks(_video("empty", (0.0, 2.0), 2.0))

    assert not any(reading.walk.seen) and reading.ground.until(1.0) is None


def test_a_damaged_video_is_left_as_it_was_and_said_once(videos, store, caplog):
    walks = WalkReadings(store, _Playback(videos), FindsTheFigure)

    with caplog.at_level(logging.WARNING):
        assert walks(_video("damaged")) is None and walks(_video("damaged")) is None
        walks.flush()

    assert [record.message[:34] for record in caplog.records] == [
        "1 video(s) could not be read for s"
    ]


def test_without_the_models_no_video_is_opened(videos, store):
    playback = _Playback(videos)

    assert WalkReadings(store, playback, lambda: None)(_video()) is None
    assert playback.asked == 0
