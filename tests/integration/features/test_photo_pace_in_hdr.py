"""A lively HDR film has shorter photos too, each in the colours it has in a calm one."""

from __future__ import annotations

from datetime import date
from functools import partial
from pathlib import Path

import numpy as np
import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import click_track
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    KIND,
    PQ,
    assert_hdr,
    colour_of,
    frame_at,
    hdr_library,
)
from tests.integration.features.hlg_days import as_hlg, hlg_days
from tests.integration.features.real_editor import EditedFilm, generate, home_on
from tests.integration.features.scripted_preparation import (
    NO_GROUPS,
    run_prepared,
    shots_that_look,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]

_FILM = ("--memory-type", "year_in_review", "--year", "2025", "--duration", "45")
# How far apart one flat photo may be in two films, of 1024 codes.
_SAME = 12


def _colours(film: EditedFilm) -> dict[str, tuple[int, int, int]]:
    """The colour of each photo that has the screen to itself."""
    return {
        row["asset_id"]: colour_of(frame_at(film.film, shot.middle))
        for row, shot in zip(film.carriers, film.shots, strict=True)
        if row["asset_id"] in KIND
    }


@pytest.mark.parametrize("transfer", [PQ, HLG], ids=["pq", "hlg"])
def test_the_shorter_photos_of_a_lively_film_keep_their_colours(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
):
    click_track(tmp_path / "clicks.wav", bpm=120.0)
    films = {}
    # A film is HLG when most of its HDR shots are: it takes that of its videos then.
    videos = hlg_days(date(2025, 2, 3), 9, count=5) if transfer == HLG else ()
    with (
        hdr_library(
            tmp_path / "library", fake_immich, with_video=transfer == HLG, more=videos
        ) as server,
        server.serving(as_hlg(tmp_path, videos) if videos else {}),
    ):
        for answer in ("calm", "lively"):
            home = home_on(tmp_path / answer, server, outbound_trap.env() | HDR_OUTPUT)
            config = yaml.safe_load(home.config_path.read_text())
            home.write_config(config | {"effects": {"level": "auto"}})
            films[answer] = generate(
                home, *_FILM, "--include-photos", "--music", str(tmp_path / "clicks.wav"),
                runner=partial(run_prepared, before=NO_GROUPS + shots_that_look(answer)),
            )  # fmt: skip

    assert films["lively"].plan["photo_seconds"] < 4.0
    assert films["calm"].plan.get("photo_seconds") is None
    for film in films.values():
        assert_hdr(film.film, transfer)
    calm, lively = _colours(films["calm"]), _colours(films["lively"])
    both = calm.keys() & lively.keys()
    apart = {key: np.abs(np.subtract(calm[key], lively[key])).max() for key in both}
    print(transfer, len(both), "photos in both films, at most", max(apart.values()), "codes apart")
    assert len(both) >= 3 and max(apart.values()) <= _SAME, apart
