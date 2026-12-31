"""A video somebody runs in goes up fast and slows down where they are fastest, in the finished film.

The app finds the runner itself, on the clips of `runner_films`. The two HDR formats have files of
their own.
"""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.units import Unit
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.speech.fireredvad import FireRedSpeechDetector
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.film_probe import loudness
from tests.integration.features.film_slice import FilmSlice, make_film
from tests.integration.features.runner_films import (
    ONLY_RAMPS,
    RATE,
    RUNS,
    YEAR,
    library_with_runners,
    videos_of,
)
from tests.speech_videos import SPEECH_FIXTURES, SUNG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_SONG_HZ = 660

# The settings of a small NAS: nothing but its processor, for the plan and for the render.
_NO_CHIP = {"IMMICH_MEMORIES_HARDWARE__ENABLED": "false", "IMMICH_FORCE_CPU": "1"}

# WHY: a machine where OpenCV can't open the model; the rest of the app doesn't use it.
_BLIND = """
from immich_memories.photos import face_detector


class _Missing:
    def __init__(self, *_args):
        raise FileNotFoundError("The face detector's model is missing")


face_detector.FaceDetector = _Missing
"""


def _speeds(film: FilmSlice) -> dict[str, np.ndarray]:
    """How fast the band of each video of the film fills, picture by picture."""
    raw = subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-i", str(film.film), "-vf", f"fps={RATE},scale=480:270"]
        + ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 270, 480, 3).astype(int)
    band = (frames[..., 0] > 170) & (frames[..., 1] < 90) & (frames[..., 2] > 170)
    # Along the bottom edge: elsewhere a picture can hold a few specks of its colour.
    filled = band[:, -6:].all(axis=1).sum(axis=1).astype(float)
    shown = np.flatnonzero((filled > 2) & (filled < 470))
    # Each video begins its band anew, also one that follows another right away.
    anew = (np.diff(shown) > 3) | (np.diff(filled[shown]) < -10)
    stretches = np.split(shown, np.flatnonzero(anew) + 1)
    over = 6
    playing = [
        (filled[row][over:-3] - filled[row][: -over - 3]) / over
        for row in stretches
        # A picture that stands still has a colour of its own, and no band that fills.
        if len(row) > RATE and filled[row].max() > 3 * filled[row[0]]
    ]
    videos = videos_of(film)
    return dict(zip(videos, playing, strict=True))


def _tone(path: Path, hertz: int, seconds: float) -> Path:
    source = f"sine=frequency={hertz}:duration={seconds}"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-af", "volume=6dB", str(path)]
    subprocess.run(command, check=True)  # noqa: S603
    return path


def _singing(path: Path) -> Path:
    sung = np.load(SPEECH_FIXTURES / SUNG).astype(np.int16)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16_000)
        out.writeframes(sung.tobytes())
    return path


def _sung_over(film: FilmSlice, ramp: Unit) -> None:
    """The song is heard wherever the clip's own sound is out for its ramp."""
    starts, drawing = film.starts_at(ramp), film.drawings / f"{ramp.key}.mp4"
    halves = np.arange(0, film_facts(drawing).duration - 0.5, 0.5)
    out = [at for at in halves if loudness(drawing, at, at + 0.5)[0] < -70]
    assert len(out) >= 4, "the clip's own sound plays on through its ramp"
    alone, _ = loudness(film.film, 0.5, 2.5, tone=_SONG_HZ)
    # It has the first of those halves to come back in.
    for at in out[1:]:
        heard, _ = loudness(film.film, starts + at, starts + at + 0.5, tone=_SONG_HZ)
        assert heard > alone - 6, (at, heard, alone)


@pytest.mark.feature("render.speed-ramp")
def test_a_runner_is_shown_fast_and_then_slowly_on_a_plain_processor(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    own, song = _tone(tmp_path / "own.wav", 220, 5), _tone(tmp_path / "song.wav", _SONG_HZ, 90)
    with library_with_runners(tmp_path / "library", fake_immich, RUNS, own) as library:
        film = make_film(
            tmp_path / "film", library, *YEAR, "--duration", "60", effects=ONLY_RAMPS, music=song,
            env=outbound_trap.env() | _NO_CHIP,
        )  # fmt: skip

    [ramp] = [unit for unit in film.plan.units if unit.effect == SPEED_RAMP]
    speeds = _speeds(film)
    ramped = speeds.pop(ramp.pictures[0].asset_id)
    fast, slow = np.percentile(ramped, 90), np.percentile(ramped, 10)
    assert fast > 3 * slow
    # First fast, then slow, and it never goes back: the band only ever fills.
    assert np.argmax(ramped) < np.median(np.flatnonzero(ramped <= slow))
    assert ramped.min() >= 0
    # The other video of the film plays as it was filmed.
    assert speeds
    for steady in speeds.values():
        assert np.percentile(steady, 90) < 1.5 * np.percentile(steady, 10)
    _sung_over(film, ramp)


@pytest.mark.feature("render.speed-ramp")
def test_the_song_takes_over_during_a_ramp_in_a_clip_with_music_of_its_own(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The song steps aside for such a clip, and still never leaves a hole during its ramp."""
    if not FireRedSpeechDetector().available:
        pytest.skip("onnxruntime or kaldi-native-fbank not installed (the editorial extra)")
    own, song = _singing(tmp_path / "own.wav"), _tone(tmp_path / "song.wav", _SONG_HZ, 90)
    with library_with_runners(tmp_path / "library", fake_immich, RUNS, own) as library:
        film = make_film(
            tmp_path / "film", library, *YEAR, "--duration", "60", effects=ONLY_RAMPS, music=song,
            env=outbound_trap.env(),
        )  # fmt: skip

    [ramp] = [unit for unit in film.plan.units if unit.effect == SPEED_RAMP]
    [shot] = [row for row in film.cut["carriers"] if row["asset_id"] == ramp.pictures[0].asset_id]
    assert shot["has_music"]
    _sung_over(film, ramp)


@pytest.mark.feature("render.speed-ramp")
def test_where_nobody_gets_about_no_video_changes_speed(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_with_runners(tmp_path / "library", fake_immich, 0.3) as library:
        film = make_film(
            tmp_path / "film", library, *YEAR, "--duration", "60", effects=ONLY_RAMPS,
            env=outbound_trap.env(),
        )  # fmt: skip

    assert videos_of(film), "a film without a video proves nothing"
    assert not [unit for unit in film.plan.units if unit.effect == SPEED_RAMP]


@pytest.mark.feature("render.speed-ramp")
def test_a_machine_without_the_face_detector_still_makes_the_film_and_says_so_once(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_with_runners(tmp_path / "library", fake_immich, RUNS) as library:
        film = make_film(
            tmp_path / "film", library, *YEAR, "--duration", "60", effects=ONLY_RAMPS + _BLIND,
            env=outbound_trap.env(),
        )  # fmt: skip

    assert film.seconds > 10
    assert videos_of(film), "a film without a video proves nothing"
    assert not [unit for unit in film.plan.units if unit.effect == SPEED_RAMP]
    assert film.result.output.count("no video changes speed") == 1
