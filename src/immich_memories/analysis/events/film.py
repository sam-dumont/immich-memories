"""A film's event: its pictures as outings, their cameras and places, put to `recognise`.

Only a film of one outing is titled by one: every day it shows must be the same event, so a
festival's three days are one and a month is none.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from operator import itemgetter
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx
from babel.languages import get_official_languages

from immich_memories.analysis.events.finder import Finding, Outing, find_event
from immich_memories.analysis.events.groups import around_their_signs, has_place, outings_in
from immich_memories.analysis.events.recognise import (
    Group,
    Lookup,
    event_title,
    recognise,
    revisit_recording,
    tidy,
)
from immich_memories.analysis.events.records import (
    READER,
    Event,
    event_of,
    events_by_picture,
    festival_around,
    join,
    keep_event,
    may_search,
    pause,
)
from immich_memories.analysis.events.search import (
    USER_AGENT,
    DuckDuckGo,
    SearchUnavailable,
    read_page,
)
from immich_memories.analysis.events.signs import SignPicture, shows_an_event
from immich_memories.analysis.events.sport import captions_of, sport_shown
from immich_memories.analysis.events.start_signs import StartSign, places_on_start_signs
from immich_memories.analysis.events.venues import recorded_venue, signed_venue, venue_fallback
from immich_memories.analysis.events.words import (
    SMALL_WORDS,
    is_town,
    plain,
    town_spellings,
    town_words,
    words_of,
)
from immich_memories.analysis.places.home_radius import home_of
from immich_memories.analysis.places.names import shown_city
from immich_memories.analysis.preparation.document_ocr import document_ocr_port
from immich_memories.api.immich import ImmichAPIError
from immich_memories.db import now_db, open_store
from immich_memories.home_country import home_town
from immich_memories.i18n import resolve_film_locale
from immich_memories.i18n_places import country_code
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.events import event_kind, event_shot

if TYPE_CHECKING:
    from immich_memories.analysis.events.recording import Recording
    from immich_memories.analysis.preparation.document_ocr import OcrTextOf
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config
    from immich_memories.db import Store

logger = logging.getLogger(__name__)

_DAYS_IN_AN_OUTING = 4
# A picture added later was taken during the event, or this close to it.
_MARGIN = timedelta(minutes=30)
# At home: no outing's picture. A race two streets away still is one.
_HOME_DEGREES = 0.003
# A neighbouring town needs a picture that shows an event.
_EVENT_REQUIRED_DEGREES = 0.03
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
# Words of a sign looked up as another name of the town.
_WORDS_LOOKED_UP = 15
# Belgium's signs and sites follow its regions; elsewhere the country's own languages do.
_REGION_LANGUAGES = {"Flanders": ("nl",), "Wallonia": ("fr",), "Brussels Capital": ("fr", "nl")}


def event_reader(
    clips: Sequence[Any],
    pool: Iterable[Any] | None,
    config: Config,
    client: Any,
    private: bool,
    *,
    recording: Recording | None = None,
    model_titles: bool | None = None,
) -> Callable[[], str | None] | None:
    """`event_of_film`, asked only when the title needs it. A private film never says where or
    at what anybody was."""
    if private:
        return None
    if model_titles is not None:
        titles = config.title_screens.model_copy(update={"llm_titles": model_titles})
        config = config.model_copy(update={"title_screens": titles})
    return lambda: event_of_film(
        clips,
        pool or (),
        config=config,
        client=client,
        store=open_store(config),
        recording=recording,
    )


def event_of_film(
    clips: Sequence[Any],
    pool: Iterable[Any],
    *,
    config: Config,
    client: Any,
    store: Store,
    recording: Recording | None = None,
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
            recording=recording,
        )
    except Exception as error:  # noqa: BLE001 - WHY: a title fact must not fail the whole run
        logger.warning("The film's event was not worked out: %s", type(error).__name__)
        return None
    by_owner, title = event_in_store(
        {asset.id: asset.local_taken_at.date() for asset in shown},
        store,
        locale=resolve_film_locale(config.title_screens.locale),
    )
    if not title and not by_owner and len(days) == 1:
        title = venue_fallback(
            events_by_picture(store, [a.id for a in shown]).values(),
            resolve_film_locale(config.title_screens.locale),
        )
    if unasked and title is None and not by_owner:
        # Once a film, and only for one it leaves without a name: the search is on, so its owner
        # expects one.
        logger.warning("The event search gave this film no answer: %s", unasked[0])
    return title


def is_one_outing(days: Collection[date]) -> bool:
    """Whether a film of these days can be of one event: a festival's few days, not two Sundays."""
    return bool(days) and (max(days) - min(days)).days < _DAYS_IN_AN_OUTING


