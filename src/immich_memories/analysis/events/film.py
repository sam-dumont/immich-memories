"""A film's event: its pictures as outings, their cameras and places, put to `recognise`.

Only a film of one outing is titled by one: every day it shows must be the same event, so a
festival's three days are one and a month is none.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from operator import itemgetter
from typing import TYPE_CHECKING, Any

import httpx
from babel.languages import get_official_languages

from immich_memories.analysis.events.finder import Finding, Outing, find_event
from immich_memories.analysis.events.groups import around_their_signs, has_place, outings_in
from immich_memories.analysis.events.recognise import (
    Group,
    Lookup,
    event_title,
    event_words,
    recognise,
    tidy,
)
from immich_memories.analysis.events.records import (
    Event,
    event_of,
    events_by_picture,
    festival_around,
    join,
    may_search,
    pause,
)
from immich_memories.analysis.events.search import (
    USER_AGENT,
    DuckDuckGo,
    SearchUnavailable,
    read_page,
)
from immich_memories.analysis.events.signs import SignPicture, words_by_picture
from immich_memories.analysis.events.sport import captions_of, sport_shown
from immich_memories.analysis.events.start_signs import StartSign, places_on_start_signs
from immich_memories.analysis.events.words import is_town, plain, town_words
from immich_memories.analysis.places.home_radius import home_of
from immich_memories.analysis.places.names import shown_city
from immich_memories.analysis.preparation.document_ocr import document_ocr_port
from immich_memories.api.immich import ImmichAPIError
from immich_memories.db import now_db, open_store
from immich_memories.home_country import home_town
from immich_memories.i18n_places import country_code

if TYPE_CHECKING:
    from immich_memories.analysis.preparation.document_ocr import OcrTextOf
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config
    from immich_memories.db import Store

logger = logging.getLogger(__name__)

# A camera the household uses took pictures on this many different days.
_HOUSEHOLD_CAMERA_DAYS = 20
_DAYS_IN_AN_OUTING = 4
# A picture added later was taken during the event, or this close to it.
_MARGIN = timedelta(minutes=30)
# Enough to see an outing's signs; a busier one is read evenly across it.
_PICTURES_READ = 200
# At home: no outing's picture. A race two streets away still is one.
_HOME_DEGREES = 0.003
# A town this close to home, or named like one that is, is never sent.
_NEAR_HOME_DEGREES = 0.03
# What one film may ask, and for how long in all: a film never waits long for a name.
_SEARCHED_A_FILM = 3
_LOOKUP_SECONDS = 60.0
_ANSWER_SECONDS = 10.0
# A place on a start sign this close to the pictures is one the course goes by.
_ALONG_THE_COURSE_DEGREES = 0.6
# Its other places are within a race's reach. Somebody's first name is a hamlet on some continent.
_IN_REACH_DEGREES = 5.0
# A runner's name may be two villages. Before places leave the house, more than one picture has them.
_PICTURES_TO_SEND = 2
# Belgium's signs and sites follow its regions; elsewhere the country's own languages do.
_REGION_LANGUAGES = {"Flanders": ("nl",), "Wallonia": ("fr",), "Brussels Capital": ("fr", "nl")}


def event_reader(
    clips: Sequence[Any], pool: Iterable[Any] | None, config: Config, client: Any, private: bool
) -> Callable[[], str | None] | None:
    """`event_of_film`, asked only when the title needs it. A private film never says where or
    at what anybody was."""
    if private:
        return None
    return lambda: event_of_film(
        clips, pool or (), config=config, client=client, store=open_store(config)
    )


def event_of_film(
    clips: Sequence[Any], pool: Iterable[Any], *, config: Config, client: Any, store: Store
) -> str | None:
    """The title of the one event this film shows ("Oakford Trail · 2024"), or None. What it
    works out is kept, so the next film of these pictures reads it and asks nobody."""
    shown = [asset for clip in clips if (asset := _asset(clip)) is not None]
    days = {asset.local_taken_at.date() for asset in shown}
    if not is_one_outing(days):
        return None
    around = [a for item in pool if (a := _asset(item)) and a.local_taken_at.date() in days]
    unasked: list[str] = []
    try:
        _work_out(
            {a.id: a for a in (*shown, *around)},
            config=config,
            client=client,
            store=store,
            unasked=unasked,
        )
    except Exception as error:  # noqa: BLE001 - WHY: a title fact must not fail the whole run
        logger.warning("The film's event was not worked out: %s", type(error).__name__)
        return None
    by_owner, title = event_in_store(
        {asset.id: asset.local_taken_at.date() for asset in shown}, store
    )
    if unasked and title is None and not by_owner:
        # Once a film, and only for one it leaves without a name: the search is on, so its owner
        # expects one.
        logger.warning("The event search gave this film no answer: %s", unasked[0])
    return title


def is_one_outing(days: Collection[date]) -> bool:
    """Whether a film of these days can be of one event: a festival's few days, not two Sundays."""
    return bool(days) and (max(days) - min(days)).days < _DAYS_IN_AN_OUTING


