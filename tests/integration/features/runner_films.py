"""Libraries whose videos all have somebody running through them, for the films with a speed ramp.

The runner is a real face that keeps crossing the picture; nothing else tells the app about it. A
band at the foot of each clip fills up from its first second to its last, so any frame of a film
tells which second of the clip it shows. An HDR clip also has three flat patches in its lower half,
to read its colours on.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from immich_memories.photos.face_detector import FaceDetector
from immich_memories.processing.speed_ramp import SPEED_RAMP
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import HELD_PICTURES, HOME, LIBRARY_DIR, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    frame_at,
    frames_of,
    hdr_library,
    record_hdr,
    share_of,
)
from tests.integration.features.real_editor import SERVED

YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
RATE = 30
# How many of its own heights a second somebody runs who really runs.
RUNS = 3.5
# Seconds of the clip in which they run twice as fast, so that there is one moment a ramp slows
# down at. Somebody who never changes speed has none: the measurement's own tremble would pick it.
_SPURT = (1.55, 1.95)
# Where they begin, in shares of the way across, so that they turn round well before and after it.
_BEGINS = 0.58
# These films have few videos, and a ramp keeps away from every join and group.
ONLY_RAMPS = """
from immich_memories.analysis.dynamic import step

step._MAKERS = (step.shot_effects,)
"""
# The library's own clips last five seconds. A film shows less of them than a ramp needs, so two
# starred ones are longer. They lie between the others: a film opens or ends on no ramp.
RUNNERS = tuple(
    replace(
        HELD_PICTURES[0],
        asset_id=f"runner-{number}",
        filename=f"IMG_7{number:03}.mp4",
        kind="video",
        taken_at=f"2025-07-{day}T15:00:00.000Z",
        caption=f"Kit runs, number {number}",
        scene=f"runner-{number}",
        source_id=look,
        place=HOME,
        is_favorite=True,
        drop_reason=None,
        people=("Kit",),
        faces=(),
        width=1280,
        height=720,
        size=(1280, 720),
        seconds=12.0,
    )
    for number, (day, look) in enumerate(((11, "trip-0712-cargo-bike"), (25, "home-0707-park-1")))
)
_CLIPS = [*(picture for picture in SERVED.values() if picture.is_video), *RUNNERS]
_FACE = LIBRARY_DIR / "cast-0708-alex-and-mo-pulling-faces.jpg"
_HIGH, _BAND = 130, 60
# Blue, green and red as OpenCV has them.
_PATCHES = ((150, 70, 40), (60, 150, 80), (60, 80, 190))
_PATCHED = (0.45, 0.88)
# How far a patch may be from its own colour, of 1024 codes.
_SAME = 8
# The least of the frame each patch covers, in an upright clip shown whole in a wide film, and how
# many frames a second are looked at.
_SEEN, _LOOKS = 0.03, 10


@contextmanager
def library_with_runners(
    root: Path,
    shared: FakeImmichServer,
    fast: float = RUNS,
    sound: Path | None = None,
    transfer: str = STANDARD,
) -> Iterator[FakeImmichServer]:
    """Every video has a runner this fast and this sound, in a library that makes films of this
    HDR format."""
    root.mkdir(parents=True, exist_ok=True)
    clips, face = {}, _face()
    for clip in _CLIPS:
        path = clips[clip.asset_id] = root / f"{clip.asset_id}.mp4"
        _clip_with_a_runner(path, clip, face, fast, sound, patched=transfer != STANDARD)
        if transfer != STANDARD:
            plain = path.replace(path.with_suffix(".plain.mp4"))
            record_hdr(path, f"movie={plain}", transfer)
    if transfer == STANDARD:
        stills = slice_library(root / "stills", shared, more=RUNNERS)
    else:
        stills = hdr_library(root / "stills", shared, with_video=transfer == HLG, more=RUNNERS)
    with stills as server, server.serving(clips):
        yield server


def _face() -> np.ndarray:
    picture = cv2.imread(str(_FACE))
    face = FaceDetector().faces(picture)[0]
    high = face.bottom - face.top
    top, left = max(0, int(face.top - 0.4 * high)), max(0, int(face.left - 0.3 * high))
    part = picture[top : int(face.bottom + 0.3 * high), left : int(face.right + 0.3 * high)]
    return cv2.resize(part, None, fx=_HIGH / high, fy=_HIGH / high, interpolation=cv2.INTER_AREA)


def _clip_with_a_runner(
    path: Path,
    picture: Picture,
    face: np.ndarray,
    fast: float,
    sound: Path | None,
    *,
    patched: bool,
) -> None:
    width, height = (720, 1280) if picture.height > picture.width else (1280, 720)
    noise = np.random.default_rng(3).integers(70, 150, (height // 40, width // 40, 3), np.uint8)
    view = cv2.resize(noise, (width, height), interpolation=cv2.INTER_CUBIC)
    if patched:
        first, last = (round(share * height) for share in _PATCHED)
        for part, colour in zip(np.array_split(view[first:last], 3, axis=1), _PATCHES, strict=True):
            part[:] = colour
    command = [
        "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}", "-r", str(RATE), "-i", "-",
        *(
            ("-f", "lavfi", "-i", "anoisesrc=color=pink:seed=7:amplitude=0.02")
            if sound is None
            else ("-stream_loop", "-1", "-i", str(sound))
        ),
        "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(path),
    ]  # fmt: skip
    room = width - face.shape[1]
    count = round(picture.seconds * RATE)
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:  # noqa: S603
        assert encoder.stdin is not None
        for n in range(count):
            frame = view.copy()
            spurt = min(max(n / RATE, _SPURT[0]), _SPURT[1]) - _SPURT[0]
            gone = (fast * _HIGH * (n / RATE + spurt) + _BEGINS * room) % (2 * room)
            x = int(min(gone, 2 * room - gone))
            frame[200 : 200 + face.shape[0], x : x + face.shape[1]] = face
            # Magenta, which nothing else in the film is.
            frame[-_BAND:, : round(width * n / count)] = (255, 0, 255)
            encoder.stdin.write(frame.tobytes())
    assert encoder.returncode == 0


def assert_a_ramp_keeps_the_colours_of_its_clip(
    root: Path, shared: FakeImmichServer, trap: OutboundTrap, transfer: str
) -> None:
    """Fast, slow and in between, the film shows the clip's own codes: no colour is converted, and
    neither the streaks nor the pictures in between are lighter or darker."""
    with library_with_runners(root / "library", shared, transfer=transfer) as library:
        film = make_film(
            root / "film", library, *YEAR, "--duration", "60", effects=ONLY_RAMPS,
            env=trap.env() | HDR_OUTPUT,
        )  # fmt: skip
        assert_hdr(film.film, transfer)
        [ramp] = [unit for unit in film.plan.units if unit.effect == SPEED_RAMP]
        clip = root / "library" / f"{ramp.pictures[0].asset_id}.mp4"
        patches = _patches_of(frame_at(clip, 1.0))

    frames = frames_of(film.film, rate=_LOOKS)
    shares = np.array([[share_of(frame, colour, _SAME) for colour in patches] for frame in frames])
    seen = (shares > _SEEN).all(axis=1)
    # A colour that is off for a moment is missing from a look, in the ramp or in a plain video.
    for asset_id in videos_of(film):
        first, lasts = film.begins(asset_id), film.lasts(asset_id)
        looks = seen[round(first * _LOOKS) + 1 : round((first + lasts) * _LOOKS) - 1]
        assert len(looks) > _LOOKS and looks.all(), (transfer, asset_id, looks)


def _patches_of(frame: np.ndarray) -> list[tuple[int, int, int]]:
    """The codes of the three patches on a frame of a clip."""
    first, last = (round(share * len(frame)) for share in _PATCHED)
    rows = frame[first + 2 : last - 2]
    found = []
    for part in np.array_split(rows, 3, axis=1):
        y, cb, cr = np.median(part.reshape(-1, 3), axis=0).round().astype(int).tolist()
        found.append((y, cb, cr))
    return found


def videos_of(film: FilmSlice) -> list[str]:
    """The videos of the cut in the film's order, the ones the app could ramp."""
    return [
        row["asset_id"]
        for row in film.cut["carriers"]
        if row.get("end_time") and not row.get("live_material")
    ]
