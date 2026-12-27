"""A clip whose file only says UTC plays at its own hour, through to the finished film.

An export or a messaging app keeps a video's instant and loses its zone. Immich then shows the
UTC digits as the local time, two hours early in a Norwegian summer.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, UserHome, films_under
from tests.integration.features.film_slice import stretches_apart
from tests.integration.features.real_editor import (
    _REAL_EDITOR,
    SERVED,
    generate,
    home_on,
    run,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.fake_immich_only("serves one clip without its zone"),
]

# Taken at 09:10 in Norway, 07:10 in UTC, with photos from 06:14 to the evening around it.
_CLIP = SERVED["north-clip-0723-4"]
_DAY = ("--start", "2025-07-23", "--end", "2025-07-23", "--duration", "60")
_DAY += ("--include-photos", "--no-music", "--quiet")


# WHY: a cut saved before the clock was corrected, made by this version with that one step off.
_BEFORE = """
from immich_memories.api import search_service, asset_service


async def _as_immich_says(_request, answer):
    return answer


search_service.with_page_clocks_set = asset_service.with_clocks_set = _as_immich_says
"""


@pytest.fixture
def home(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
) -> Iterator[UserHome]:
    """A Basic install whose Immich holds the clip without its zone."""
    server = FakeImmichServer.start(
        tmp_path / "immich", media_of=fake_immich, without_zone=frozenset({_CLIP.asset_id})
    )
    try:
        yield home_on(tmp_path / "home", server, outbound_trap.env())
    finally:
        server.close()
    assert server.refused == [], server.refused


@pytest.mark.feature("selection.local-time-dates")
def test_a_clip_that_lost_its_zone_plays_between_the_photos_around_it(home: UserHome):
    film = generate(home, *_DAY)

    kept = film.kept()
    assert _CLIP in kept, film.output
    assert kept == sorted(kept, key=lambda picture: picture.taken_at)
    [shot] = [row for row in film.carriers if row["asset_id"] == _CLIP.asset_id]
    assert shot["taken"][:16] == _CLIP.local_at[:16]


@pytest.mark.feature("selection.local-time-dates")
def test_a_cut_saved_before_the_clock_was_corrected_still_renders_as_it_was(home: UserHome):
    before = generate(home, *_DAY, runner=lambda *args: run(*args, child=_BEFORE + _REAL_EDITOR))
    assert before.kept() != sorted(before.kept(), key=lambda picture: picture.taken_at)

    again = run(home, "runs", "render", before.run_id, "--no-music")

    assert again.returncode == 0, again.explain()
    [film] = set(films_under(home.videos)) - {before.film}
    # Shot for shot the same film: the corrected clock changes new cuts, never a kept one.
    assert stretches_apart(before.film, film, by=20) == []
