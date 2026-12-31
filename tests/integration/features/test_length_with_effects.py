"""How long a film with effects is: longer where the app chose the length, as asked where somebody did."""

from __future__ import annotations

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.group_films import (
    _assert_plays,
    _groups,
    _length,
    _only,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_MONTH = ("--memory-type", "monthly_highlights", "--year", "2025", "--month", "7")
_ASKED = (*_MONTH, "--include-photos", "--orientation", "portrait")
_NO_EFFECTS = """
from immich_memories.analysis.dynamic import step

step._MAKERS = step._FIRST = ()
"""


def _shots(made: FilmSlice) -> list[tuple[str, float]]:
    return [(row["asset_id"], row["seconds"]) for row in made.cut["carriers"]]


@pytest.mark.feature("photos.groups")
def test_a_film_of_a_minute_the_app_chose_has_time_for_a_carousel(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    env = outbound_trap.env()
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path / "film", server, *_ASKED, effects=_only("carousel"), env=env, strict=True
        )
        plain = make_film(
            tmp_path / "plain", server, *_ASKED, effects=_NO_EFFECTS, env=env, strict=True
        )

    assert _shots(made) == _shots(plain)
    assert _length(plain) < 70
    [carousel] = _groups(made)
    _assert_plays(made, carousel)
    # The film pays for it, and no photo is seen for less time.
    seconds = dict(_shots(made))
    assert all(length >= seconds[key] - 0.01 for key, length in made.plan.lengths.items())
    assert 3 < _length(made) - _length(plain) < 0.16 * _length(plain)


@pytest.mark.feature("photos.groups")
def test_a_film_somebody_asked_a_minute_of_is_no_longer_with_effects(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    env, asked = outbound_trap.env(), (*_ASKED, "--duration", "60")
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(tmp_path / "film", server, *asked, env=env, strict=True)
        plain = make_film(
            tmp_path / "plain", server, *asked, effects=_NO_EFFECTS, env=env, strict=True
        )

    # Every shot of the cut is in it, and effects that take no time still are.
    assert [key for key, _ in _shots(made)] == [key for key, _ in _shots(plain)]
    assert made.plan.units
    assert _length(made) <= max(60.0, _length(plain)) + 0.5
