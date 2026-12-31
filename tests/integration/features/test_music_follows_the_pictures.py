"""The song of a film goes with how lively its pictures look, from `generate` to the finished file.

Your own music folder holds one tone per mood, so the film's sound says which mood it got. The
picture encoder is a download, so its answer is scripted: all shots look calm, or all look lively.
"""

from __future__ import annotations

import subprocess
from functools import partial
from pathlib import Path

import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_probe import loudness
from tests.integration.features.real_editor import generate, home_on
from tests.integration.features.scripted_preparation import (
    NO_GROUPS,
    run_prepared,
    shots_that_look,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("music.mood"),
]

_TONES = {"calm": 500, "happy": 900, "energetic": 1400}
_FILM = ("--memory-type", "year_in_review", "--year", "2025", "--duration", "30")


def _music_folder(root: Path) -> Path:
    for mood, tone in _TONES.items():
        (root / mood).mkdir(parents=True)
        subprocess.run(
            [
                *("ffmpeg", "-v", "error", "-f", "lavfi"),
                *("-i", f"sine=frequency={tone}:duration=60", str(root / mood / "tone.wav")),
            ],
            check=True,
        )
    return root


@pytest.mark.parametrize(("looks", "mood"), [("calm", "calm"), ("lively", "energetic")])
def test_a_calm_film_and_a_lively_one_get_other_music(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    looks: str,
    mood: str,
):
    home = home_on(tmp_path / "home", fake_immich, outbound_trap.env())
    config = yaml.safe_load(home.config_path.read_text())
    folder = _music_folder(tmp_path / "music")
    home.write_config(config | {"audio": {"local_music_dir": str(folder)}})

    made = generate(
        home,
        *(*_FILM, "--include-photos", "--no-original-audio"),
        runner=partial(run_prepared, before=NO_GROUPS + shots_that_look(looks)),
    )

    heard = {name: loudness(made.film, 5, 20, tone=tone)[0] for name, tone in _TONES.items()}
    assert max(heard, key=heard.__getitem__) == mood, heard
