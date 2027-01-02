"""A special day is proposed only for a named occasion, and its title names only who it is about.

A birth or a birthday is the occasion only when the person it is about is recognised on that
day's pictures: a registry date alone is not an occasion (the people filter's own per-picture
rule, `sources.person_presence`).

The occasion comes from what the app already knows: a close family birth or birthday in the people
registry, or an event the day's pictures show (most of them at one place, or a day away from
home). A day with neither is never proposed, so there is no stand-in title for it. Holidays are
the holiday film's, the way a trip's dates are the trip's: never special days.
Every name and place below is made up.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import yaml

from immich_memories.analysis.special_days.occasion import (
    Born,
    Occasion,
    birthdays_on,
    close_family_births,
    occasion_of,
    with_its_occasion,
)
from immich_memories.automation.catalogue import (
    entries_from,
    load_catalogue,
    record_for,
    save_catalogue,
)
from immich_memories.automation.special_day_scan import DiscoveredDay, scan_year
from immich_memories.cli._editorial_context import with_the_days_occasion
from immich_memories.cli.generate_resolution import resolve_special_day
from immich_memories.config.loader import Config
from immich_memories.config.models.automation import TripsConfig
from immich_memories.config.models.llm import LLMConfig
from immich_memories.memory_types.date_builders import resolve_holiday
from immich_memories.people.context import load_people_prompt_context
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title
from tests.people_registry_seed import seed_people
from tests.picture_fake import PictureFake

# Synthetic coordinates: home, a park 20 km off, and somewhere 67 km due north.
_HOME = (50.0, 4.0)
_PARK = (50.18, 4.0)
_FAR = (50.6, 4.0)
_KIT_BORN = date(2021, 7, 3)
_PAT = SimpleNamespace(id="pat", name="Pat Guest")
_KIT = SimpleNamespace(id="kit", name="Kit Example")
_LOU = SimpleNamespace(id="lou", name="Lou Example")
# Kit's birth date in the registry, under the face id Immich recognises Kit by.
_KIT_BIRTH = {_KIT_BORN: (Born("Kit Example", ("kit",)),)}
_LLM = LLMConfig(enabled=True, model="fixture", base_url="http://localhost:43210/v1")


def _picture(when: datetime, where: tuple[float, float], *, city: str, people=()) -> PictureFake:
    return PictureFake(
        id=f"p-{when:%m%d%H%M}",
        file_created_at=when,
        exif_info=SimpleNamespace(
            city=city, state=None, country="Belgium", latitude=where[0], longitude=where[1]
        ),
        people=list(people),
        is_favorite=False,
        is_video=False,
        duration_seconds=None,
        llm_description="cyclists crossing a finish line",
    )


def _at(day: date, where: tuple[float, float], hours: range, *, city: str, people=()) -> list:
    return [
        _picture(
            datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC),
            where,
            city=city,
            people=people,
        )
        for hour in hours
        for minute in (0, 20, 40)
    ]


def _at_home(day: date, *, people=()) -> list:
    return _at(day, _HOME, range(9, 18), city="Hometown", people=people)


def _a_race(day: date, *, people=()) -> list:
    """A morning at home, then the afternoon at a race 20 km off."""
    return _at(day, _HOME, range(8, 9), city="Hometown") + _at(
        day, _PARK, range(10, 17), city="Racetown", people=people
    )


def _occasion(day: date, items: list, **known) -> Occasion | None:
    return occasion_of(
        day,
        items,
        births=known.get("births", {}),
        home=_HOME,
        away_km=50.0,
    )


class TestWhatADayWasTheOccasionOf:
    def test_an_ordinary_day_at_home_is_no_occasion(self) -> None:
        day = date(2021, 5, 4)

        assert _occasion(day, _at_home(day)) is None

    def test_the_day_close_family_was_born_on_is_their_birth(self) -> None:
        occasion = _occasion(_KIT_BORN, _at_home(_KIT_BORN, people=[_KIT]), births=_KIT_BIRTH)

        assert occasion == Occasion("birth", people=("Kit Example",))

    def test_a_birth_whose_baby_is_on_none_of_the_pictures_is_not_one(self) -> None:
        assert _occasion(_KIT_BORN, _at_home(_KIT_BORN, people=[_PAT]), births=_KIT_BIRTH) is None

    def test_its_anniversary_is_their_birthday_and_only_theirs(self) -> None:
        day = date(2024, 7, 3)

        occasion = _occasion(day, _at_home(day, people=[_KIT, _PAT]), births=_KIT_BIRTH)

        assert occasion == Occasion("birthday", people=("Kit Example",))

    def test_a_registry_date_alone_is_not_a_birthday(self) -> None:
        """Nobody whose birthday it is was recognised on the day: it is an ordinary day."""
        day = date(2024, 7, 3)

        assert _occasion(day, _at_home(day, people=[_PAT]), births=_KIT_BIRTH) is None

    def test_a_birthday_without_its_person_can_still_be_an_event(self) -> None:
        day = date(2024, 7, 3)

        occasion = _occasion(day, _a_race(day, people=[_PAT]), births=_KIT_BIRTH)

        assert occasion is not None and occasion.kind == "event"

    def test_only_the_people_on_the_pictures_are_whose_day_it_is(self) -> None:
        twins = {_KIT_BORN: (Born("Kit Example", ("kit",)), Born("Lou Example", ("lou",)))}

        occasion = _occasion(_KIT_BORN, _at_home(_KIT_BORN, people=[_LOU]), births=twins)

        assert occasion == Occasion("birth", people=("Lou Example",))

    def test_two_people_of_one_name_keep_one_order(self) -> None:
        for number in range(12):
            first, second = Born("Kit", (f"a{number}",)), Born("Kit", (f"b{number}",))
            births = {_KIT_BORN: (second,), _KIT_BORN.replace(year=1950): (first,)}

            assert birthdays_on(_KIT_BORN.replace(year=2040), births) == (first, second)

    def test_a_stretch_at_one_place_that_holds_the_day_is_an_event_with_its_window(self) -> None:
        day = date(2021, 5, 8)

        occasion = _occasion(day, _a_race(day))

        assert occasion is not None and occasion.kind == "event"
        assert occasion.window is not None and occasion.window[0].hour == 10

    def test_a_whole_day_away_from_home_is_an_event(self) -> None:
        day = date(2021, 5, 9)

        occasion = _occasion(day, _at(day, _FAR, range(9, 18), city="Faraway"))

        assert occasion == Occasion("event")

    def test_close_family_birth_dates_come_from_the_people_registry(self) -> None:
        store = seed_people(
            yaml.safe_dump(
                {
                    "owner": {"person_id": "owner", "name": "Sam Example", "identified": "account"},
                    "people": [
                        {"ids": ["owner"], "name": "Sam Example", "birth_date": "1980-02-02"},
                        {
                            "ids": ["kit"],
                            "name": "Kit",
                            "birth_date": _KIT_BORN.isoformat(),
                            "confirmed": {"role": "daughter", "links": []},
                        },
                        {
                            "ids": ["pat"],
                            "name": "Pat",
                            "birth_date": "2021-07-04",
                            "confirmed": {"role": "friend", "links": []},
                        },
                    ],
                },
                sort_keys=False,
            )
        )

        births = close_family_births(load_people_prompt_context(store))

        assert births == {
            _KIT_BORN: (Born("Kit", ("kit",)),),
            date(1980, 2, 2): (Born("Sam Example", ("owner",)),),
        }


class _Reader:
    """The event title's text model: records each prompt and answers one title."""

    def __init__(self, title: str = "Course cycliste") -> None:
        self.title = title
        self.prompts: list[str] = []

    def __call__(self, prompt: str, *_args, **_kwargs) -> str:
        self.prompts.append(prompt)
        return json.dumps({"event": "yes" if self.title else "no", "title": self.title})