def event_in_store(
    shown: Mapping[str, date], store: Store, *, locale: str = "en"
) -> tuple[bool, str | None]:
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
    name = next(iter(named.values()))
    if (
        len(days) == 1
        and not by_owner
        and any(known[key].asked_about.get("multiple_dates") for key in named)
    ):
        from immich_memories.i18n import written_day

        return False, f"{event_title(name, ())} · {written_day(min(days), locale, year=True)}"
    return by_owner, event_title(name, {day.year for day in days})


def _work_out(
    assets: Mapping[str, Asset],
    *,
    config: Config,
    client: Any,
    store: Store,
    unasked: list[str],
    recording: Recording | None = None,
) -> None:
    """Works out the events of these pictures. `unasked` gets why a search that is switched on
    could not be made or gave no answer."""
    signs = _Signs(
        client,
        _household_people(store),
        HouseholdCameras.around(assets.values(), client),
        captions_of(store, assets),
    )
    lookup = _lookup_for(config, store, unasked)
    point = home_of(config.trips)
    home = _Home(*point, home_town(config) if lookup else None) if point else None
    if lookup and (home is None or home.town is None):
        unasked.append("it needs a home base Immich can name")
        lookup = None
    if lookup and home:
        # outings_in drops these pictures. Keep their place names private on every outing.
        at_home = (a for a in assets.values() if home.is_near(a))
        home = replace(home, other_names=_towns(at_home, limit=None))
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
        _group(outing, signs, home if lookup else None, recording)
        for outing in around_their_signs(unsettled, signs.showing_an_event)
    ]
    _name_groups(groups, signs, assets, config, store, lookup)


def _previous_findings(
    store: Store, groups: Sequence[Group]
) -> Iterator[tuple[Group, Event | None]]:
    """Resolve the old links before a new reading can change them. Outings split from one
    earlier result keep its search wait, but only one can write back to the original row."""
    ordered = sorted(groups, key=lambda group: -group.evidence)
    previous = [event_of(store, g.asset_ids, g.span, g.place) for g in ordered]
    shared = Counter(event.id for event in previous if event)
    used: set[str] = set()
    for group, known in zip(ordered, previous, strict=True):
        if known and shared[known.id] > 1 and known.source != "owner":
            key = uuid4().hex if known.id in used else known.id
            used.add(known.id)
            known = replace(known, id=key, starts_at=group.span[0], ends_at=group.span[1])
        yield group, known


def _name_groups(
    groups: Sequence[Group],
    signs: _Signs,
    assets: Mapping[str, Asset],
    config: Config,
    store: Store,
    lookup: Lookup | None,
) -> None:
    """Combine the two readings on this machine after choosing safe public query fields."""
    from immich_memories.analysis.events.picture_signs import local_reader, read_banners

    reader = local_reader(config) if any(group.evidence for group in groups) else None

    def read(key: str) -> tuple[str, ...]:
        return reader(key) if reader and signs.is_the_households(assets[key]) else ()

    # The outings with the most pictures of an event first: they are the ones worth a search.
    for group, known in _previous_findings(store, groups):
        # An outing worked out a moment ago may have named a festival's other day.
        if around := festival_around(store, group.span, group.place):
            join(store, around, group.asset_ids, group.span)
            continue
        # Resolve public query fields before the second reading. No new words leave here.
        if reader and group.evidence:
            group = replace(group, signs=read_banners(group.signs, read))
        finding = recognise(store, group, known, lookup)
        if not finding.shown and (facts := signed_venue(group)):
            keep_event(store, replace(finding, asked_about={**finding.asked_about, **facts}))


def _still_open(
    store: Store, outing: tuple[Asset, ...], lookup: Lookup | None
) -> tuple[Asset, ...]:
    """The pictures the store does not settle. New ones taken during a settled event join it."""
    ids = tuple(asset.id for asset in outing)
    span, place = _span(outing), _middle(outing)
    known = revisit_recording(store, event_of(store, ids, span, place))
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
    """A newer reader can try the pictures while a web search still has to wait."""
    reader = known.asked_about.get("reader", 0)
    if isinstance(reader, int) and reader < READER:
        return True
    return lookup is not None and known.owes_a_search(known.asked_about, now_db())


