"""Marks on a film with effects name what that film really drew.

One whole `generate` on the fixture library, with a runner in its videos: the app gives it groups,
joins and a speed ramp by itself. Where each of them is on screen is read from the finished film,
not from what the run noted; then it is marked there, as somebody who watched it would. A render
worker draws the same film once more, and its marks have to say the same.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.units import GROUP, JOIN, SHOT, Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import RUN_ID, OutboundTrap, UserHome
from tests.integration.features.film_slice import COLOURS, FilmSlice, make_film
from tests.integration.features.join_films import _seen
from tests.integration.features.runner_films import RUNS, YEAR, library_with_runners
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    by_a_worker,
    in_uuids,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


def _run_of(film: Path) -> str:
    found = RUN_ID.search(film.parent.name)
    assert found, film
    return found.group(0)


def _marked(home: UserHome, run_id: str, what: str, second: float) -> str:
    """What the shared text says about the newest mark, put at this second of the film."""
    at = f"{int(second // 60)}:{int(second % 60):02}"
    kept = home.run("feedback", run_id, "--what", what, "--at", at, "--because", "nice")
    assert kept.returncode == 0, kept.explain()
    return re.split(r"\n(?=\d+\. )", _shared(home, run_id))[-1]


def _shared(home: UserHome, run_id: str) -> str:
    shared = home.run("report", run_id, "--feedback")
    assert shared.returncode == 0, shared.explain()
    return shared.stdout


def _seen_in(film: FilmSlice) -> list[tuple[str, float, str]]:
    """What can be told apart in the finished film: what it is, a second it is on screen, and
    what the shared text has to say of it."""

    def middle(unit: Unit) -> float:
        return film.starts_at(unit) + film.seconds_of(unit) / 2

    shown = [unit for unit in film.plan.units if unit.kind != JOIN and film.shows(unit)]
    joins = _seen(film, [unit for unit in film.plan.units if unit.kind == JOIN])
    return [
        *(
            ("group", middle(unit), f"drawn: {unit.effect}, {len(unit.pictures)} pictures")
            for unit in shown
            if unit.kind == GROUP
        ),
        *(("ramp", middle(unit), f"drawn: {unit.effect}") for unit in shown if unit.kind == SHOT),
        *(("join", join.turns_at, f"drawn: {join.effect}, ") for join in joins if join.drawn),
    ]


@pytest.mark.feature("feedback.text")
def test_a_mark_names_the_group_the_join_and_the_ramp_the_film_drew(
    tmp_path, monkeypatch, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    # A picture has the same colour under the id a worker knows it by.
    for name, colour in tuple(COLOURS.items()):
        monkeypatch.setitem(COLOURS, in_uuids(name), colour)
    with (
        library_with_runners(tmp_path / "library", fake_immich, RUNS) as named,
        with_uuids(named) as server,
    ):
        film = make_film(
            tmp_path / "film", server, *YEAR, "--duration", "90", effects=KNOWS_UUIDS,
            env=outbound_trap.env(),
        )  # fmt: skip
        from_a_worker = by_a_worker(film)
    seen = _seen_in(film)
    assert {what for what, _, _ in seen} == {"group", "ramp", "join"}, film.plan

    for made in (film.film, from_a_worker):
        run_id = _run_of(made)
        for what, second, drawn in seen:
            assert drawn in _marked(film.home, run_id, what, second)
        text = _shared(film.home, run_id)
        assert not re.search(r"\bother\b", text)
        assert "not recorded" not in text and "planned" not in text