@pytest.fixture()
def reader(monkeypatch) -> _Reader:
    answering = _Reader()
    # WHY: the event title is the scan's only text-model call.
    monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", answering)
    return answering


def _scan(assets: list, **kwargs) -> list[DiscoveredDay]:
    return scan_year(
        assets,
        llm_config=_LLM,
        home=_HOME,
        trips_config=TripsConfig(homebase_latitude=_HOME[0], homebase_longitude=_HOME[1]),
        country=kwargs.pop("country", "BE"),
        locale=kwargs.pop("locale", "fr"),
        **kwargs,
    )


class _OneStretchIsTheEvent(_Reader):
    """A reader that calls only the stretch with the birthday cake an event."""

    def __call__(self, prompt: str, *_args, **_kwargs) -> str:
        self.prompts.append(prompt)
        if "birthday cake" in prompt:
            return json.dumps({"event": "yes", "title": "Fête d'anniversaire"})
        return json.dumps({"event": "no", "title": None})


def _a_walk_then_a_party(day: date) -> list:
    """Most of the day at a park 20 km off, then the evening at home around a cake."""
    party = _at(day, _HOME, range(18, 21), city="Hometown")
    for picture in party:
        picture.llm_description = "children around a birthday cake with candles"
    return _a_race(day) + party


