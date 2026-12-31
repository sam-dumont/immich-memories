"""Where the towns on an outing are: from Immich's own list, asked once and kept with the cut."""

from __future__ import annotations

import json

import httpx
import pytest

from immich_memories.api.models import Place
from immich_memories.tracking import timing
from immich_memories.tracks.routes import ROUTES_FILE
from immich_memories.tracks.saved_routes import load_film_routes
from tests.tracks.outings import days, keep, out
from tests.tracks.test_film import assets, say, tracks  # noqa: F401


class Towns:
    """Immich, as far as its list of places goes."""

    def __init__(self, *places: tuple[str, float, float], fails: bool = False) -> None:
        self.places = [Place(name=n, latitude=a, longitude=o) for n, a, o in places]
        self.fails, self.asked = fails, []

    def search_metadata(self, **_):
        raise httpx.ConnectError("not here")

    def search_places(self, name: str) -> list[Place]:
        self.asked.append(name)
        if self.fails:
            raise httpx.ConnectError("somewhere private")
        return [place for place in self.places if place.name.startswith(name)]


def walked(*towns: str):
    """A walk's pictures, the first half in the first town and so on."""
    walk = out(25)
    taken = assets(walk, 30)
    for number, asset in enumerate(taken):
        asset.exif_info.city = towns[number * len(towns) // len(taken)]
    return walk, taken


def cut_of(tracks, tmp_path, walk, taken, client):  # noqa: F811
    keep(tracks, "walk", walk)
    say(taken, tmp_path / "cut", client=client, shown=[asset.id for asset in taken])
    [day] = load_film_routes(tmp_path / "cut", tracks).days
    return day


def near(asset, off=0.0) -> tuple[float, float]:
    return asset.exif_info.latitude + off, asset.exif_info.longitude


def test_each_place_is_asked_for_once_and_kept_with_the_cut(
    tracks,  # noqa: F811
    tmp_path,
    caplog,
    capsys,
):
    caplog.set_level("DEBUG")
    walk, taken = walked("Hillfoot", "Lakeside")
    here, there = near(taken[3], 0.01), near(taken[-1], 0.01)
    towns = Towns(("Hillfoot", *here), ("Hillfoot Moor", *near(taken[0])), ("Lakeside", *there))

    with timing.collecting() as collected:
        day = cut_of(tracks, tmp_path, walk, taken, towns)

    # The report, the log and the terminal say nothing of where that was.
    said = json.dumps(collected.diagnostics) + caplog.text + capsys.readouterr().out + repr(day)
    assert not any(w in said for w in ("Hillfoot", "Lakeside", f"{here[0]:.2f}", f"{here[1]:.2f}"))
    assert towns.asked == ["Hillfoot", "Lakeside"]
    assert [(place.latitude, place.longitude) for place in day.places] == [here, there]
    first, second = (set(place.asset_ids) for place in day.places)
    assert first and first <= {asset.id for asset in taken[:15]}
    assert second and second <= {asset.id for asset in taken[15:]}


def test_of_two_places_with_one_name_it_is_the_one_by_the_pictures(tracks, tmp_path):  # noqa: F811
    walk, taken = walked("Hillfoot")
    here = near(taken[15], 0.02)

    day = cut_of(tracks, tmp_path, walk, taken, Towns(("Hillfoot", 50.0, 5.0), ("Hillfoot", *here)))

    assert [(place.latitude, place.longitude) for place in day.places] == [here]


def test_when_the_pictures_do_not_agree_on_one_there_is_none(tracks, tmp_path):  # noqa: F811
    walk, taken = walked("Hillfoot")
    towns = Towns(("Hillfoot", *near(taken[0])), ("Hillfoot", *near(taken[-1])))

    assert not cut_of(tracks, tmp_path, walk, taken, towns).places


def test_without_an_answer_there_is_no_name_and_one_line_says_so(
    tracks,  # noqa: F811
    tmp_path,
    caplog,
):
    walk, taken = walked("Hillfoot", "Lakeside")

    day = cut_of(tracks, tmp_path, walk, taken, Towns(fails=True))

    assert not day.places and day.pictures
    said = [r.getMessage() for r in caplog.records if "names none" in r.getMessage()]
    assert len(said) == 1 and not any(w in caplog.text for w in ("private", "Hillfoot"))


def test_a_film_of_several_days_asks_for_each_name_once(tracks, tmp_path):  # noqa: F811
    walks = [out(18, day=day, at_km=18 * (day - 1)) for day in (1, 2, 3)]
    for number, walk in enumerate(walks):
        keep(tracks, str(number), walk)
    taken = [asset for walk in walks for asset in assets(walk, 5)]
    for asset in taken:
        asset.exif_info.city = "Hillfoot"
    towns = Towns(("Hillfoot", *near(taken[0])))

    say(taken, tmp_path / "cut", kind="trip", span=days(3), client=towns)

    assert towns.asked == ["Hillfoot"]
    assert [len(day.places) for day in load_film_routes(tmp_path / "cut", tracks).days] == [1] * 3


def test_a_cut_from_before_places_were_kept_still_has_its_route(tracks, tmp_path):  # noqa: F811
    walk, taken = walked("Hillfoot")
    cut_of(tracks, tmp_path, walk, taken, Towns(("Hillfoot", *near(taken[0]))))
    path = tmp_path / "cut" / ROUTES_FILE
    saved = json.loads(path.read_text())
    assert saved["days"][0].pop("places")
    path.write_text(json.dumps(saved))

    [day] = load_film_routes(tmp_path / "cut", tracks).days
    assert day.pictures and day.places == ()


pytestmark = pytest.mark.feature("tracks.match")
