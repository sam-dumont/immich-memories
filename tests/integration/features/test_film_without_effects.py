"""A film with effects off is the film the app made before it had any.

The year of the fixture library goes through the user's `generate` with `effects.enabled: false`.
Its shots and its frames are held against `film_without_effects.json` and `.png`, which were
recorded on the version before the first effect. Every change to an effect has to leave this film
alone. A change that makes every film different on purpose records it again and shows both files:

    RECORD_PLAIN_FILM=1 make test-features FEATURE_ARGS="-k test_film_without_effects"

The picture is a sheet of the film, a third of a second from one frame to the next.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tests.features.cli_harness import OutboundTrap
from tests.integration.features.real_editor import EditedFilm, generate, home_on, library_with_held
from tests.integration.features.scripted_preparation import run_prepared
from tests.integration.features.test_real_editor_films import YEAR

pytestmark = pytest.mark.fake_immich_only("the recorded film is made of the fake Immich's ids")

_RECORDED = Path(__file__).with_name("film_without_effects.json")
_SHEET = _RECORDED.with_suffix(".png")

# The film is read at this rate, and every `_EVERY`th frame is recorded.
_FPS, _EVERY = 24, 8
_SIZE = (48, 27)
_ACROSS = 15
# Another encoder and another processor move a small frame this little, out of 255: the whole of
# it, and its most different spot.
_FRAME, _SPOT = 5.0, 40.0


def _frames(film: Path) -> np.ndarray:
    width, height = _SIZE
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(film)]
        + ["-vf", f"fps={_FPS},scale={width}:{height}:flags=area"]
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.int16)


def _shots(film: EditedFilm) -> list[list[object]]:
    """What plays, in order: the picture, when it starts, for how long and as what."""
    return [
        [row["asset_id"], shot.at, shot.seconds, shot.kind]
        for row, shot in zip(film.carriers, film.shots, strict=True)
    ]


def _write_sheet(frames: np.ndarray) -> None:
    width, height = _SIZE
    kept = frames[::_EVERY]
    sheet = np.zeros((-(-len(kept) // _ACROSS) * height, _ACROSS * width, 3), np.uint8)
    for at, frame in enumerate(kept):
        top, left = at // _ACROSS * height, at % _ACROSS * width
        sheet[top : top + height, left : left + width] = frame
    Image.fromarray(sheet).save(_SHEET, optimize=True)


def _recorded_frames(count: int) -> np.ndarray:
    width, height = _SIZE
    sheet = np.asarray(Image.open(_SHEET).convert("RGB")).astype(np.int16)
    cells = (divmod(at, _ACROSS) for at in range(count))
    return np.stack(
        [sheet[r * height : (r + 1) * height, c * width : (c + 1) * width] for r, c in cells]
    )


def _different_at(film: np.ndarray, recorded: np.ndarray) -> list[float]:
    """The seconds at which the film shows something else. Its frame may be one early or late."""
    seconds = []
    for number, wanted in enumerate(recorded):
        at = number * _EVERY
        near = film[max(0, at - 1) : at + 2]
        apart = np.abs(near - wanted).mean(axis=-1)
        same = (apart.mean(axis=(1, 2)) < _FRAME) & (apart.max(axis=(1, 2)) < _SPOT)
        if not same.any():
            seconds.append(round(at / _FPS, 1))
    return seconds


def test_a_film_with_effects_off_is_the_film_from_before_there_were_any(
    tmp_path, fake_immich, outbound_trap: OutboundTrap
):
    # WHY a named style: "auto" draws one by lot for every render.
    chosen = {
        "IMMICH_MEMORIES_EFFECTS__ENABLED": "false",
        "IMMICH_MEMORIES_TITLE_SCREENS__STYLE_MODE": "modern_warm",
        # WHY: a graphics chip letters the title its own way. Without one, every machine draws the
        # title the recording has.
        "IMMICH_FORCE_CPU": "1",
    }
    with library_with_held(tmp_path / "immich", fake_immich) as server:
        home = home_on(tmp_path / "home", server, outbound_trap.env() | chosen)
        film = generate(
            home, "--year", YEAR, "--duration", "40", "--include-photos", "--no-music", "--quiet",
            runner=run_prepared,
        )  # fmt: skip
    shots, frames = _shots(film), _frames(film.film)
    if os.environ.get("RECORD_PLAIN_FILM"):
        record = {"frames": len(frames), "shots": shots}
        _RECORDED.write_text(json.dumps(record, indent=1) + "\n")
        _write_sheet(frames)
    recorded = json.loads(_RECORDED.read_text())

    assert shots == recorded["shots"]
    assert abs(len(frames) - recorded["frames"]) <= 1
    assert _different_at(frames, _recorded_frames(-(-recorded["frames"] // _EVERY))) == []