class TestTheEventIsTheStretchItHappenedIn:
    """#2772: a special day's film is the event the day is special for, and only that.

    The day splits into the editor's own stretches (time and place, 90 minutes). The reader is
    asked about each one a film could be cut from, with that stretch's facts alone; the
    stretch it calls an event is the window, its title and its film.
    """

    def test_the_party_after_the_walk_is_the_day_its_title_and_its_window(
        self, monkeypatch
    ) -> None:
        answering = _OneStretchIsTheEvent()
        monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", answering)
        day = date(2021, 5, 8)

        found = _scan(_a_walk_then_a_party(day))

        assert [(entry.title, entry.window) for entry in found] == [
            (
                "Fête d'anniversaire",
                (datetime(2021, 5, 8, 18, 0, tzinfo=UTC), datetime(2021, 5, 8, 20, 40, tzinfo=UTC)),
            )
        ]
        assert found[0].window_photos == 9

    def test_one_question_per_stretch_a_film_could_be_cut_from_each_with_its_own_facts(
        self, monkeypatch
    ) -> None:
        answering = _OneStretchIsTheEvent()
        monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", answering)

        _scan(_a_walk_then_a_party(date(2021, 5, 8)))

        # The morning at home (three pictures) is too little to film; the walk and the party
        # are asked about, each on its own.
        assert len(answering.prompts) == 2
        walk, party = answering.prompts
        assert "birthday cake" not in walk and "Racetown" in walk
        assert "birthday cake" in party and "Racetown" not in party

    def test_a_day_none_of_whose_stretches_was_an_event_is_not_kept(self, monkeypatch) -> None:
        answering = _OneStretchIsTheEvent()
        monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", answering)

        assert _scan(_a_race(date(2021, 5, 8))) == []

    def test_two_events_in_a_day_keep_the_one_with_more_pictures_and_say_so(
        self, reader, caplog
    ) -> None:
        with caplog.at_level("INFO"):
            found = _scan(_a_walk_then_a_party(date(2021, 5, 8)))

        assert [entry.window_photos for entry in found] == [21]
        assert "another stretch was an event too" in caplog.text