class _Signs:
    """Reads a picture's signs through Immich, and tells whose picture it is."""

    def __init__(
        self,
        client: Any,
        household: set[str],
        cameras: HouseholdCameras,
        captions: Mapping[str, str],
    ) -> None:
        self._client = client
        self._household = household
        self._read: OcrTextOf | None = document_ocr_port(client)
        self._cameras = cameras
        self.captions = captions
        # Where each place read on a sign is.
        self.places: dict[str, tuple[float, float]] = {}

    @property
    def can_be_read(self) -> bool:
        """Whether this Immich gives the text on pictures. Without it nothing is worked out, so
        an upgrade still finds what the signs say."""
        return self._read is not None

    def of(self, asset: Asset) -> SignPicture:
        text = self._read(asset.id, True) if self._read else None
        own = self.is_the_households(asset)
        return SignPicture(
            asset.id,
            _clock(asset),
            tuple((text or "").splitlines()),
            proves=bool(text) and own,
            shows=event_shot(self.captions.get(asset.id, "")) if own else None,
            captioned=bool(self.captions.get(asset.id)),
            crowd_at=_crowd_at(self.captions.get(asset.id, "")) if own else None,
        )

    def along(self, assets: Sequence[Asset]) -> tuple[SignPicture, ...]:
        """Read every picture. Only two of them may show the name."""
        return tuple(self.of(asset) for asset in assets)

    def showing_an_event(self, assets: Sequence[Asset]) -> set[str]:
        return {picture.asset_id for picture in self.along(assets) if picture.is_of_an_event}

    def kind_of_event(self, assets: Iterable[Asset]) -> tuple[str, ...]:
        """The word most captions of these pictures have for an event, if any."""
        said = Counter(
            kind for a in assets if (kind := event_kind(self.captions.get(a.id, ""))) is not None
        )
        return tuple(word for word, _n in said.most_common(1))

    def other_names(self, pictures: Sequence[SignPicture], towns: Sequence[str]) -> list[str]:
        """What these signs call the towns in another language, by Immich's own list of places."""
        if not (towns and shows_an_event(pictures)):
            return []
        known, called = town_words(towns), {plain(town) for town in towns}
        said = Counter(
            word
            for picture in pictures
            if picture.proves and any(str(picture.taken.year) in line for line in picture.lines)
            for word in {word for line in picture.lines for word in words_of(line)}
            if len(word) > 3
            and word.isalpha()
            and not (word in SMALL_WORDS or is_town(word, known))
        )
        likely = sorted(said, key=lambda word: (-said[word], word))[:_WORDS_LOOKED_UP]
        return [word.capitalize() for word in likely if self._first_place(word) in called]

    def _first_place(self, word: str) -> str | None:
        try:
            found = self._client.search_places(word)
        except (ImmichAPIError, httpx.HTTPError, OSError):
            return None
        return plain(found[0].name) if found else None

    def is_the_households(self, asset: Asset) -> bool:
        if any(person.id in self._household for person in asset.people):
            return True
        camera = asset.exif_info.model if asset.exif_info else None
        return self._cameras.is_own(camera, asset.local_taken_at.date())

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


def _position(asset: Asset) -> tuple[float, float] | None:
    exif = asset.exif_info
    if exif is None or exif.latitude is None or exif.longitude is None:
        return None
    return exif.latitude, exif.longitude


@dataclass(frozen=True)
class _Home:
    """Where home is, so that nothing about it is ever sent."""

    latitude: float
    longitude: float
    town: str | None
    other_names: tuple[str, ...] = ()

    def distance(self, at: tuple[float, float]) -> float:
        return max(abs(at[0] - self.latitude), abs(at[1] - self.longitude) / 1.5)

    def is_near(self, asset: Asset) -> bool:
        at = _position(asset)
        return at is not None and self.distance(at) <= _HOME_DEGREES

    def may_be_named(self, name: str, at: tuple[float, float]) -> bool:
        """Exclude home by position and by every spelling of its names."""
        names = {self.town or "", *self.other_names}
        if self.distance(at) <= _HOME_DEGREES:
            return False
        # The sign reader ignores short words, even when one is the whole town name.
        spellings = town_spellings(name.strip())
        if any(spellings & town_spellings(town.strip()) for town in names):
            return False
        called_home = town_words(names)
        return not any(is_town(word, called_home) for word in town_words({name}))

    def has(self, asset: Asset) -> bool:
        """Whether nothing about where this picture was taken may be sent."""
        exif = asset.exif_info
        return self.is_near(asset) or (exif is not None and exif.city == self.town)


