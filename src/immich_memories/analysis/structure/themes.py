"""Themes: what the captions of a film's period keep coming back to, for a passage of the film.

A film runs in date order. Now and then it can stop at one subject and look back over a few weeks
of it. Which subjects there are is counted from what preparation wrote down, never asked: words
that keep being said of the same pictures, on several days, are one subject. The pictures around
them in the same outing belong to it without the word, and a fact read from the picture itself
counts where this library ties it to those words. Likeness decides nothing but variety.

A wrong picture costs more than a missing one, so a theme shows its surest pictures. Few or none
is a normal answer: words alone prove little, as every room has a table and a floor, so what a
theme shows must have been taken outside or be one activity.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from itertools import accumulate, chain, pairwise

import numpy as np

from immich_memories.analysis.reading.episode_block import HEAD_SILENT_VALUES
from immich_memories.analysis.reading.event_families import Point, km_between
from immich_memories.analysis.structure.group_material import Theme
from immich_memories.analysis.structure.theme_words import MOSTLY

__all__ = ["Seen", "ThemeSearch"]

# Two words are tied when their pictures are the same ones this many times more than by chance.
_TIED = 5.0
# A thing seen at fewer separate moments is an event, which the dates of the film already tell; and
# the fewest pictures that are more than a few of them.
_MOMENTS, _FEWEST = 3, 7
# A subject is worth stopping at from this share of the period's strongest one, which the film may
# show already without a passage.
_STRONG = 0.25
# One outing: pictures this close in time and place (km).
_OUTING, _WALK = timedelta(hours=1), 1.0
# What parts two moments of a film: a pause of this share of its period, no longer than a night.
_PAUSE, _NIGHT = 1 / 12, timedelta(hours=6)
# The extra pictures the largest group of a film takes, a wall, and one to spare: a theme looks back
# for this many and shows no more.
_FULL = 12
# How far a theme looks back from its last shot, as shares of the film's period: the shortest that
# has enough. A film this short (days) is one stretch, and may look back over all of it.
_BACK, _SHORT = (1 / 52, 1 / 26, 1 / 12, 1 / 6), 45
# The shots of the film that move into one passage: more would empty the dates around it.
_SHOTS = 4
# The pictures of one outing the film shows once a passage has some: more, and it is that day again.
_OF_ONE_OUTING = 2


@dataclass(frozen=True, slots=True)
class Seen:
    """A picture of the film's period as a theme reads it: the words that may name what it shows,
    and the labels read from the picture itself. One that `stays` can't move: it shares its screen,
    or opens the film."""

    asset_id: str
    taken: datetime
    words: frozenset[str]
    facts: Mapping[str, str] = field(default_factory=dict)
    at: Point | None = None
    shot: bool = False
    stays: bool = False

    @property
    def labels(self) -> frozenset[str]:
        place = self.facts.get("location", "")
        said = {
            f"{name}={label}"
            for name, label in self.facts.items()
            if name in ("activity", "venue") and label not in HEAD_SILENT_VALUES | _UNSAID
        }
        return frozenset(said | {f"{label} {place}" for label in said if place})


_UNSAID = frozenset({"", "other", "undetermined"})


@dataclass(frozen=True, slots=True)
class _Subject:
    """Some words and their pictures, the surest known as such, and how much of a theme it is."""

    words: tuple[str, ...]
    sure: Mapping[int, float]
    worth: float


@dataclass(frozen=True, slots=True)
class _Offer:
    """What a passage about a subject would show. The more its pictures are of one kind, the more
    it is worth."""

    theme: Theme
    sure: frozenset[int]
    worth: float

    @property
    def shown(self) -> set[str]:
        """Every picture it may show, at any of its places."""
        return {key for place in self.theme.places for key in (*place.shots, *place.extras)}


class ThemeSearch:
    """The subjects of a period, counted once, and what a passage about each can show, asked again
    as pictures are looked at."""

    def __init__(self, pictures: Iterable[Seen]) -> None:
        rows = sorted(pictures, key=lambda row: (row.taken, row.asset_id))
        self._rows = rows
        self._outing = _outings([(row.taken, row.at) for row in rows])
        self._moment = _separate([row.taken for row in rows])
        self._members = defaultdict[int, list[int]](list)
        for n, outing in enumerate(self._outing):
            self._members[outing].append(n)
        self._told = Counter(self._outing[n] for n, row in enumerate(rows) if row.shot)
        self._saying = _where(row.words for row in rows)
        self._labelled = _where(row.labels for row in rows)
        self._prints: dict[int, np.ndarray] = {}
        self._refused: frozenset[int] = frozenset()
        subjects = self._subjects()
        self._strong = [one for one in subjects if one.worth >= _STRONG * subjects[0].worth]
        self._offers: list[_Offer | None] = [None] * len(self._strong)
        self._asked = False
        # Every picture known to be about each theme of the last answer, in the same order.
        self.about: tuple[frozenset[str], ...] = ()

    def themes(
        self, prints: Mapping[str, np.ndarray], refused: Collection[str] = ()
    ) -> tuple[Theme, ...]:
        """The themes that the film has a shot of, the strongest first, each about something else
        than the ones before it: with the scene prints known so far, and without the pictures that
        may not be shown."""
        known = {
            n: prints[row.asset_id] for n, row in enumerate(self._rows) if row.asset_id in prints
        }
        gone = frozenset(n for n, row in enumerate(self._rows) if row.asset_id in refused)
        news = (known.keys() ^ self._prints.keys()) | (gone ^ self._refused)
        self._prints, self._refused = known, gone
        for number, subject in enumerate(self._strong):
            if not self._asked or news & subject.sure.keys():
                self._offers[number] = self._offer(subject)
        self._asked = True
        themes: list[_Offer] = []
        for offer in sorted(
            filter(None, self._offers), key=lambda one: (-one.worth, one.theme.shots)
        ):
            if any(self._same(offer, other) for other in themes):
                continue
            themes.append(offer)
        self.about = tuple(frozenset(self._rows[n].asset_id for n in one.sure) for one in themes)
        return tuple(replace(one.theme, strength=one.worth / themes[0].worth) for one in themes)

    def _same(self, one: _Offer, other: _Offer) -> bool:
        """Whether two are about one thing, so that a film has a passage about one of them at most:
        their pictures are as tied as the words of a subject are, or one picture is in both."""
        both = len(one.sure & other.sure)
        return bool(one.shown & other.shown) or (
            both >= _FEWEST
            and _odds(both, len(one.sure), len(other.sure), len(self._rows)) >= _TIED
        )

    def _subjects(self) -> list[_Subject]:
        tied = self._tied()
        groups = {tuple(sorted(group)) for word in sorted(tied) if (group := _held(word, tied))}
        found = [self._subject(words) for words in sorted(groups)]
        return sorted((s for s in found if s.worth > 0), key=lambda s: (-s.worth, s.words))

    def _moments(self, numbers: Collection[int]) -> int:
        """At how many separate moments they were taken."""
        return len({self._moment[n] for n in numbers})

    def _tied(self) -> dict[str, dict[str, int]]:
        """The words each word is tied to, with the pictures they share."""
        words = {w: ids for w, ids in self._saying.items() if self._moments(ids) >= _MOMENTS}
        tied: dict[str, dict[str, int]] = {}
        for word, ids in words.items():
            beside = Counter(w for n in sorted(ids) for w in sorted(self._rows[n].words))
            tied[word] = {
                other: both
                for other, both in beside.items()
                if other != word
                and other in words
                and self._moments(ids & words[other]) >= _MOMENTS
                and _odds(both, len(ids), len(words[other]), len(self._rows)) >= _TIED
            }
        return tied

    def _subject(self, words: tuple[str, ...]) -> _Subject:
        said = Counter(n for word in words for n in self._saying[word])
        spoken = set(said)
        for ids in self._labelled.values():
            if self._moments(ids & spoken) >= _MOMENTS and len(ids & spoken) >= MOSTLY * len(ids):
                said.update(ids)
        self._join_outings(said)
        speaks = self._speaking(words, said)
        sure = {n: speaks[n] for n, times in said.items() if times > 1 and speaks[n] > 0}
        gathers = self._gathers(spoken)
        enough = len(sure) >= _FEWEST and self._moments(sure) >= _MOMENTS
        return _Subject(words, sure, len(sure) * math.log(gathers) if enough and gathers > 1 else 0)

    def _join_outings(self, said: Counter[int]) -> None:
        """An outing mostly about it is about it from its first such picture to its last."""
        hits = defaultdict[int, list[int]](list)
        for n in sorted(said):
            hits[self._outing[n]].append(n)
        for outing, inside in hits.items():
            members = self._members[outing]
            if len(inside) >= _MOMENTS and len(inside) >= MOSTLY * len(members):
                said.update(n for n in members if inside[0] <= n <= inside[-1])

    def _speaking(self, words: tuple[str, ...], said: Collection[int]) -> dict[int, float]:
        """How strongly all that is known of each picture speaks for the subject; 0 for one whose
        labels say it more than its caption does, as a label is easily read wrong.

        A word or label speaks as many times as it comes with the subject's own words more often
        than by chance: one that is only rare says nothing."""
        named = [n for n in said if len(self._rows[n].words & set(words)) >= MOSTLY * len(words)]
        share = len(named) / len(self._rows)
        inside = Counter(one for n in named for one in self._rows[n].words | self._rows[n].labels)
        everywhere = self._saying | self._labelled

        def speaks(one: str) -> float:
            return math.log((inside[one] + 1) / (len(everywhere[one]) * share + 1))

        speaking = dict[int, float]()
        for n in said:
            written = math.fsum(speaks(word) for word in sorted(self._rows[n].words))
            # The labels are one reading of the picture, said in several ways.
            labelled = max((speaks(label) for label in self._rows[n].labels), default=0.0)
            speaking[n] = written + labelled if written > labelled else 0.0
        return speaking

    def _gathers(self, spoken: Collection[int]) -> float:
        """How many times more than by chance a picture beside one of it, in the same outing, is
        of it too: a beach fills its outings, a chair is just there."""
        share = len(spoken) / len(self._rows)
        inside = Counter(self._outing[n] for n in spoken)
        beside = sum(n * (len(self._members[outing]) - 1) for outing, n in inside.items())
        alike = sum(n * (n - 1) for n in inside.values())
        return (alike + 1) / (beside + 1 / share) / share

    def _offer(self, subject: _Subject) -> _Offer | None:
        """What a passage about it can show, at the best place in the film and at another one."""
        ordered = sorted(subject.sure.keys() - self._refused)
        choices = [
            self._behind(last, ordered, subject.sure)
            for last in ordered
            if self._rows[last].shot and not self._rows[last].stays
        ]
        # The place with the most to show and, of those that have as much, with the surest.
        choices.sort(
            key=lambda one: (
                -len(one[1]),
                -len(one[0]),
                -math.fsum(subject.sure[n] for n in chain.from_iterable(one)),
            )
        )
        places = [
            (theme, alike)
            for one in choices
            if (theme := self._theme(*one))
            and (alike := self._of_one_kind([*one[0], *one[1]])) >= MOSTLY
        ]
        if not places:
            return None
        best, alike = places[0]
        other = next((one for one, _ in places if not set(one.shots) & set(best.shots)), None)
        return _Offer(replace(best, or_else=other), frozenset(subject.sure), subject.worth * alike)

    def _theme(self, shots: Sequence[int], extras: Sequence[int]) -> Theme | None:
        shown = [*shots, *extras]
        if len(shown) < _FEWEST or self._moments(shown) < _MOMENTS:
            return None
        return Theme(
            tuple(self._rows[n].asset_id for n in shots),
            tuple(self._rows[n].asset_id for n in extras),
        )

    def _behind(
        self, last: int, ordered: Sequence[int], sure: Mapping[int, float]
    ) -> tuple[list[int], list[int]]:
        """The film's shots of it that lead up to this one and the extra pictures between them,
        no further back than a full group needs."""
        span = (self._rows[-1].taken - self._rows[0].taken).days + 1
        end = self._rows[last].taken
        shots, left = list[int](), list[int]()
        for share in (1.0,) if span <= _SHORT else _BACK:
            since = end - timedelta(days=span * share)
            near = [n for n in ordered if n <= last and self._rows[n].taken >= since]
            shots = [n for n in near if self._rows[n].shot and not self._rows[n].stays][-_SHOTS:]
            left = self._surest([n for n in near if not self._rows[n].shot], sure)
            if self._room(left) >= _FULL:
                extras = self._varied(left, shots)
                if self._moments([*shots, *extras]) >= _MOMENTS:
                    return shots, extras
        return shots, self._varied(left, shots)

    def _surest(self, near: Sequence[int], sure: Mapping[int, float]) -> list[int]:
        """The surer half of the pictures a passage may still show. An outing the film shows twice
        already, here or anywhere else, has no more."""
        left = [n for n in near if self._told[self._outing[n]] < _OF_ONE_OUTING]
        left.sort(key=lambda n: (-sure[n], n))
        return left[: max(_FULL, math.ceil(MOSTLY * len(left)))]

    def _room(self, left: Sequence[int]) -> int:
        """How many of these a passage can show, with so many of one outing."""
        outings = Counter(self._outing[n] for n in left)
        return sum(min(n, _OF_ONE_OUTING - self._told[outing]) for outing, n in outings.items())

    def _varied(self, left: Sequence[int], shots: Sequence[int]) -> list[int]:
        """One of every outing before a second one of any, each the least like those before it."""
        told, picked = Counter(self._told), list[int]()
        closest = {n: max((self._alike(n, m) for m in shots), default=0.0) for n in left}
        while closest and len(picked) < _FULL:
            best = min(closest, key=lambda n: (told[self._outing[n]], closest[n]))
            picked.append(best)
            told[self._outing[best]] += 1
            closest = {
                n: max(before, self._alike(n, best))
                for n, before in closest.items()
                if n != best and told[self._outing[n]] < _OF_ONE_OUTING
            }
        return picked

    def _alike(self, one: int, other: int) -> float:
        """How much two pictures look alike. One nobody looked at yet may look like anything, so it
        only comes in where the ones that were looked at leave a place."""
        first, second = self._prints.get(one), self._prints.get(other)
        return 1.0 if first is None or second is None else float(first @ second)

    def _of_one_kind(self, shown: Sequence[int]) -> float:
        """The share taken outside, or of one activity: indoors every picture has a table and a floor."""
        facts = [self._rows[n].facts for n in shown]
        silent = HEAD_SILENT_VALUES | _UNSAID
        done = Counter(a for f in facts if (a := f.get("activity", "")) not in silent)
        outside = sum(f.get("location") == "outdoor" for f in facts)
        return max(outside, *done.values(), 0) / len(shown)


def _outings(pictures: Sequence[tuple[datetime, Point | None]]) -> list[int]:
    """The outing of each picture, by number, for pictures in the order they were taken."""
    numbers: list[int] = []
    for n, (taken, at) in enumerate(pictures):
        before, there = pictures[n - 1] if n else (taken, at)
        far = at and there and km_between(at, there) > _WALK
        apart = bool(far) or taken - before > _OUTING
        numbers.append(numbers[-1] + apart if numbers else 0)
    return numbers


def _separate(taken: Sequence[datetime]) -> list[int]:
    """The moment of the film each picture belongs to, by number, in the order they were taken. A
    new one starts after a pause: a night in a film of months, an hour in one of a day."""
    if not taken:
        return []
    pause = max(_OUTING, min(_NIGHT, (taken[-1] - taken[0]) * _PAUSE))
    return [0, *accumulate(after - before > pause for before, after in pairwise(taken))]


def _where(said: Iterable[Collection[str]]) -> dict[str, set[int]]:
    """The pictures each word or label is on."""
    found = defaultdict[str, set[int]](set)
    for n, words in enumerate(said):
        for word in words:
            found[word].add(n)
    return dict(sorted(found.items()))


def _odds(both: int, one: int, other: int, every: int) -> float:
    """How many times likelier a picture with one word has the other, against one without it."""
    neither = every - one - other + both
    return (both + 0.5) * (neither + 0.5) / ((one - both + 0.5) * (other - both + 0.5))


def _held(word: str, tied: Mapping[str, Mapping[str, int]]) -> list[str]:
    """The words of a subject: each is tied to most of the others, not to one in the middle."""
    group = [word]
    for other in sorted(tied[word], key=lambda w: (-tied[word][w], w)):
        if sum(one in tied[other] for one in group) > MOSTLY * len(group):
            group.append(other)
    return group if len(group) > 1 else []