class TestTheScan:
    def test_only_days_with_an_occasion_are_proposed(self, reader) -> None:
        ordinary = [_at_home(date(2021, 5, n)) for n in (3, 4, 5, 6)]
        race = _a_race(date(2021, 5, 8), people=[_PAT])

        found = _scan([p for day in ordinary for p in day] + race)

        assert [(entry.day, entry.title) for entry in found] == [
            (date(2021, 5, 8), "Course cycliste")
        ]
        assert found[0].occasion is not None and found[0].occasion.kind == "event"

    def test_an_events_title_is_asked_with_nobody_named(self, reader) -> None:
        _scan(_a_race(date(2021, 5, 8), people=[_PAT]))

        assert len(reader.prompts) == 1
        assert "Pat" not in reader.prompts[0]
        assert "Racetown" in reader.prompts[0] and "finish line" in reader.prompts[0]
        assert "French" in reader.prompts[0]

    def test_an_events_title_naming_someone_on_the_pictures_drops_the_day(self, reader) -> None:
        reader.title = "La course de Pat"

        assert _scan(_a_race(date(2021, 5, 8), people=[_PAT])) == []

    def test_a_stretch_the_reader_calls_an_ordinary_day_is_not_proposed(self, monkeypatch) -> None:
        """A stretch at one place is not always an event: an afternoon of play at home holds the
        day too. The reader says which, and "no" (title null, as small models send it) drops
        the day rather than titling it "A day of play"."""
        # WHY: the event title is the scan's only text-model call.
        monkeypatch.setattr(
            "immich_memories.analysis.special_days.event_title._ask",
            lambda *_a, **_k: '{"event": "no", "title": null}',
        )

        found = _scan(_a_race(date(2021, 5, 8)))

        assert found == []

    def test_an_event_the_reader_cannot_be_asked_about_is_recorded_unjudged(
        self, monkeypatch
    ) -> None:
        def unreachable(*_a, **_k):
            raise ConnectionError("down")

        # WHY: the reader being unreachable is the subject; the HTTP layer is not.
        monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", unreachable)

        found = _scan(_a_race(date(2021, 5, 8)))

        assert [(entry.judged, entry.unjudged_because) for entry in found] == [
            (False, "the reader failed (ConnectionError)")
        ]

    def test_a_birthday_names_its_person_and_nobody_else_without_a_model_call(self, reader) -> None:
        day = date(2024, 7, 3)

        found = _scan(_at_home(day, people=[_KIT, _PAT]), births=_KIT_BIRTH)

        assert [(entry.day, entry.title) for entry in found] == [(day, "Anniversaire de Kit")]
        assert reader.prompts == []

    def test_a_birth_names_each_person_by_first_name_in_the_install_language(self, reader) -> None:
        twins = (Born("Kit Example", ("kit",)), Born("Lou Example", ("lou",)))

        found = _scan(_at_home(_KIT_BORN, people=[_KIT, _LOU]), births={_KIT_BORN: twins})

        assert [(entry.day, entry.title) for entry in found] == [
            (_KIT_BORN, "Naissance de Kit et Lou")
        ]
        assert found[0].locale == "fr"
        assert found[0].occasion == Occasion("birth", people=("Kit Example", "Lou Example"))

    def test_an_install_that_titles_full_names_gets_full_names(self, reader) -> None:
        day = date(2024, 7, 3)

        found = _scan(_at_home(day, people=[_KIT]), births=_KIT_BIRTH, first_names=False)

        assert [entry.title for entry in found] == ["Anniversaire de Kit Example"]

    def test_a_holiday_is_the_holiday_films_whatever_its_pictures(self, reader) -> None:
        """Christmas at home, with no country calendar at all: the holiday film's own day."""
        christmas = date(2021, 12, 25)

        assert _scan(_at_home(christmas), country="XX") == []

    def test_an_event_on_a_holiday_belongs_to_the_holiday_film(self, reader) -> None:
        fathers_day = resolve_holiday("fathers_day", 2021, country="BE")

        assert _scan(_a_race(fathers_day)) == []
        assert reader.prompts == []

    def test_the_households_own_holidays_and_skipped_dates_are_kept_out(self, reader) -> None:
        saint_nicholas, skipped = date(2021, 12, 6), date(2021, 5, 8)

        found = _scan(
            _a_race(saint_nicholas) + _a_race(skipped),
            household_holidays=("12-06: Saint Nicholas",),
            extra_holidays=("05-08",),
        )

        assert found == []

    def test_an_occasion_a_film_cannot_be_cut_from_is_dropped(self, reader, caplog) -> None:
        burst = _at(_KIT_BORN, _HOME, range(9, 10), city="Hometown", people=[_KIT])[:2]

        with caplog.at_level("INFO"):
            found = _scan(burst, births=_KIT_BIRTH)

        assert found == []
        assert "2021-07-03, a birth, dropped for want of material to film" in caplog.text

    def test_a_day_counts_its_pictures_not_the_files_they_are_stored_in(self, reader) -> None:
        """A shared album stores a curated picture twice: the camera's file and a smaller copy,
        same name, same instant. Each picture counts once."""
        from immich_memories.api.models import AssetType

        pictures, copies = _at_home(_KIT_BORN, people=[_KIT]), _at_home(_KIT_BORN, people=[_KIT])
        for original, copy in zip(pictures, copies, strict=True):
            for file, pixels in ((original, 4000), (copy, 2048)):
                file.type = AssetType.IMAGE
                file.original_file_name = f"IMG_{original.id}.HEIC"
                file.width = file.height = pixels
            copy.id = f"copy-{original.id}"

        found = _scan(pictures + copies, births=_KIT_BIRTH)

        assert [entry.photos for entry in found] == [len(pictures)]

    def test_days_a_trip_owns_are_never_proposed(self, reader) -> None:
        trip = [
            p
            for n in range(10, 15)
            for p in _at(date(2021, 8, n), _FAR, range(9, 18), city="Faraway")
        ]

        assert _scan(trip) == []

    def test_without_a_model_events_are_not_named_and_the_year_keeps_its_few(self) -> None:
        birthday = date(2021, 3, 9)

        found = scan_year(
            _a_race(date(2021, 5, 8))
            + _at_home(birthday, people=[_PAT])
            + _at_home(_KIT_BORN, people=[_KIT]),
            llm_config=None,
            home=_HOME,
            reader="rules",
            per_year=1,
            country="BE",
            locale="en",
            births={
                **_KIT_BIRTH,
                date(1990, 3, 9): (Born("Pat Example", ("pat",)),),
            },
        )

        assert [(entry.title, entry.occasion.kind) for entry in found if entry.occasion] == [
            ("The birth of Kit", "birth")
        ]


