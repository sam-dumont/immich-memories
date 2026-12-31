"""What a video shows is read from the video itself, once."""

import shutil
import subprocess

import numpy as np
import pytest

from immich_memories.analysis.clips.clip_facts import WindowFacts
from immich_memories.analysis.clips.clip_moments import ClipMoments
from immich_memories.analysis.clips.video_windows import grow_holds
from immich_memories.analysis.clips.window_placing import place_windows
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


# Large frames in the first seconds, where nothing happens.
RAIN = tuple((n / 2, 9000.0 if n < 8 else 1000.0) for n in range(48))


def _somebody_crosses(path, *, at, seconds=24):
    """A garden seen from a hand that drifts, and a box that crosses it for two seconds."""
    subprocess.run(  # noqa: S603
        [
            "ffmpeg", "-v", "error", "-y",  # noqa: S607
            "-f", "lavfi", "-i", f"mandelbrot=size=960x540:rate=1:end_scale=0.3,trim=end_frame=1,loop=-1:1:0,setpts=N/24/TB,fps=24,trim=duration={seconds}",
            "-f", "lavfi", "-i", f"testsrc=size=120x160:rate=24:duration={seconds}",
            "-filter_complex",
            f"[0]crop=640:360:'80+60*sin(t/3)':'60+30*cos(t/4)'[g];[g][1]overlay=x='(t-{at})*260':y=140:enable='between(t,{at},{at}+2.4)'",
            "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path.read_bytes()


def test_a_film_reads_a_video_once_and_plays_what_happens_in_it(tmp_path):
    data = _somebody_crosses(tmp_path / "garden.mp4", at=15)
    assets, store, reads = {"v": make_asset("v")}, annotation_store(), []

    def read(asset_id, start, length):
        reads.append(length)
        return data[start : start + length], len(data)

    def film():
        moments = ClipMoments(assets=assets, store=store, read=read)
        video = {"kind": "video", "asset_id": "v", "seconds": 4.0, "raw_seconds": 24.0}
        [placed] = place_windows(
            grow_holds([video], 8.0),
            lambda _id, _hold: WindowFacts(RAIN, (), None),
            moments=moments,
        )
        moments.flush()
        return placed["start_time"], placed["end_time"]

    start, end = film()
    assert start <= 15 and end >= 17
    assert end - start < 8, "an empty garden is no reason to play on"

    asked = len(reads)
    assert film() == (start, end)
    assert len(reads) == asked


def test_every_half_second_is_read_once(tmp_path):
    data = _somebody_crosses(tmp_path / "garden.mp4", at=15)
    moments = ClipMoments(
        assets={"v": make_asset("v")},
        store=annotation_store(),
        read=lambda _id, start, length: (data[start : start + length], len(data)),
    )("v", 2.0)
    assert [m.second for m in moments] == [n / 2 for n in range(48)]


def test_a_video_that_cannot_be_read_plays_as_it_did():
    def read(_asset_id, _start, _length):
        return b"not a video", 11

    moments = ClipMoments(assets={"v": make_asset("v")}, store=annotation_store(), read=read)
    assert moments("v", 2.0) == []


class _Two:
    """Two people on every picture."""

    key = "two"

    def __init__(self):
        self.asked = 0

    def seen(self, _picture):
        self.asked += 1
        boxes = np.array([[0.2, 0.5, 0.1, 0.4], [0.7, 0.5, 0.1, 0.4]])
        return np.array([0.9, 0.9]), boxes, np.zeros((2, 2, 2))


def test_a_video_read_before_the_outline_model_came_is_read_again_for_its_people(tmp_path):
    data = _somebody_crosses(tmp_path / "garden.mp4", at=1, seconds=4)
    assets, store, two = {"v": make_asset("v")}, annotation_store(), _Two()

    def people(open_people):
        moments = ClipMoments(
            assets=assets,
            store=store,
            read=lambda _id, start, length: (data[start : start + length], len(data)),
            open_people=open_people,
        )
        shown = moments("v", 2.0)
        moments.flush()
        return [m.people for m in shown]

    assert people(lambda: None) == [0.0] * 8
    assert people(lambda: two) == pytest.approx([0.4] * 8)
    assert people(lambda: two) == pytest.approx([0.4] * 8)
    assert two.asked == 4, "once a second, and never again"


@pytest.mark.parametrize("restart", [False, True])
def test_comparing_long_videos_first_does_not_hide_a_sentence(monkeypatch, restart):
    reads = []

    class Playback:
        duration = 180.0

        def __init__(self, _read):
            pass

        def pictures(self, start, end, *, rate, **_kwargs):
            reads.append((start, end))
            return np.zeros((round((end - start) * rate), 36, 64, 3), dtype=np.uint8)

    # WHY: stand in for the playback decoder so the test can count every range read.
    monkeypatch.setattr("immich_memories.analysis.clips.clip_moments.PlaybackIndex", Playback)
    assets, store, two = {"v": make_asset("v")}, annotation_store(), _Two()

    def film():
        return ClipMoments(
            assets=assets, store=store, read=lambda *_: (b"", 0), open_people=lambda: two
        )

    def cut(moments):
        video = {"kind": "video", "asset_id": "v", "seconds": 4.5, "raw_seconds": 180.0}
        [placed] = place_windows(
            [video], lambda *_: WindowFacts((), ((10.0, 13.0),), (0, 60)), moments=moments
        )
        return placed["start_time"]

    first = film()
    middle = first("v", 90.0)
    if restart:
        first.flush()
        first = film()
    assert cut(first) == 8.5
    first.flush()
    assert sum(end - start for start, end in reads) == 120
    reads.clear()

    second = film()
    assert cut(second) == 8.5
    assert second("v", 90.0) == middle
    assert not reads
    assert second("v", 172.0)[-1].second == 179.5
    assert sum(end - start for start, end in reads) == 60
