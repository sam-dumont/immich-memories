"""A French film says Chypre, not Cyprus."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from babel import Locale

from immich_memories.i18n_places import country_code, localise_country, localise_place, place_label

# Every country GeoNames' countryInfo.txt col 5 names, English short form
# (download.geonames.org/export/dump/countryInfo.txt, pulled 2026-10-05). On
# Immich 3.3 (immich-app/immich#30199) these are exactly what asset_exif.country
# holds. CS (Serbia and Montenegro) and AN (Netherlands Antilles) are defunct
# codes GeoNames still lists historically; they resolve to their living
# successor (RS, CW) rather than to themselves.
_GEONAMES_COUNTRIES = [
    ("AD", "Andorra"),
    ("AE", "United Arab Emirates"),
    ("AF", "Afghanistan"),
    ("AG", "Antigua and Barbuda"),
    ("AI", "Anguilla"),
    ("AL", "Albania"),
    ("AM", "Armenia"),
    ("AO", "Angola"),
    ("AQ", "Antarctica"),
    ("AR", "Argentina"),
    ("AS", "American Samoa"),
    ("AT", "Austria"),
    ("AU", "Australia"),
    ("AW", "Aruba"),
    ("AX", "Aland Islands"),
    ("AZ", "Azerbaijan"),
    ("BA", "Bosnia and Herzegovina"),
    ("BB", "Barbados"),
    ("BD", "Bangladesh"),
    ("BE", "Belgium"),
    ("BF", "Burkina Faso"),
    ("BG", "Bulgaria"),
    ("BH", "Bahrain"),
    ("BI", "Burundi"),
    ("BJ", "Benin"),
    ("BL", "Saint Barthelemy"),
    ("BM", "Bermuda"),
    ("BN", "Brunei"),
    ("BO", "Bolivia"),
    ("BQ", "Bonaire, Saint Eustatius and Saba"),
    ("BR", "Brazil"),
    ("BS", "Bahamas"),
    ("BT", "Bhutan"),
    ("BV", "Bouvet Island"),
    ("BW", "Botswana"),
    ("BY", "Belarus"),
    ("BZ", "Belize"),
    ("CA", "Canada"),
    ("CC", "Cocos Islands"),
    ("CD", "Democratic Republic of the Congo"),
    ("CF", "Central African Republic"),
    ("CG", "Republic of the Congo"),
    ("CH", "Switzerland"),
    ("CI", "Ivory Coast"),
    ("CK", "Cook Islands"),
    ("CL", "Chile"),
    ("CM", "Cameroon"),
    ("CN", "China"),
    ("CO", "Colombia"),
    ("CR", "Costa Rica"),
    ("CU", "Cuba"),
    ("CV", "Cabo Verde"),
    ("CW", "Curacao"),
    ("CX", "Christmas Island"),
    ("CY", "Cyprus"),
    ("CZ", "Czechia"),
    ("DE", "Germany"),
    ("DJ", "Djibouti"),
    ("DK", "Denmark"),
    ("DM", "Dominica"),
    ("DO", "Dominican Republic"),
    ("DZ", "Algeria"),
    ("EC", "Ecuador"),
    ("EE", "Estonia"),
    ("EG", "Egypt"),
    ("EH", "Western Sahara"),
    ("ER", "Eritrea"),
    ("ES", "Spain"),
    ("ET", "Ethiopia"),
    ("FI", "Finland"),
    ("FJ", "Fiji"),
    ("FK", "Falkland Islands"),
    ("FM", "Micronesia"),
    ("FO", "Faroe Islands"),
    ("FR", "France"),
    ("GA", "Gabon"),
    ("GB", "United Kingdom"),
    ("GD", "Grenada"),
    ("GE", "Georgia"),
    ("GF", "French Guiana"),
    ("GG", "Guernsey"),
    ("GH", "Ghana"),
    ("GI", "Gibraltar"),
    ("GL", "Greenland"),
    ("GM", "Gambia"),
    ("GN", "Guinea"),
    ("GP", "Guadeloupe"),
    ("GQ", "Equatorial Guinea"),
    ("GR", "Greece"),
    ("GS", "South Georgia and the South Sandwich Islands"),
    ("GT", "Guatemala"),
    ("GU", "Guam"),
    ("GW", "Guinea-Bissau"),
    ("GY", "Guyana"),
    ("HK", "Hong Kong"),
    ("HM", "Heard Island and McDonald Islands"),
    ("HN", "Honduras"),
    ("HR", "Croatia"),
    ("HT", "Haiti"),
    ("HU", "Hungary"),
    ("ID", "Indonesia"),
    ("IE", "Ireland"),
    ("IL", "Israel"),
    ("IM", "Isle of Man"),
    ("IN", "India"),
    ("IO", "British Indian Ocean Territory"),
    ("IQ", "Iraq"),
    ("IR", "Iran"),
    ("IS", "Iceland"),
    ("IT", "Italy"),
    ("JE", "Jersey"),
    ("JM", "Jamaica"),
    ("JO", "Jordan"),
    ("JP", "Japan"),
    ("KE", "Kenya"),
    ("KG", "Kyrgyzstan"),
    ("KH", "Cambodia"),
    ("KI", "Kiribati"),
    ("KM", "Comoros"),
    ("KN", "Saint Kitts and Nevis"),
    ("KP", "North Korea"),
    ("KR", "South Korea"),
    ("XK", "Kosovo"),
    ("KW", "Kuwait"),
    ("KY", "Cayman Islands"),
    ("KZ", "Kazakhstan"),
    ("LA", "Laos"),
    ("LB", "Lebanon"),
    ("LC", "Saint Lucia"),
    ("LI", "Liechtenstein"),
    ("LK", "Sri Lanka"),
    ("LR", "Liberia"),
    ("LS", "Lesotho"),
    ("LT", "Lithuania"),
    ("LU", "Luxembourg"),
    ("LV", "Latvia"),
    ("LY", "Libya"),
    ("MA", "Morocco"),
    ("MC", "Monaco"),
    ("MD", "Moldova"),
    ("ME", "Montenegro"),
    ("MF", "Saint Martin"),
    ("MG", "Madagascar"),
    ("MH", "Marshall Islands"),
    ("MK", "North Macedonia"),
    ("ML", "Mali"),
    ("MM", "Myanmar"),
    ("MN", "Mongolia"),
    ("MO", "Macao"),
    ("MP", "Northern Mariana Islands"),
    ("MQ", "Martinique"),
    ("MR", "Mauritania"),
    ("MS", "Montserrat"),
    ("MT", "Malta"),
    ("MU", "Mauritius"),
    ("MV", "Maldives"),
    ("MW", "Malawi"),
    ("MX", "Mexico"),
    ("MY", "Malaysia"),
    ("MZ", "Mozambique"),
    ("NA", "Namibia"),
    ("NC", "New Caledonia"),
    ("NE", "Niger"),
    ("NF", "Norfolk Island"),
    ("NG", "Nigeria"),
    ("NI", "Nicaragua"),
    ("NL", "The Netherlands"),
    ("NO", "Norway"),
    ("NP", "Nepal"),
    ("NR", "Nauru"),
    ("NU", "Niue"),
    ("NZ", "New Zealand"),
    ("OM", "Oman"),
    ("PA", "Panama"),
    ("PE", "Peru"),
    ("PF", "French Polynesia"),
    ("PG", "Papua New Guinea"),
    ("PH", "Philippines"),
    ("PK", "Pakistan"),
    ("PL", "Poland"),
    ("PM", "Saint Pierre and Miquelon"),
    ("PN", "Pitcairn"),
    ("PR", "Puerto Rico"),
    ("PS", "Palestinian Territory"),
    ("PT", "Portugal"),
    ("PW", "Palau"),
    ("PY", "Paraguay"),
    ("QA", "Qatar"),
    ("RE", "Reunion"),
    ("RO", "Romania"),
    ("RS", "Serbia"),
    ("RU", "Russia"),
    ("RW", "Rwanda"),
    ("SA", "Saudi Arabia"),
    ("SB", "Solomon Islands"),
    ("SC", "Seychelles"),
    ("SD", "Sudan"),
    ("SS", "South Sudan"),
    ("SE", "Sweden"),
    ("SG", "Singapore"),
    ("SH", "Saint Helena"),
    ("SI", "Slovenia"),
    ("SJ", "Svalbard and Jan Mayen"),
    ("SK", "Slovakia"),
    ("SL", "Sierra Leone"),
    ("SM", "San Marino"),
    ("SN", "Senegal"),
    ("SO", "Somalia"),
    ("SR", "Suriname"),
    ("ST", "Sao Tome and Principe"),
    ("SV", "El Salvador"),
    ("SX", "Sint Maarten"),
    ("SY", "Syria"),
    ("SZ", "Eswatini"),
    ("TC", "Turks and Caicos Islands"),
    ("TD", "Chad"),
    ("TF", "French Southern Territories"),
    ("TG", "Togo"),
    ("TH", "Thailand"),
    ("TJ", "Tajikistan"),
    ("TK", "Tokelau"),
    ("TL", "Timor Leste"),
    ("TM", "Turkmenistan"),
    ("TN", "Tunisia"),
    ("TO", "Tonga"),
    ("TR", "Turkey"),
    ("TT", "Trinidad and Tobago"),
    ("TV", "Tuvalu"),
    ("TW", "Taiwan"),
    ("TZ", "Tanzania"),
    ("UA", "Ukraine"),
    ("UG", "Uganda"),
    ("UM", "United States Minor Outlying Islands"),
    ("US", "United States"),
    ("UY", "Uruguay"),
    ("UZ", "Uzbekistan"),
    ("VA", "Vatican"),
    ("VC", "Saint Vincent and the Grenadines"),
    ("VE", "Venezuela"),
    ("VG", "British Virgin Islands"),
    ("VI", "U.S. Virgin Islands"),
    ("VN", "Vietnam"),
    ("VU", "Vanuatu"),
    ("WF", "Wallis and Futuna"),
    ("WS", "Samoa"),
    ("YE", "Yemen"),
    ("YT", "Mayotte"),
    ("ZA", "South Africa"),
    ("ZM", "Zambia"),
    ("ZW", "Zimbabwe"),
    ("CS", "Serbia and Montenegro"),
    ("AN", "Netherlands Antilles"),
]
_GEONAMES_SUCCESSOR_CODE = {"CS": "RS", "AN": "CW"}


class TestGeoNamesCountryTable:
    """Every GeoNames country name resolves to a code (Immich 3.3, #30199)."""

    @pytest.mark.parametrize(("code", "name"), _GEONAMES_COUNTRIES)
    def test_every_geonames_country_name_resolves(self, code: str, name: str) -> None:
        expected = _GEONAMES_SUCCESSOR_CODE.get(code, code)

        assert country_code(name) == expected


class TestCountryNames:
    """CLDR territory names, offline, with everything unknown left alone."""

    @pytest.mark.parametrize(
        ("english", "locale", "expected"),
        [
            ("Cyprus", "fr", "Chypre"),
            ("Belgium", "nl", "België"),
            ("Italy", "fr", "Italie"),
            ("Cyprus", "en", "Cyprus"),
            ("United States of America", "fr", "États-Unis"),
            ("United States of America", "en", "United States"),
            ("Czech Republic", "fr", "Tchéquie"),
            ("Heard & McDonald Islands", "en", Locale("en").territories["HM"]),
            ("Heard Island & McDonald Islands", "en", Locale("en").territories["HM"]),
            ("French Southern and Antarctic Lands", "en", Locale("en").territories["TF"]),
            ("Middle Earth", "fr", "Middle Earth"),
            ("Cyprus", "not-a-locale", "Cyprus"),
        ],
    )
    def test_names(self, english: str, locale: str, expected: str) -> None:
        assert localise_country(english, locale) == expected

    def test_only_the_country_part_of_a_label_moves(self) -> None:
        assert localise_place("Nicosia, Cyprus", "fr") == "Nicosia, Chypre"

    def test_a_bare_country_still_moves(self) -> None:
        assert localise_place("Cyprus", "fr") == "Chypre"

    def test_nothing_stays_nothing(self) -> None:
        assert localise_place(None, "fr") is None

    def test_a_label_is_city_then_localised_country(self) -> None:
        assert place_label("Nicosia", "Cyprus", "fr") == "Nicosia, Chypre"
        assert place_label(None, "Cyprus", "fr") == "Chypre"
        assert place_label("Nicosia", None, "fr") == "Nicosia"
        assert place_label(None, None, "fr") is None


class TestTheFilmReadsTheseNames:
    """The four places a viewer meets a country name."""

    def test_the_trip_title_localises_the_country(self) -> None:
        from immich_memories.titles._trip_titles import generate_trip_title

        title = generate_trip_title("Cyprus", date(2024, 7, 1), date(2024, 7, 10), locale="fr")

        assert "À CHYPRE" in title

    @pytest.mark.parametrize(
        ("place", "expected"),
        [
            # A ratchet render read "DEUX SEMAINES À ITALIE" (#1101).
            ("Italy", "DEUX SEMAINES EN ITALIE"),
            ("Iran", "DEUX SEMAINES EN IRAN"),
            ("Portugal", "DEUX SEMAINES AU PORTUGAL"),
            ("Mexico", "DEUX SEMAINES AU MEXIQUE"),
            ("United States", "DEUX SEMAINES AUX ÉTATS-UNIS"),
            ("Netherlands", "DEUX SEMAINES AUX PAYS-BAS"),
            ("Cyprus", "DEUX SEMAINES À CHYPRE"),
            ("Lisbon, Portugal", "DEUX SEMAINES À LISBON, PORTUGAL"),
        ],
    )
    def test_a_french_trip_title_takes_the_country_s_own_preposition(
        self, place: str, expected: str
    ) -> None:
        from immich_memories.titles._trip_titles import generate_trip_title

        title = generate_trip_title(place, date(2024, 7, 1), date(2024, 7, 14), locale="fr")

        assert title == f"{expected}, JUILLET 2024"

    def test_an_english_trip_title_keeps_in(self) -> None:
        from immich_memories.titles._trip_titles import generate_trip_title

        title = generate_trip_title("Italy", date(2024, 7, 1), date(2024, 7, 14), locale="en")

        assert title == "TWO WEEKS IN ITALY, JULY 2024"

    def test_a_clip_overlay_localises_the_country_at_home_and_abroad(self) -> None:
        from immich_memories.generate_captions import apply_location_captions
        from immich_memories.processing.assembly_config import AssemblyClip

        # A public landmark abroad, and a synthetic home a long way from it.
        away = AssemblyClip(
            path=Path("/x/a.mp4"),
            duration=3.0,
            latitude=35.17,
            longitude=33.36,
            location_name="Nicosia, Cyprus",
        )
        at_home = AssemblyClip(
            path=Path("/x/b.mp4"),
            duration=3.0,
            latitude=48.86,
            longitude=2.35,
            location_name="Lyon, France",
        )

        captioned = apply_location_captions([away, at_home], locale="fr")

        assert captioned[0].caption_location_name == "Nicosia, Chypre"
        assert captioned[1].caption_location_name == "Lyon, France"

    def test_map_pins_carry_localised_names(self) -> None:
        from immich_memories.generate_privacy import extract_trip_pins
        from immich_memories.processing.assembly_config import AssemblyClip

        clips = [
            AssemblyClip(
                path=Path("/x/a.mp4"),
                duration=3.0,
                latitude=35.17,
                longitude=33.36,
                location_name="Nicosia, Cyprus",
            )
        ]

        _locations, names = extract_trip_pins(clips, locale="fr")

        assert names == ["Nicosia, Chypre"]

    def test_a_location_card_is_titled_in_the_film_s_language(self) -> None:
        from immich_memories.processing.assembly_config import TitleScreenSettings
        from immich_memories.processing.title_divider_planner import TitleDividerPlanner

        asked: list[str] = []

        class _Generator:
            def generate_location_card_screen(self, name, lat=None, lon=None):
                asked.append(name)
                return type("Screen", (), {"path": Path("card.mp4")})()

        planner = TitleDividerPlanner(
            _Generator(),  # type: ignore[arg-type]
            TitleScreenSettings(locale="fr"),
        )
        planner.make_location_card_clip("Nicosia, Cyprus", {})

        assert asked == ["Nicosia, Chypre"]


class TestTheNominatimRequest:
    """What leaves the host when geocoding is on, and what is kept of the answer."""

    def _fetch(self, monkeypatch: pytest.MonkeyPatch, raw: dict, url: str = ""):
        asked: dict = {}

        class _Answer:
            def __init__(self) -> None:
                self.raw = raw

        class _Geolocator:
            def __init__(self, **kwargs) -> None:
                asked["client"] = kwargs

            def reverse(self, query, **kwargs):
                asked["query"] = query
                asked.update(kwargs)
                return _Answer() if raw else None

        def _limiter(call, **kwargs):
            asked["limiter"] = kwargs
            return call

        # WHY: Nominatim is the outside host, and RateLimiter would hold the test for a
        # second per call. Both are replaced; the request and the parsing are ours.
        monkeypatch.setattr("geopy.geocoders.Nominatim", _Geolocator)
        monkeypatch.setattr("geopy.extra.rate_limiter.RateLimiter", _limiter)
        from immich_memories.analysis.places.geocoder import nominatim_fetch

        return nominatim_fetch("fr", url), asked

    def test_it_asks_once_a_second_at_district_zoom_in_the_films_language(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetch, asked = self._fetch(monkeypatch, {"address": {"suburb": "Wilrijk"}})
        fetch(51.17, 4.39)

        assert asked["query"] == "51.17, 4.39"
        assert (asked["zoom"], asked["language"]) == (16, "fr")
        assert asked["limiter"]["min_delay_seconds"] >= 1
        assert asked["limiter"]["swallow_exceptions"] is False
        assert asked["client"]["timeout"] == 10
        assert asked["client"]["domain"] == "nominatim.openstreetmap.org"
        assert asked["client"]["user_agent"].startswith("immich-memories/")

    def test_a_self_hosted_nominatim_takes_the_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetch, asked = self._fetch(
            monkeypatch, {"address": {}}, url="http://nominatim.lan:8080/geo/"
        )

        assert asked["client"]["domain"] == "nominatim.lan:8080/geo"
        assert asked["client"]["scheme"] == "http"

    def test_only_the_administrative_names_are_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        raw = {
            "address": {
                "road": "Boomsesteenweg",
                "postcode": "2610",
                "suburb": "Wilrijk",
                "city": "Antwerpen",
                "country": "Belgique",
            }
        }
        fetch, _asked = self._fetch(monkeypatch, raw)

        assert fetch(51.17, 4.39) == {
            "suburb": "Wilrijk",
            "city": "Antwerpen",
            "country": "Belgique",
        }

    def test_a_coordinate_nobody_can_name_answers_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetch, _asked = self._fetch(monkeypatch, {})

        assert fetch(0.0, -30.0) is None


class TestGeocodingReachesTheCut:
    """`prepare_location_captions` is where the switch turns into better names."""

    def _params(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, geocoding: bool):
        from immich_memories.config import Config
        from immich_memories.generate import GenerationParams

        monkeypatch.setenv("HOME", str(tmp_path))
        config = Config()
        config.network.geocoding = geocoding
        config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
        config.title_screens.locale = "fr"
        return GenerationParams(
            clips=[], output_path=tmp_path / "out.mp4", config=config, add_place_overlay=True
        )

    def _clip(self):
        from immich_memories.processing.assembly_config import AssemblyClip

        # Immich names Wilrijk after the nearest GeoNames point: its neighbour Hoboken.
        return AssemblyClip(
            path=Path("/x/a.mp4"),
            duration=3.0,
            latitude=51.1682,
            longitude=4.3931,
            location_name="Hoboken, Belgium",
        )

    def _named(self, params, clip):
        from immich_memories.generate_captions import (
            locality_place_names,
            prepare_location_captions,
        )

        return prepare_location_captions(params, locality_place_names(params, [clip]))[0]

    def test_off_asks_nobody_and_keeps_immichs_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(*_args: object, **_kwargs: object):
            raise AssertionError("the default run must not build a geocoder")

        # WHY: Nominatim is the outside host; a request builder that raises proves the
        # default path never reaches it.
        monkeypatch.setattr("immich_memories.analysis.places.geocoder.nominatim_fetch", refuse)

        clip = self._named(self._params(tmp_path, monkeypatch, False), self._clip())

        assert clip.location_name == "Hoboken, Belgium"
        assert clip.caption_location_name == "Hoboken, Belgique"

    def test_on_names_the_city_in_the_films_language(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        built: list[tuple[str, str]] = []

        def fetch(language: str, url: str = ""):
            built.append((language, url))
            return lambda *_p: {"suburb": "Wilrijk", "city": "Antwerpen", "country": "Belgique"}

        # WHY: same host, answering this time.
        monkeypatch.setattr("immich_memories.analysis.places.geocoder.nominatim_fetch", fetch)

        clip = self._named(self._params(tmp_path, monkeypatch, True), self._clip())

        assert clip.location_name == "Antwerpen, Belgium"
        assert clip.caption_location_name == "Antwerpen, Belgique"
        assert built == [("fr", "")]

    @pytest.mark.parametrize("language", ["nl", "ja", "pt-BR"])
    def test_the_user_selected_language_reaches_the_geocoder(self, tmp_path, monkeypatch, language):
        from immich_memories.analysis.places.geocoder import place_geocoder_for

        requested = []

        def fetch(selected, url=""):
            requested.append(selected)
            return lambda *_: {"city": "Configured-language name"}

        monkeypatch.setattr("immich_memories.analysis.places.geocoder.nominatim_fetch", fetch)
        params = self._params(tmp_path, monkeypatch, True)
        params.config.title_screens.locale = language

        assert (
            place_geocoder_for(params.config).address(35.17, 33.36)["city"]
            == "Configured-language name"
        )
        assert requested == [language]

    def test_render_keeps_the_place_resolved_from_the_full_source_window(
        self, tmp_path, monkeypatch
    ):
        from dataclasses import replace

        from immich_memories.api.models import ExifInfo, VideoClipInfo
        from immich_memories.generate_captions import locality_place_names
        from tests.conftest import make_asset

        def refuse(*_args, **_kwargs):
            raise AssertionError("The selected clips must not reinterpret the full stay")

        monkeypatch.setattr("immich_memories.analysis.places.names.place_names_for", refuse)
        params = self._params(tmp_path, monkeypatch, True)
        asset = make_asset("city-wide-visit")
        asset.exif_info = ExifInfo(city="Mitte", country="Germany", place_name="Berlin")
        params.clips = [VideoClipInfo(asset=asset)]
        clip = replace(self._clip(), asset_id=asset.id, location_name="Mitte, Germany")

        assert locality_place_names(params, [clip])[0].location_name == "Berlin, Germany"


def test_a_chinese_or_japanese_caption_place_takes_its_own_comma():
    from immich_memories.i18n_places import place_label

    assert place_label("Tokyo", "Japan", "ja") == "Tokyo、日本"
    assert place_label("Hangzhou", "China", "zh-Hans") == "Hangzhou，中国"
    assert place_label("Seoul", "South Korea", "ko") == "Seoul, 대한민국"