class TestTheCatalogue:
    def test_the_occasion_survives_the_trip_through_the_catalogue(self) -> None:
        row = DiscoveredDay(
            day=_KIT_BORN,
            title="Naissance de Kit",
            subtitle="",
            what="",
            photos=8,
            window=None,
            run_start=datetime(2021, 7, 3, 9, tzinfo=UTC),
            run_end=datetime(2021, 7, 3, 16, tzinfo=UTC) + timedelta(minutes=1),
            locale="fr",
            occasion=Occasion("birth", people=("Kit",)),
        )
        save_catalogue([record_for(row)])

        assert entries_from(load_catalogue())[0].occasion == Occasion("birth", people=("Kit",))
        params = resolve_special_day(_KIT_BORN, "special_day")
        assert params is not None
        assert params["title_locale"] == "fr"
        assert params["occasion"] == {"kind": "birth", "people": ["Kit"]}

    def test_a_row_from_before_occasions_still_reads(self) -> None:
        save_catalogue([{"day": "2021-05-08", "title": "Race day", "photos": 40}])

        assert entries_from(load_catalogue())[0].occasion is None


class TestTheFilmTitle:
    _RANGE = DateRange(start=datetime(2024, 7, 3), end=datetime(2024, 7, 3, 23, 59))

    def _title(
        self, locale: str, params: dict, *, ask=lambda **_kwargs: None, clips=(), translator=None
    ) -> tuple:
        return resolve_film_title(
            enabled=True,
            title_override=params["title"],
            subtitle_override=params.get("subtitle", ""),
            clips=list(clips),
            config=Config(
                tier="full",
                llm={"enabled": True, "model": "fixture"},
                title_screens={"locale": locale},
            ),
            memory_type="special_day",
            date_range=self._RANGE,
            person_names=[],
            memory_preset_params={"day": date(2024, 7, 3), **params},
            ask=ask,
            subtitle_reader=translator,
        )

    def test_a_row_written_in_the_films_language_is_its_title(self) -> None:
        title, _subtitle, source = self._title(
            "fr", {"title": "Anniversaire de Kit", "title_locale": "fr"}
        )

        assert title == "Anniversaire de Kit"
        assert source is not None and source.value == "occasion"

    def test_a_birthday_in_another_language_is_named_again_by_the_app(self) -> None:
        def no_model(**_kwargs):
            raise AssertionError("a birthday's title never goes to the model")

        params = {
            "title": "Anniversaire de Kit",
            "title_locale": "fr",
            "occasion": {"kind": "birthday", "people": ["Kit Example"]},
        }

        title, _subtitle, _source = self._title("en", params, ask=no_model)

        assert title == "Kit's birthday"

    def test_a_birthday_retitled_by_hand_in_the_films_language_keeps_its_title(self) -> None:
        params = {
            "title": "Kit turns three",
            "title_locale": "en",
            "occasion": {"kind": "birthday", "people": ["Kit Example"]},
        }

        title, _subtitle, _source = self._title("en", params)

        assert title == "Kit turns three"

    def test_an_event_translation_hears_of_nobody_from_the_pictures(self) -> None:
        from tests.test_catalogue_translation import Reader

        # WHY: collect both translation prompts at the model boundary.
        reader = Reader("Cycling race", "", back_title="Course cycliste", back_subtitle="")
        guest = SimpleNamespace(asset=SimpleNamespace(people=[_PAT], exif_info=None))
        params = {"title": "Course cycliste", "title_locale": "fr", "occasion": {"kind": "event"}}
        title, _, source = self._title("en", params, clips=[guest], translator=lambda: reader)
        assert (title, source) == ("Cycling race", "model")
        prompt, check = reader.prompts
        assert "Course cycliste" in prompt
        assert "Cycling race" in check
        assert "Pat" not in prompt and "Pat" not in check

    def test_an_event_without_a_translation_keeps_its_town_and_date(self) -> None:
        clip = SimpleNamespace(
            asset=SimpleNamespace(
                people=[],
                exif_info=SimpleNamespace(city="Racetown", state=None, country="Belgium"),
                local_taken_at=datetime(2024, 7, 3, 12),
            )
        )
        params = {"title": "Course cycliste", "title_locale": "fr", "occasion": {"kind": "event"}}

        title, _subtitle, _source = self._title("en", params, clips=[clip])

        assert title == "Racetown, 3 July 2024"