def event_in_store(shown: Mapping[str, date], store: Store) -> tuple[bool, str | None]:
    """Whether the owner has named or cleared the event of these pictures, each with its day, and
    the title it now gives: one name, on every day and on most of the pictures."""
    known = events_by_picture(store, shown)
    by_owner = any(event.source == "owner" for event in known.values())
    named = {asset_id: event.shown for asset_id, event in known.items() if event.shown}
    days = set(shown.values())
    one_event = (
        len(set(named.values())) == 1
        and is_one_outing(days)
        and {shown[asset_id] for asset_id in named} == days
        and len(named) * 2 > len(shown)
    )
    if not one_event:
        return by_owner, None
    return by_owner, event_title(next(iter(named.values())), {day.year for day in days})


def _work_out(
    assets: Mapping[str, Asset], *, config: Config, client: Any, store: Store, unasked: list[str]
) -> None:
    """Works out the events of these pictures. `unasked` gets why a search that is switched on
    could not be made or gave no answer."""
    signs = _Signs(client, _household_people(store))
    lookup = _lookup_for(config, store, unasked)
    point = home_of(config.trips)
    home = _Home(*point, home_town(config) if lookup else None) if point else None
    if lookup and (home is None or home.town is None):
        unasked.append("it needs a home base Immich can name")
        lookup = None
    outings = outings_in(
        assets.values(),
        of_the_household=signs.is_the_households,
        at_home=home.is_near if home else lambda _asset: False,
    )
    unsettled = [left for outing in outings if (left := _still_open(store, outing, lookup))]
    if not signs.can_be_read:
        if lookup:
            unasked.append("this Immich doesn't give the text on pictures")
        return
    groups = [
        _group(outing, signs, home if lookup else None, store)
        for outing in around_their_signs(unsettled, signs.event_words)
    ]
    # The outings with the most event words first: they are the ones worth a search.
    for group in sorted(groups, key=lambda group: -group.evidence):
        # An outing worked out a moment ago may have named a festival's other day.
        if around := festival_around(store, group.span, group.place):
            join(store, around, group.asset_ids, group.span)
        else:
            known = event_of(store, group.asset_ids, group.span, group.place)
            recognise(store, group, known, lookup)


def _still_open(
    store: Store, outing: tuple[Asset, ...], lookup: Lookup | None
) -> tuple[Asset, ...]:
    """The pictures the store does not settle. New ones taken during a settled event join it."""
    ids = tuple(asset.id for asset in outing)
    span, place = _span(outing), _middle(outing)
    known = event_of(store, ids, span, place)
    stands = known is not None and (known.source == "owner" or known.status == "proven")
    if not stands and (festival := festival_around(store, span, place)):
        join(store, festival, ids, span)
        return ()
    if known is None:
        return outing
    held = events_by_picture(store, ids)
    new = [asset for asset in outing if asset.id not in held]
    if not stands and (new or _may_ask_again(known, lookup)):
        return outing
    first, last = known.starts_at - _MARGIN, known.ends_at + _MARGIN
    during = [asset for asset in new if first <= _clock(asset) <= last]
    if during:
        join(store, known, [asset.id for asset in during], _span(during))
    return tuple(asset for asset in new if asset not in during)


def _may_ask_again(known: Event, lookup: Lookup | None) -> bool:
    return lookup is not None and known.owes_a_search(known.asked_about, now_db())


