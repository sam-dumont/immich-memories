"""An automatically sized film about its journey keeps a map for each day."""

from dataclasses import replace
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.route_passages import RoutePassages, route_passages
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.route_map.pace import SHORTEST_SECONDS
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.routes import Role
from tests.test_route_passages import film_of, journey, later, outing
from tests.tracks.outings import out, photos
from tests.tracks.test_roles import trip


def _five_days():
    first = outing(5, {"start": 0.1, "end": 0.95})
    days = [later(first, n, [f"{n}-a", f"{n}-b"]) for n in range(5)]
    cut = film_of([p.asset_id for day in days for p in day.pictures], others=0)
    shots = tuple(replace(s, overlap_after=0.5) for s in cut.shots)
    return days, replace(cut, shots=shots)


def test_a_journey_keeps_a_map_per_day_and_every_shot_at_its_length():
    days, cut = _five_days()
    film = FilmContext(Path(), "trip", (), automatic_length=True, target_seconds=60)
    maps = RoutePassages(days, film, role=Role.CENTRE)

    plan = DynamicStep(7, first=(maps,), may_grow=film.may_grow).plan(cut)

    assert [unit.options["day"] for unit in plan.units] == [str(day.day) for day in days]
    assert not plan.lengths
    fitted = fit_units(cut, plan.units, plan.beat_seconds)
    assert not fitted.refused
    assert min(row.seconds for row in fitted.effects) >= SHORTEST_SECONDS
    assert fitted.extra == pytest.approx(sum(row.seconds + 0.5 for row in fitted.effects))


@pytest.mark.parametrize(("role", "expected"), [(Role.CENTRE, 5), (Role.HIGHLIGHTS, 2)])
def test_a_recorded_journey_stays_the_subject_even_with_more_shots_off_the_route(
    role, expected, tmp_path, monkeypatch
):
    tracks = TrackLibrary(tmp_path / "tracks")
    tracks.ensure_folder()
    # WHY: read the invented recordings from this test's track folder.
    monkeypatch.setattr("immich_memories.tracks.library.track_library", lambda: tracks)
    walk = [out(18, day=d, at_km=18 * (d - 1)) for d in range(1, 6)]
    routes, _ = trip(tracks, walk, length=5, pictures=3)
    assert routes.role is Role.CENTRE
    replace(routes, role=role).save(tmp_path / "cut")
    names = [p.asset_id for day in walk for p in photos(day, 3)]
    cut = film_of(names, others=16)
    film = FilmContext(tmp_path / "cut", "trip", (), automatic_length=True, target_seconds=130)
    maps = route_passages(film)
    assert maps is not None

    plan = DynamicStep(7, first=(maps,), may_grow=film.may_grow).plan(cut)

    assert len(plan.units) == expected


def test_a_fixed_request_still_sets_the_limit_for_a_journey():
    days, cut = _five_days()
    cut = replace(cut, allowed_seconds=cut.seconds + 60)
    film = FilmContext(
        Path(), "trip", (), automatic_length=False, target_seconds=cut.allowed_seconds
    )
    maps = RoutePassages(days, film, role=Role.CENTRE)

    plan = DynamicStep(7, first=(maps,), may_grow=film.may_grow).plan(cut)

    assert len(plan.units) == 4
    assert not plan.lengths
    fitted = fit_units(replace(cut, may_grow=film.may_grow), plan.units, plan.beat_seconds)
    assert not fitted.refused
    assert cut.seconds + fitted.extra <= film.target_seconds


@pytest.mark.parametrize(
    ("placed", "starts", "ends"), [("a", True, False), ("b", False, True), ("", False, False)]
)
def test_a_central_day_without_a_pair_still_shows_its_route(placed, starts, ends):
    day = outing(5, {placed: 0.4})
    cut = film_of(("a", "b"), others=0)
    film = FilmContext(Path(), "trip", (), automatic_length=True)
    maker = RoutePassages((day,), film, role=Role.CENTRE)

    [unit] = DynamicStep(7, first=(maker,)).plan(cut).units

    assert unit.beside == ("a", "b")
    assert unit.options["whole"]
    assert (unit.options["starts"] is not None) is starts
    assert (unit.options["ends"] is not None) is ends


def test_a_day_without_selected_shots_plays_before_the_next_card():
    from immich_memories.operations.groups_on_film import with_groups
    from immich_memories.processing.assembly_config import AssemblyClip

    first = outing(5, {"start": 0.1, "end": 0.95})
    day = later(first, 1, ["left-out", "also-out"])
    cut = film_of(("a", "b"), others=0, days=2)
    a, b = cut.shots
    cut = replace(cut, shots=(a, replace(b, card="location_1")))
    film = FilmContext(Path(), "trip", (), automatic_length=True)
    maps = RoutePassages([day], film, role=Role.CENTRE)

    plan = DynamicStep(7, first=(maps,)).plan(cut)
    [unit] = plan.units
    assert unit.beside == ("a", "b")
    assert unit.options["day"] == str(day.day)
    assert unit.options["starts"] is unit.options["ends"] is None
    fitted = fit_units(cut, plan.units, plan.beat_seconds)
    assert not fitted.refused
    assert [row.near for row in fitted.sequence] == ["a", "a", "b"]

    clips = [
        AssemblyClip(
            Path("clip.mp4"), shot.seconds, asset_id=shot.asset_id, date=str(shot.taken_at.date())
        )
        for shot in cut.shots
    ]
    preview, _ = with_groups(clips, plan)
    assert [clip.asset_id for clip in preview] == ["a", unit.key, "b"]
    assert preview[1].date == preview[0].date != preview[2].date


def test_a_shot_off_the_route_cannot_hide_a_later_on_route_finish():
    shares = {"start": 0.0, "a": 0.2, "b": 0.4, "c": 0.6}
    day, _, units = journey(shares, order=("start", "a", "b", "guest", "c"), others=8)

    assert units[-1].beside == ("guest", "c")
    assert units[-1].options["piece"]["until"] == day.pictures[-1].at