class TestARowFromBeforeOccasions:
    """A row an older scan wrote has no occasion record; the film reads it from its pictures."""

    def _read(self, params: dict, items: list) -> dict:
        return with_its_occasion(params, items, births=_KIT_BIRTH, home=_HOME, away_km=50.0)

    def _title(self, locale: str, params: dict, title: str | None) -> str | None:
        def no_model(**_kwargs):
            raise AssertionError("a birth's title never goes to the model")

        resolved, _subtitle, _source = resolve_film_title(
            enabled=None,
            title_override=title,
            clips=[],
            config=Config(title_screens={"locale": locale}),
            memory_type="special_day",
            date_range=DateRange(
                start=datetime.combine(params["day"], datetime.min.time()),
                end=datetime.combine(params["day"], datetime.max.time()),
            ),
            person_names=[],
            memory_preset_params=params,
            ask=no_model,
        )
        return resolved

    def test_an_old_english_row_on_a_birth_day_is_titled_as_the_birth(self) -> None:
        row = {"day": _KIT_BORN, "title": "First Moments", "subtitle": "", "title_locale": "en"}

        params = self._read(row, _at_home(_KIT_BORN, people=[_KIT]))

        assert params["occasion"] == {"kind": "birth", "people": ["Kit Example"]}
        assert self._title("fr", params, "First Moments") == "Naissance de Kit"
        assert self._title("en", params, "First Moments") == "The birth of Kit"

    def test_a_day_the_catalogue_never_held_is_titled_by_its_birthday(self) -> None:
        day = date(2024, 7, 3)
        uncatalogued = {"day": day, "title": "", "subtitle": ""}

        params = self._read(uncatalogued, _at_home(day, people=[_KIT]))

        assert self._title("fr", params, None) == "Anniversaire de Kit"

    def test_a_birthday_whose_person_is_not_on_the_pictures_is_not_read_into_the_row(self) -> None:
        day = date(2024, 7, 3)
        row = {"day": day, "title": "Garden party", "title_locale": "en"}

        params = self._read(row, _at_home(day, people=[_PAT]))

        assert "occasion" not in params
        assert self._title("en", params, "Garden party") == "Garden party"

    def test_an_event_a_person_curated_keeps_its_title_on_a_birthday(self) -> None:
        day = date(2024, 7, 3)
        curated = {"day": day, "title": "The party", "event_id": "evt-1", "title_locale": "en"}

        params = self._read(curated, _at_home(day, people=[_KIT]))

        assert "occasion" not in params
        assert self._title("en", params, "The party") == "The party"

    def test_a_recorded_occasion_is_never_read_again(self) -> None:
        row = {"day": _KIT_BORN, "title": "Course cycliste", "occasion": {"kind": "event"}}

        params = self._read(row, _at_home(_KIT_BORN, people=[_KIT]))

        assert params["occasion"] == {"kind": "event"}

    def test_a_typed_title_still_wins_over_the_birth(self) -> None:
        row = {"day": _KIT_BORN, "title": "First Moments", "occasion": {"kind": "birth"}}
        row["occasion"]["people"] = ["Kit Example"]

        assert self._title("en", row, "Our first day") == "Our first day"

    def test_the_run_reads_the_birth_from_the_people_registry(self) -> None:
        seed_people(
            {
                "owner": {"person_id": "owner", "name": "Sam Example", "identified": "account"},
                "people": [
                    {"ids": ["owner"], "name": "Sam Example"},
                    {
                        "ids": ["kit"],
                        "name": "Kit Example",
                        "birth_date": _KIT_BORN.isoformat(),
                        "confirmed": {"role": "daughter", "links": []},
                    },
                ],
            }
        )
        pictures = _at_home(_KIT_BORN, people=[_KIT])

        params = with_the_days_occasion(
            "special_day", {"day": _KIT_BORN, "title": "First Moments"}, (pictures, None), Config()
        )

        assert params is not None
        assert params["occasion"] == {"kind": "birth", "people": ["Kit Example"]}

    def test_other_films_are_left_as_they_came(self) -> None:
        given = {"day": _KIT_BORN}

        assert with_the_days_occasion("on_this_day", given, ([], None), Config()) is given