def _public_sign_places(
    start: StartSign, signs: _Signs, home: _Home | None, track: Recording | None
) -> tuple[str, ...]:
    """The recording takes priority, including when a home endpoint was withheld."""
    if home is None or start.pictures < _PICTURES_TO_SEND or (track and track.places):
        return ()
    return tuple(name for name in start.places if home.may_be_named(name, signs.places[name]))


_CROWD = re.compile(r"\b(?:crowd|group|pack|peloton)\b", re.IGNORECASE)


def _crowd_at(caption: str) -> str | None:
    return event_kind(caption) if _CROWD.search(caption) else None


def participant_crowd(sport: str, captions: Iterable[str]) -> bool:
    """Several pictures of a group doing the recorded sport can corroborate an annual event."""
    groups = (c for c in captions if _CROWD.search(c))
    return bool(sport) and sport_shown(groups) == sport


def _group(
    assets: Sequence[Asset], signs: _Signs, home: _Home | None, recording: Recording | None = None
) -> Group:
    read, middle = signs.along(assets), _middle(assets)
    people = tuple({person.name for asset in assets for person in asset.people if person.name})
    start = (
        places_on_start_signs(read, lambda word: signs.place(word, middle), people)
        if middle
        else StartSign()
    )
    track = recording if recording and any(a.id in recording.pictures for a in assets) else None
    ends = _recorded_towns(track, assets)
    towns = tuple(dict.fromkeys((*ends, *_towns(assets))))
    group = Group(
        asset_ids=tuple(asset.id for asset in assets),
        span=_span(assets),
        signs=read,
        towns=(*towns, *signs.other_names(read, towns)),
        people=people,
        places=start.places,
        place=_origin(track) or middle,
        endpoints=ends,
        sport=track.sport if track else "",
        metres=track.metres if track else 0.0,
        participant_crowd=_crowd(track, signs, assets),
    )
    outing = _outing(assets, home, track, evidence=bool(group.evidence))
    if outing is None:
        return group
    outing = replace(
        outing,
        local_start=track.local_start if track else None,
        metres=track.metres if track else None,
        sport=group.sport or sport_shown(signs.captions.get(asset.id, "") for asset in assets),
        signs=signs.kind_of_event(assets),
        places=_public_sign_places(start, signs, home, track),
    )
    return replace(group, outing=outing)


def _crowd(track: Recording | None, signs: _Signs, assets: Sequence[Asset]) -> bool:
    if track is None:
        return False
    return participant_crowd(
        track.sport,
        (
            signs.captions.get(a.id, "")
            for a in assets
            if a.id in track.pictures and signs.is_the_households(a)
        ),
    )


def _origin(track: Recording | None) -> tuple[float, float] | None:
    if track is None or track.line is None:
        return None
    return float(track.line.latitudes[0]), float(track.line.longitudes[0])


def _recorded_towns(track: Recording | None, assets: Sequence[Asset]) -> tuple[str, ...]:
    if not track:
        return ()
    if track.places:
        return tuple(dict.fromkeys(name for name, _ in track.places))
    return tuple(
        dict.fromkeys(name for a in track.endpoints(assets) if (name := shown_city(a.exif_info)))
    )


def _span(assets: Sequence[Asset]) -> tuple[datetime, datetime]:
    return _clock(assets[0]), _clock(assets[-1])


def _clock(asset: Asset) -> datetime:
    """When it was taken, on its own clock."""
    return asset.local_taken_at.replace(tzinfo=None)


