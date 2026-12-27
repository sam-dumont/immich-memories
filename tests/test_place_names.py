"""Every name a viewer reads comes from one resolver: the city or town, when geocoding found one."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.analysis.places.geocoder import PlaceGeocoder
from immich_memories.analysis.places.names import PlaceNames, shown_city
from immich_memories.api.models import ExifInfo
from immich_memories.config.models.automation import TripsConfig
from immich_memories.db import open_store
from immich_memories.i18n import SUPPORTED_LOCALES
from tests.conftest import make_asset

# Immich names this point after the nearest GeoNames town; OpenStreetMap knows the district.
POINT = (51.1682, 4.3931)
NOMINATIM = {"suburb": "Wilrijk", "city": "Antwerpen", "country": "Belgique"}


def _asset(asset_id: str = "a1", *, taken: datetime | None = None):
    asset = make_asset(asset_id, file_created_at=taken)
    asset.exif_info = ExifInfo(
        latitude=POINT[0], longitude=POINT[1], city="Hoboken", state="Antwerp", country="Belgium"
    )
    return asset


def _names(answer=NOMINATIM) -> PlaceNames:
    def fetch(_latitude, _longitude):
        if isinstance(answer, Exception):
            raise answer
        return answer

    # WHY: the fake fetch stands in for Nominatim, the one outside host.
    return PlaceNames(PlaceGeocoder(open_store(), "fr", fetch))


def test_a_named_picture_shows_the_city_and_keeps_immichs_city_for_matching():
    asset = _asset()

    _names().name([asset])

    assert shown_city(asset.exif_info) == "Antwerpen"
    assert asset.exif_info.city == "Hoboken"


def test_home_uses_its_containing_district_instead_of_immichs_nearest_town():
    # Rounded public point in Laeken; zoom 16's administrative address from Nominatim.
    answer = {"suburb": "Laeken", "city": "Bruxelles", "country": "Belgique"}
    names = PlaceNames(PlaceGeocoder(open_store(), "fr", lambda *_: answer), home=(50.85, 4.35))
    asset = _at("home", 50.88, 4.34)
    asset.exif_info.city = "Jette"

    names.name([asset])

    assert shown_city(asset.exif_info) == "Laeken"
    assert asset.exif_info.city == "Jette"
    assert names.localities_at([(50.88, 4.34, None)])[0] == "Laeken"
    assert (
        names.localities_at([(51.0, 4.34, None)])[0] == "Bruxelles"
    )  # Outside the familiar home radius.


@pytest.mark.parametrize(
    "address,expected",
    [
        # Real shapes from OpenStreetMap: a district of a city, a village inside a town.
        ({"suburb": "Trastevere", "city": "Rome"}, "Rome"),
        ({"village": "Oldmill", "town": "Harbour", "municipality": "Harbour"}, "Harbour"),
        ({"suburb": "Seaside", "village": "Harbour"}, "Harbour"),
        ({"village": "Stillbrook", "municipality": "Wide County"}, "Stillbrook"),
        # OpenStreetMap files the whole region under London's `city`.
        ({"suburb": "Some Borough", "city": "Grand Londres"}, "Londres"),
        ({"suburb": "Knowledge Park", "city": "Greater Noida"}, "Greater Noida"),
        # The Strip is in a town nobody says they went to. Another Paradise is itself.
        ({"town": "Paradise", "county": "Clark County", "country_code": "us"}, "Las Vegas"),
        ({"town": "Paradise", "county": "Butte County", "country_code": "us"}, "Paradise"),
    ],
)
def test_a_stay_away_from_home_is_named_after_its_town(address, expected):
    """However many pictures a stay has in one district, a viewer knows the town."""
    names = PlaceNames(PlaceGeocoder(open_store(), "fr", lambda *_: address), home=(50.85, 4.35))

    assert names.localities_at([(48.85, 2.35, None)] * 9) == [expected] * 9


@pytest.mark.parametrize(
    "address,immich,expected",
    [
        # Immich and the map's own municipality say the same town.
        ({"village": "Sandwick", "municipality": "Harbour"}, "Harbour", "Harbour"),
        ({"hamlet": "Oldmill", "municipality": "Harbour"}, "Harbour", "Harbour"),
        # Immich alone names the nearest point of its list, often the next village.
        ({"village": "Abbey Rock", "municipality": "Wide County"}, "Next Village", "Abbey Rock"),
        ({"village": "Abbey Rock"}, "Next Village", "Abbey Rock"),
        # A town is a town, whatever lies around it.
        ({"town": "Upper Ford", "municipality": "Harbour"}, "Harbour", "Upper Ford"),
    ],
)
def test_a_village_takes_its_towns_name_only_when_immich_and_the_map_agree(
    address, immich, expected
):
    names = PlaceNames(PlaceGeocoder(open_store(), "fr", lambda *_: address), home=(50.85, 4.35))

    assert names.localities_at([(48.85, 2.35, None)], known_names=[immich]) == [expected]
    assert names.localities_at([(50.85, 4.35, None)], known_names=[immich]) == [
        address.get("town") or address.get("village") or address.get("hamlet")
    ]


def test_a_shared_county_does_not_replace_each_towns_caption():
    answers = {
        48.85: {"town": "Upper Ford", "county": "Valley", "country_code": "fr"},
        48.86: {"town": "Lower Ford", "county": "Valley", "country_code": "fr"},
    }
    names = PlaceNames(PlaceGeocoder(open_store(), "fr", lambda lat, _lon: answers[lat]))

    assert names.localities_at([(48.85, 2.35, "France"), (48.86, 2.35, "France")]) == [
        "Upper Ford",
        "Lower Ford",
    ]


def test_an_administrative_qualifier_does_not_appear_in_a_locality_label():
    answer = {"city_district": "Riverside (quarter)", "town": "Brookhaven"}
    names = PlaceNames(PlaceGeocoder(open_store(), "fr", lambda *_: answer), home=POINT)

    assert names.localities_at([(*POINT, None)]) == ["Riverside"]


@pytest.mark.parametrize(
    "language,expected", [("fr", "Kalamaria"), ("ru", "Καλαμαριά"), ("el", "Καλαμαριά")]
)
def test_a_town_the_film_cannot_spell_keeps_its_district_name(language, expected):
    """OpenStreetMap translated the district and left its town in Greek."""
    answer = {"city_district": "Kalamaria (quarter)", "town": "Καλαμαριά", "country_code": "gr"}
    names = PlaceNames(PlaceGeocoder(open_store(), language, lambda *_: answer))

    assert names.localities_at([(40.58, 22.95, "Greece")]) == [expected]


def test_a_border_disagreement_never_combines_a_new_city_with_the_old_country():
    asset = _at("border", 45.85, 6.93)
    asset.exif_info.city = "Courmayeur"
    asset.exif_info.country = "Italy"
    names = _names({"town": "Chamonix-Mont-Blanc", "country_code": "fr"})

    names.name([asset])

    assert shown_city(asset.exif_info) == "Courmayeur"


def test_berlin_districts_share_one_caption_and_do_not_create_town_cards():
    from immich_memories.generate_privacy import clip_location_name
    from immich_memories.processing.clip_caption import captions_for_timeline
    from immich_memories.processing.location_card_route import RouteStop, location_card_moves

    clips, stops = [], []
    for day, (district, lon) in enumerate(
        (("Mitte", 13.40), ("Kreuzberg", 13.42), ("Charlottenburg", 13.30)), start=1
    ):
        asset = _asset(f"berlin-{day}")
        asset.exif_info = ExifInfo(
            latitude=52.52, longitude=lon, city=district, state="Berlin", country="Germany"
        )
        _names({"suburb": district, "city": "Berlin", "country": "Germany"}).name([asset])
        name = clip_location_name(asset.exif_info)
        clips.append(SimpleNamespace(location_name=name, date=f"2025-07-0{day}"))
        stops.append(RouteStop(52.52, lon, name, date(2025, 7, day)))

    assert [c.place for c in captions_for_timeline(clips, place=True)] == [
        "Berlin, Germany",
        "",
        "",
    ]
    assert location_card_moves(stops, limit=None) == [None, None, None]


def test_an_old_english_fallback_cache_entry_is_abandoned_not_reused():
    # #1947 cached an English fallback answer under a "z16-en:" cell key. #1954 drops
    # that fallback, so the stale English entry must not leak back in: the cell is
    # asked again under the new "z16-film:" key, with the real (fr) answer for this
    # cell minus its village (tests/fixtures/places/greece_platanias_fr.json). Greek's
    # genitive "Δήμος Πλατανιά" is not a name at this scale, so with no better name
    # available it is degraded to "Πλατανιά" rather than reusing the stale English cache.
    from immich_memories.db import now_db, open_store
    from immich_memories.db.tables import geocoded_places

    store = open_store()
    point = (35.512, 23.879)
    with store.begin() as connection:
        connection.execute(
            geocoded_places.insert(),
            {
                "cell": "z16-en:35.51,23.88",
                "language": "fr",
                "address": {"municipality": "Municipality of Platanias", "country": "Greece"},
                "fetched_at": now_db(),
            },
        )

    address = dict(_fixture_address("greece_platanias", "fr"))
    del address["village"]

    def fetch(_latitude: float, _longitude: float) -> dict:
        return address

    names = PlaceNames(PlaceGeocoder(store, "fr", fetch))

    assert names.localities_at([(*point, None)]) == ["Πλατανιά"]


@pytest.mark.parametrize(
    "names",
    [lambda: PlaceNames(None), lambda: _names(ConnectionError("down"))],
    ids=["off", "failing"],
)
def test_without_an_answer_the_picture_keeps_immichs_name(names):
    asset = _asset()

    names().name([asset])

    assert shown_city(asset.exif_info) == "Hoboken"


def test_an_old_district_label_is_resolved_again_from_the_cached_address():
    asset = _asset()
    asset.exif_info.place_name = "Wilrijk"
    names = _names()
    names.localities_at([(*POINT, None)])

    names.name([asset])

    assert shown_city(asset.exif_info) == "Antwerpen"


@pytest.mark.parametrize(
    "address,expected",
    [
        ({"city": "Berlin", "suburb": "Mitte"}, "Berlin"),
        ({"village": "Oldmill", "town": "Harbour"}, "Harbour"),
        ({"town": "Brookhaven", "municipality": "Wide County"}, "Brookhaven"),
        ({"city_district": "Mitte", "country": "Germany"}, "Berlin"),
        # Greek OSM boundaries have no French name; Nominatim's English fallback
        # (#1947) surfaces administrative wording a viewer should never read (#1954).
        (
            {
                "municipality": "Municipality of Platanias",
                "state_district": "Regional Unit of Chania",
                "country": "Greece",
            },
            "Platanias",
        ),
        # A Latin-script village alongside an English municipality still wins.
        ({"village": "Platanias", "municipality": "Municipality of Platanias"}, "Platanias"),
    ],
)
def test_localities_keep_their_scale_without_guessing_from_a_district(address, expected):
    asset = _asset()
    asset.exif_info.city = "Berlin"

    _names(address).name([asset])

    assert shown_city(asset.exif_info) == expected


def test_the_clip_a_location_card_and_a_caption_read_names_the_city():
    from immich_memories.generate_privacy import clip_location_name

    asset = _asset()
    _names().name([asset])

    assert clip_location_name(asset.exif_info) == "Antwerpen, Belgium"


# Real Nominatim answers for a point near Platanias, Chania (35.512, 23.879), captured
# per locale (and the product's own accept-language chain, never "en") in
# tests/fixtures/places/greece_platanias_<locale>.json (#1954, #1947). French is checked
# first per the owner's own render language, then every supported locale.
_PLATANIAS_LOCALES = ["fr", *[loc for loc in SUPPORTED_LOCALES if loc != "fr"]]


def _fixture_address(name: str, locale: str) -> dict[str, str]:
    path = Path(__file__).parent / "fixtures" / "places" / f"{name}_{locale}.json"
    return json.loads(path.read_text())["address"]


@pytest.mark.parametrize("locale", _PLATANIAS_LOCALES)
def test_a_real_address_with_a_village_names_the_village(locale):
    """A village is right there in every locale's real answer; no admin word to drop.

    Russian's real answer is two alternates joined with "/" ("Палио Герани/Палайо
    Герани"): a film label takes the first alternate only.
    """
    from immich_memories.generate_privacy import clip_location_name

    address = _fixture_address("greece_platanias", locale)
    expected_village = address["village"].split("/")[0].strip()
    asset = _asset()
    asset.exif_info.country = "Greece"

    _names(address).name([asset])

    assert shown_city(asset.exif_info) == expected_village
    label = clip_location_name(asset.exif_info, locale)
    assert label is not None
    assert label.startswith(expected_village)


@pytest.mark.parametrize("locale", _PLATANIAS_LOCALES)
def test_a_real_address_without_a_village_never_hand_declines_the_municipality(locale):
    """When the village key is missing, only English and German's own nominative

    municipality translations are usable ("Municipality of Platanias" -> "Platanias",
    "Provinz Platanias" -> "Platanias"). Every other locale's real answer is Greek's
    genitive "Δήμος Πλατανιά" ("of Platanias"): dropping "Δήμος" would leave the
    declined fragment "Πλατανιά", which is not the town's name. That must read as no
    label at this scale, keeping Immich's own city, never a guessed nominative.
    """
    address = dict(_fixture_address("greece_platanias", locale))
    del address["village"]
    asset = _asset()
    asset.exif_info.city = "Berlin"
    asset.exif_info.country = "Greece"

    _names(address).name([asset])

    expected = "Platanias" if locale in ("en", "de") else "Berlin"
    assert shown_city(asset.exif_info) == expected


@pytest.mark.parametrize("locale", _PLATANIAS_LOCALES)
def test_without_a_village_or_an_immich_city_the_degraded_municipality_still_shows(locale):
    """Owner's ruling: the native name in its correct form when the data has it,

    otherwise the stripped municipality name even if the grammar is slightly off.
    With no village key and no Immich city to fall back on, "Δήμος Πλατανιά" becomes
    "Πλατανιά" (declined, but a name beats no name at all).
    """
    address = dict(_fixture_address("greece_platanias", locale))
    del address["village"]
    asset = _asset()
    asset.exif_info.city = None
    asset.exif_info.country = "Greece"

    _names(address).name([asset])

    # English and German's real municipality answers are their own nominative
    # translation ("Municipality of Platanias", "Provinz Platanias"); every other
    # locale's real answer is the same Greek genitive "Δήμος Πλατανιά" ("of
    # Platanias"), degraded by dropping "Δήμος " and keeping the declined remainder.
    assert address["municipality"] in (
        "Municipality of Platanias",
        "Provinz Platanias",
        "Δήμος Πλατανιά",
    )
    expected = "Platanias" if locale in ("en", "de") else "Πλατανιά"
    assert shown_city(asset.exif_info) == expected


def test_a_finnish_municipality_label_falls_back_to_immichs_nominative_city():
    """#2074: Nominatim's municipality answer for Helsinki is genitive ("Helsingin
    kaupunki"), which names nothing at this scale -- Immich's own `exif.city` comes
    from GeoNames, always nominative with no admin word, so it wins instead of a
    hand-derived (and likely wrong) un-inflected guess.
    """
    address = {"municipality": "Helsingin kaupunki", "country": "Suomi"}
    asset = _asset()
    asset.exif_info.city = "Helsinki"
    asset.exif_info.country = "Finland"

    _names(address).name([asset])

    assert shown_city(asset.exif_info) == "Helsinki"


def test_the_report_keeps_the_resolved_city_as_private_as_the_source_city():
    from immich_memories.tracking import report_context

    asset = _asset()
    _names().name([asset])

    assert {"Antwerpen", "Hoboken"} <= set(report_context._asset_labels(asset))


def test_a_rules_story_is_titled_after_the_city():
    from immich_memories.analysis.stories.rule_reader import RuleStructureReader
    from immich_memories.config.models.editorial import EditorialPeopleConfig

    assets, moments, annotations = {}, {}, {}
    names = _names()
    for day in (1, 2):
        ids = []
        for n in range(6):
            taken = datetime(2022, 5, day, 10) + timedelta(minutes=n)
            asset = _asset(f"d{day}-{n}", taken=taken)
            names.name([asset])
            assets[asset.id] = asset
            annotations[asset.id] = f"{taken.isoformat()} | posing | alone"
            ids.append(asset.id)
        moments[f"M{day:02}"] = tuple(ids)
    source = SimpleNamespace(
        assets=assets,
        moment_asset_ids=moments,
        gps=dict.fromkeys(assets, POINT),
        annotations=annotations,
        audience_annotations={},
        config=SimpleNamespace(
            trips=TripsConfig(homebase_latitude=0.0, homebase_longitude=0.0),
            editorial=SimpleNamespace(people=EditorialPeopleConfig()),
            title_screens=SimpleNamespace(locale="en"),
        ),
        intent=SimpleNamespace(product="monthly_highlights"),
        case=SimpleNamespace(
            celebrated_birthday=None, ranges=(), product="monthly_highlights", people=()
        ),
        people=None,
    )

    def enrich(episodes):
        return {
            e.key: {"day": date(2022, 5, int(e.moments[0][1:])).isoformat(), "pictures": 6}
            for e in episodes
        }

    story = RuleStructureReader(source).read_story(
        None, evidence=[], enrich=enrich, record=lambda _record: None
    )
    titles = " ".join(e.title for e in story.episodes)

    assert "Antwerpen" in titles
    assert "Hoboken" not in titles


class CountingNominatim:
    """Answers like Nominatim and counts the questions that would have left the host."""

    def __init__(self, answers):
        self.answers = answers
        self.asked: list[tuple[float, float]] = []

    def __call__(self, latitude, longitude):
        self.asked.append((latitude, longitude))
        return self.answers.get((latitude, longitude))


def _at(asset_id: str, latitude: float, longitude: float):
    asset = make_asset(asset_id)
    asset.exif_info = ExifInfo(latitude=latitude, longitude=longitude, city="Hoboken")
    return asset


def test_a_second_run_asks_only_about_new_places_and_never_twice_about_nothing():
    nominatim = CountingNominatim({(51.17, 4.39): NOMINATIM})
    # WHY: the counting fetch stands in for Nominatim, the one outside host.
    first = PlaceNames(PlaceGeocoder(open_store(), "fr", nominatim))
    first.name([_at("a", 51.1682, 4.3931), _at("b", 51.1712, 4.3911), _at("c", 51.20, 3.22)])
    assert len(nominatim.asked) == 2  # one question per ~1 km cell; the second cell had nothing

    later = PlaceNames(PlaceGeocoder(open_store(), "fr", nominatim))
    later.name([_at("d", 51.1682, 4.3931), _at("e", 51.20, 3.22), _at("f", 50.50, 4.00)])

    assert len(nominatim.asked) == 3  # only the new cell
    assert (
        later.localities_at([(51.1682, 4.3931, None)])[0] == "Antwerpen"
    )  # a second surface, no new question
    assert len(nominatim.asked) == 3