class _Signs:
    """Reads a picture's signs through Immich, and tells whose picture it is."""

    def __init__(self, client: Any, household: set[str]) -> None:
        self._client = client
        self._household = household
        self._read: OcrTextOf | None = document_ocr_port(client)
        self._cameras: dict[str, bool] = {}
        # Where each place read on a sign is.
        self.places: dict[str, tuple[float, float]] = {}

    @property
    def can_be_read(self) -> bool:
        """Whether this Immich gives the text on pictures. Without it nothing is worked out, so
        an upgrade still finds what the signs say."""
        return self._read is not None

    def of(self, asset: Asset) -> SignPicture:
        text = self._read(asset.id, True) if self._read else None
        return SignPicture(
            asset.id,
            _clock(asset),
            tuple((text or "").splitlines()),
            proves=bool(text) and self.is_the_households(asset),
        )

    def along(self, assets: Sequence[Asset]) -> tuple[SignPicture, ...]:
        """An outing's signs, read evenly across it."""
        step = max(1, -(-len(assets) // _PICTURES_READ))
        return tuple(self.of(asset) for asset in assets[::step])

    def event_words(self, assets: Sequence[Asset]) -> dict[str, frozenset[str]]:
        read = words_by_picture(self.along(assets))
        return {asset_id: event_words(words) for asset_id, words in read.items()}

    def is_the_households(self, asset: Asset) -> bool:
        if any(person.id in self._household for person in asset.people):
            return True
        camera = asset.exif_info.model if asset.exif_info else None
        if not camera:
            return False
        if camera not in self._cameras:
            self._cameras[camera] = self._used_often(camera)
        return self._cameras[camera]

    def place(self, word: str, near: tuple[float, float]) -> tuple[str, bool] | None:
        """The place of this name closest to the pictures, by Immich's own list, and whether it is
        close enough to be on the way."""
        try:
            found = self._client.search_places(word)
        except (ImmichAPIError, httpx.HTTPError, OSError):
            return None
        called = [
            (max(abs(p.latitude - near[0]), abs(p.longitude - near[1])), p)
            for p in found
            if plain(p.name) == word
        ]
        if not called:
            return None
        away, place = min(called, key=itemgetter(0))
        if away > _IN_REACH_DEGREES:
            return None
        self.places[place.name] = (place.latitude, place.longitude)
        return place.name, away <= _ALONG_THE_COURSE_DEGREES

    def _used_often(self, camera: str) -> bool:
        days: set[date] = set()
        page: int | None = 1
        while page and len(days) < _HOUSEHOLD_CAMERA_DAYS:
            found = self._client.search_metadata(camera_model=camera, page=page, size=1000)
            days |= {asset.local_taken_at.date() for asset in found.all_assets}
            page = int(found.next_page) if found.next_page else None
        return len(days) >= _HOUSEHOLD_CAMERA_DAYS


@dataclass(frozen=True)
class _Home:
    """Where home is, so that nothing about it is ever sent."""

    latitude: float
    longitude: float
    town: str | None

    def is_near(self, asset: Asset, degrees: float = _HOME_DEGREES) -> bool:
        exif = asset.exif_info
        return (
            exif is not None
            and exif.latitude is not None
            and exif.longitude is not None
            and abs(exif.latitude - self.latitude) <= degrees
            and abs(exif.longitude - self.longitude) <= degrees * 1.5
        )

    def may_be_named(self, name: str, at: tuple[float, float]) -> bool:
        """Whether a place read on a sign may be sent: not the home town, nor one beside home."""
        apart = max(abs(at[0] - self.latitude), abs(at[1] - self.longitude) / 1.5)
        called_home = town_words({self.town or ""})
        return apart > _NEAR_HOME_DEGREES and not any(
            is_town(word, called_home) for word in town_words({name})
        )

    def has(self, asset: Asset) -> bool:
        """Whether nothing about where this picture was taken may be sent."""
        exif = asset.exif_info
        return self.is_near(asset, _NEAR_HOME_DEGREES) or (
            exif is not None and exif.city == self.town
        )


def _group(assets: Sequence[Asset], signs: _Signs, home: _Home | None, store: Store) -> Group:
    read, middle = signs.along(assets), _middle(assets)
    people = tuple({person.name for asset in assets for person in asset.people if person.name})
    start = (
        places_on_start_signs(read, lambda word: signs.place(word, middle), people)
        if middle
        else StartSign()
    )
    outing = _outing(assets, home)
    if outing is not None:
        outing = replace(
            outing,
            sport=sport_shown(captions_of(store, (asset.id for asset in assets))),
            places=tuple(
                name
                for name in start.places
                if start.pictures >= _PICTURES_TO_SEND
                and home
                and home.may_be_named(name, signs.places[name])
            ),
        )
    return Group(
        asset_ids=tuple(asset.id for asset in assets),
        span=_span(assets),
        signs=read,
        towns=_towns(assets),
        people=people,
        places=start.places,
        place=middle,
        outing=outing,
    )


def _span(assets: Sequence[Asset]) -> tuple[datetime, datetime]:
    return _clock(assets[0]), _clock(assets[-1])


def _clock(asset: Asset) -> datetime:
    """When it was taken, on its own clock."""
    return asset.local_taken_at.replace(tzinfo=None)


def _outing(assets: Sequence[Asset], home: _Home | None) -> Outing | None:
    """What a search may be told: public towns away from home, the date and the languages."""
    if home is None or home.town is None:
        return None
    placed = [a for a in assets if has_place(a)]
    at_home = [a for a in placed if home.has(a)]
    home_towns = {home.town, *_towns(at_home)}
    away = [a for a in placed if not home.has(a)]
    towns = tuple(town for town in _towns(away) if town not in home_towns)
    if not towns:
        return None
    region, languages = _spoken_at(away)
    return Outing(_clock(assets[0]), towns, region, languages)


def _towns(assets: Iterable[Asset]) -> tuple[str, ...]:
    """The towns pictures were taken in, the shown name and Immich's own, most used first."""
    counted: Counter[str] = Counter()
    for asset in assets:
        exif = asset.exif_info
        counted.update({name for name in (shown_city(exif), exif.city if exif else None) if name})
    return tuple(name for name, _n in counted.most_common(5))


def _spoken_at(assets: Sequence[Asset]) -> tuple[str, tuple[str, ...]]:
    """The country and the languages its event pages are written in."""
    where = Counter((a.exif_info.country, a.exif_info.state) for a in assets if a.exif_info)
    country, state = where.most_common(1)[0][0]
    code = country_code(country or "")
    if code is None:
        return "wt", ("en",)
    spoken = _REGION_LANGUAGES.get(state or "") or get_official_languages(code, de_facto=True)
    return code.lower(), spoken[:2] or ("en",)


def _middle(assets: Iterable[Asset]) -> tuple[float, float] | None:
    points = [
        (e.latitude, e.longitude)
        for a in assets
        if (e := a.exif_info) and e.latitude is not None and e.longitude is not None
    ]
    if not points:
        return None
    return sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)


def _asset(item: Any) -> Asset | None:
    """The picture behind a clip or itself; None for one with no picture."""
    return getattr(item, "asset", item)


def _household_people(store: Store) -> set[str]:
    from immich_memories.analysis.special_days.occasion import close_family_roles
    from immich_memories.people.context import load_people_prompt_context

    people = load_people_prompt_context(store)
    return {
        face
        for person_id in close_family_roles(people)
        for face in (person_id, *people[person_id].person_ids)
    }


def _lookup_for(config: Config, store: Store, unasked: list[str]) -> Lookup | None:
    """The search and the reader as one question, or None while either is off. `unasked` gets why
    a question had no answer."""
    provider = config.network.event_search
    if provider == "off":
        return None
    if not (config.llm.enabled and config.llm.model):
        unasked.append("it needs a language model")
        return None
    asked = 0
    until: float | None = None

    def find(outing: Outing) -> Finding | None:
        nonlocal asked, until
        if asked >= _SEARCHED_A_FILM:
            return None
        if not may_search(store, provider, now_db()):
            unasked.append("it asks nothing more for now")
            return None
        asked += 1
        until = until or time.monotonic() + _LOOKUP_SECONDS
        try:
            return _find(outing, config, until)
        except SearchUnavailable as error:
            pause(store, provider, now_db() + error.pause)
            unasked.append(str(error))
            raise

    return Lookup(provider, find)


def _find(outing: Outing, config: Config, until: float) -> Finding:
    with httpx.Client(timeout=_ANSWER_SECONDS, headers={"User-Agent": USER_AGENT}) as client:
        finding = find_event(
            outing,
            search=DuckDuckGo(client, until=until),
            # One slow page is a page that can't be read; the others may still prove the name.
            read=lambda url: read_page(client, url, until=_at_most(_ANSWER_SECONDS, until)),
            ask=lambda prompt: ask_the_reader(config, prompt, _left(until)),
        )
    if finding.name:
        finding.name = tidy(finding.name, outing.towns)
    return finding


def _at_most(seconds: float, until: float) -> float:
    """The end of one step of a lookup that ends at `until`."""
    return time.monotonic() + min(seconds, _left(until))


def _left(until: float) -> float:
    left = until - time.monotonic()
    if left <= 0:
        raise SearchUnavailable("it took too long")
    return left


def ask_the_reader(config: Config, prompt: str, seconds: float) -> str:
    """The reader's answer, its retries included in `seconds`."""
    from immich_memories.analysis.llm.query import query_llm

    try:
        return asyncio.run(
            asyncio.wait_for(
                query_llm(
                    prompt,
                    config.llm,
                    temperature=0.0,
                    max_tokens=300,
                    timeout_seconds=int(_LOOKUP_SECONDS),
                    response_format={"type": "json_object"},
                ),
                seconds,
            )
        )
    except Exception as error:  # noqa: BLE001 - WHY: no reader is no answer, whatever broke
        raise SearchUnavailable(f"the reader gave no answer ({type(error).__name__})") from error