def test_an_outing_takes_its_known_event_title_without_a_text_reader(tmp_path):
    from immich_memories.analysis.events.records import Event, name_by_owner
    from immich_memories.db import open_store
    from immich_memories.tracks.film import RecordedOutings
    from immich_memories.tracks.library import TrackLibrary
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import LAT, LON, START, gpx
    from tests.tracks.test_film import assets

    store = open_store()
    library = TrackLibrary(tmp_path / "tracks", store=store)
    course = loop(32, kmh=8)
    library.add(gpx(course, sport="rowing"), "outing.gpx")
    pictures = assets(course, 24)
    span = (START.replace(tzinfo=None), course[-1].time.replace(tzinfo=None))
    name_by_owner(store, Event(*span), "Island Cup", [p.id for p in pictures], span)

    [day] = scan_year(
        pictures,
        home=(LAT, LON),
        llm_config=None,
        reader="rules",
        tracks=RecordedOutings(library),
        judgments=store,
    )
    assert day.title == "Island Cup · 2024"
    assert day.window == (START, course[-1].time)
    [saved] = entries_from([record_for(day)])
    assert saved.occasion.kind == "outing"
    assert saved.title == day.title


def test_a_named_picture_event_keeps_its_day_and_a_declined_one_can_still_be_an_outing(
    tmp_path, reader
):
    from immich_memories.tracks.film import RecordedOutings
    from immich_memories.tracks.library import TrackLibrary
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import gpx
    from tests.tracks.test_film import assets

    library = TrackLibrary(tmp_path / "tracks")
    course = loop(24)
    library.add(gpx(course), "outing.gpx")
    pictures = assets(course, 18)
    tracks = RecordedOutings(library)
    [existing] = _scan(pictures)
    assert existing.occasion.kind == "event"
    assert _scan(pictures, tracks=tracks) == [existing]
    reader.title = ""
    [day] = _scan(pictures, tracks=tracks)
    assert day.occasion.kind == "outing"