def _public_ends(
    assets: Sequence[Asset],
    track: Recording | None,
    home: _Home,
    home_towns: set[str],
    away: Sequence[Asset],
    evidence: bool,
) -> tuple[str, ...]:
    if track and track.places:
        places = track.places
    else:
        endpoints = track.endpoints(assets) if track else (assets[0], assets[-1])
        places = tuple(
            (town, at)
            for a in endpoints
            if a in away and (town := shown_city(a.exif_info)) and (at := _position(a))
        )
    ends = [(n, at) for n, at in places if n not in home_towns and home.may_be_named(n, at)]
    if not evidence and any(home.distance(at) <= _EVENT_REQUIRED_DEGREES for _, at in ends):
        return ()
    return tuple(dict.fromkeys(name for name, _ in ends))


def _outing(
    assets: Sequence[Asset],
    home: _Home | None,
    track: Recording | None = None,
    *,
    evidence: bool = False,
) -> Outing | None:
    """What a search may be told: public towns away from home, the date and the languages."""
    if not assets or home is None or home.town is None:
        return None
    placed = [a for a in assets if has_place(a)]
    at_home = [a for a in placed if home.has(a)]
    home_towns = {home.town, *_towns(at_home, limit=None)}
    away = [a for a in placed if not home.has(a)]
    towns = _public_ends(assets, track, home, home_towns, away, evidence)
    if not towns or not away:
        return None
    region, languages = _spoken_at(away)
    site = recorded_venue(track, languages[0] if languages else "en")
    at = _origin(track)
    if not site or not at or not home.may_be_named(site, at):
        site = ""
    elif not evidence and home.distance(at) <= _EVENT_REQUIRED_DEGREES:
        return None
    return Outing(
        _clock(assets[0]),
        towns,
        region,
        languages,
        venue=site,
        also_called=_also_called(away, towns),
    )


def _towns(assets: Iterable[Asset], *, limit: int | None = 5) -> tuple[str, ...]:
    """The towns pictures were taken in, the shown name and Immich's own, most used first."""
    counted: Counter[str] = Counter()
    for asset in assets:
        exif = asset.exif_info
        names = (shown_city(exif), exif.city if exif else None)
        counted.update(name for name in dict.fromkeys(names) if name)
    return tuple(name for name, _n in counted.most_common(limit))


def _also_called(assets: Iterable[Asset], towns: Collection[str]) -> tuple[str, ...]:
    """Immich's own name of each town a picture shows under a translated one."""
    said = ((shown_city(a.exif_info), a.exif_info.city) for a in assets if a.exif_info)
    return tuple(
        dict.fromkeys(own for shown, own in said if own and shown in towns and own != shown)
    )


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
    points = [at for a in assets if (at := _position(a))]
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
    """A search can verify a name on a sign even without a model to pick one."""
    provider = config.network.event_search
    if provider == "off":
        return None
    model = _model_for_search(config)
    asked = 0
    until: float | None = None

    def find(outing: Outing) -> Finding | None:
        nonlocal asked, until
        if not (model or outing.banner_names or outing.course_pairs or outing.venue):
            unasked.append("no banner name and no language model to read the results")
            return None
        if asked >= _SEARCHED_A_FILM:
            return None
        if not may_search(store, provider, now_db()):
            unasked.append("it asks nothing more for now")
            return None
        asked += 1
        until = until or time.monotonic() + _LOOKUP_SECONDS
        try:
            return _find(outing, config, until)
        except _ReaderUnavailable as error:
            unasked.append(str(error))
            raise
        except SearchUnavailable as error:
            pause(store, provider, now_db() + error.pause)
            unasked.append(str(error))
            raise

    return Lookup(provider, find)


def _model_for_search(config: Config) -> bool:
    return bool(config.title_screens.llm_titles and config.llm.enabled and config.llm.model)


def _find(outing: Outing, config: Config, until: float) -> Finding:
    def ask(prompt: str) -> str:
        return ask_the_reader(config, prompt, _left(until))

    with httpx.Client(timeout=_ANSWER_SECONDS, headers={"User-Agent": USER_AGENT}) as client:
        finding = find_event(
            outing,
            search=DuckDuckGo(client, until=until),
            # One slow page is a page that can't be read; the others may still prove the name.
            read=lambda url: read_page(client, url, until=_at_most(_ANSWER_SECONDS, until)),
            ask=ask if _model_for_search(config) else None,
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


class _ReaderUnavailable(SearchUnavailable):
    """The local picker failed without a refusal from the web service."""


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
        raise _ReaderUnavailable(f"the reader gave no answer ({type(error).__name__})") from error
