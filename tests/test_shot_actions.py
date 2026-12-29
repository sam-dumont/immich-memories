"""The action in the part of a clip a film shows: read by byte range, measured once."""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.analysis.clips.shot_actions import ShotActions, ShotPart
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.immich import ImmichAPIError
from immich_memories.photos.face_detector import FaceDetector
from immich_memories.processing.playback_keyframes import PlaybackIndex
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset

_PEOPLE = Path(__file__).parent / "e2e/fixtures/library/cast-0708-alex-and-mo-pulling-faces.jpg"
_RATE, _HIGH = 30, 96


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> bytes:
    """20 seconds of somebody who stands there, but runs from second 10 to second 13."""
    picture = cv2.imread(str(_PEOPLE))
    face = FaceDetector(0.6).faces(picture)[0]
    high = face.bottom - face.top
    top, left = max(0, int(face.top - high * 0.4)), max(0, int(face.left - high * 0.3))
    head = picture[top : int(face.bottom + high * 0.3), left : int(face.right + high * 0.3)]
    head = cv2.resize(head, None, fx=_HIGH / high, fy=_HIGH / high, interpolation=cv2.INTER_AREA)
    noise = np.random.default_rng(3).integers(60, 200, (12, 22, 3), np.uint8)
    view = cv2.resize(noise, (854, 480), interpolation=cv2.INTER_CUBIC)
    frames = []
    for number in range(20 * _RATE):
        x = int(20 + 2.4 * _HIGH * min(max(number / _RATE - 10, 0), 3))
        frame = view.copy()
        frame[150 : 150 + head.shape[0], x : x + head.shape[1]] = head
        frames.append(frame.tobytes())
    path = tmp_path_factory.mktemp("clip") / "runner.mp4"
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "854x480"]
        + ["-r", str(_RATE), "-i", "-", "-pix_fmt", "yuv420p", "-g", "30", str(path)],
        input=b"".join(frames),
        check=True,
    )
    return path.read_bytes()


def _actions(clips, store=None, reads=None):
    def read(asset_id, start, length):
        if reads is not None:
            reads.append(length)
        data = clips[asset_id]
        return data[start : start + length], len(data)

    # WHY: Immich's playback range endpoint is the boundary replaced; the index, the fetched
    # samples, their decode, the detector and the measurement run for real.
    return ShotActions(store or annotation_store(), read)


def test_an_action_is_found_in_the_seconds_of_the_clip(clip):
    action = _actions({"v": clip})(ShotPart(make_asset("v"), 8.0, 15.0))

    assert action is not None
    assert action.begins == pytest.approx(10.0, abs=0.6)
    assert 10.5 < action.peaks < 13.5


def test_it_reads_the_part_shown_only_and_the_next_film_reads_nothing(clip):
    store, reads, part = annotation_store(), [], ShotPart(make_asset("v"), 9.0, 15.0)

    first = _actions({"v": clip}, store, reads)
    measured = first(part)
    first.flush()

    assert measured is not None
    assert sum(reads) < 0.6 * len(clip)
    asked = len(reads)
    assert _actions({"v": clip}, store, reads)(part) == measured
    assert len(reads) == asked


def test_a_part_without_an_action_is_remembered_too(clip):
    store, reads, part = annotation_store(), [], ShotPart(make_asset("v"), 1.0, 6.0)

    first = _actions({"v": clip}, store, reads)
    assert first(part) is None
    first.flush()
    asked = len(reads)

    assert _actions({"v": clip}, store, reads)(part) is None
    assert len(reads) == asked


@pytest.mark.parametrize("broken", [b"no video at all", b""])
def test_clips_that_cannot_be_read_have_no_action_and_are_named_in_one_line(broken, caplog):
    actions = _actions({"v": broken, "w": broken})

    assert [actions(ShotPart(make_asset(name), 0.0, 4.0)) for name in "vw"] == [None, None]
    actions.flush()

    [line] = [record.message for record in caplog.records if record.levelname == "WARNING"]
    assert line.startswith("2 clip(s) could not be read")


@pytest.mark.parametrize(
    "error", [OSError("gone"), ImmichAPIError("gone"), AccountReadFailed("gone")]
)
def test_a_clip_immich_does_not_hand_over_has_no_action(error):
    def read(_asset_id, _start, _length):
        raise error

    part = ShotPart(make_asset("v"), 0.0, 4.0)
    assert ShotActions(annotation_store(), read)(part) is None


def test_without_the_detector_nothing_is_fetched_and_it_says_so_once(monkeypatch, caplog):
    def _missing(*_args):
        raise FileNotFoundError("The face detector's model is missing")

    # WHY: an install whose OpenCV can't open the model.
    monkeypatch.setattr("immich_memories.photos.face_detector.FaceDetector", _missing)
    reads = []
    actions = _actions({}, reads=reads)

    assert [actions(ShotPart(make_asset(name), 0.0, 4.0)) for name in "vw"] == [None, None]
    assert not reads
    assert [r.message for r in caplog.records if r.levelname == "WARNING"] == [
        "Faces can't be found on this machine: no video changes speed"
    ]


def test_a_store_that_cannot_be_read_costs_the_saved_actions_only(clip, caplog):
    store = annotation_store()
    with store.engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE motion_residuals")
    actions = _actions({"v": clip}, store)

    assert actions(ShotPart(make_asset("v"), 8.0, 15.0)) is not None
    actions.flush()

    assert [r.message for r in caplog.records if "was not saved" in r.message]


@pytest.mark.parametrize(("size", "read"), [("854x480", (240, 426)), ("480x854", (426, 240))])
def test_an_upright_clip_is_read_as_large_as_a_wide_one(tmp_path, size, read):
    path = tmp_path / "clip.mp4"
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s={size}:d=2:r=10"]
        + ["-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    data = path.read_bytes()
    index = PlaybackIndex(lambda start, length: (data[start : start + length], len(data)))

    pictures = index.pictures(0, 1, rate=5, width=426, workdir=tmp_path / "work", longest=True)

    assert pictures.shape == (5, *read, 3)
