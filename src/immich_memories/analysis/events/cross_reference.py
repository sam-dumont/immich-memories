"""Cross-check lettering from independent pictures with the outing it belongs to."""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from immich_memories.analysis.events.signs import is_a_sign
from immich_memories.analysis.events.words import (
    FULL,
    HALF,
    MARATHON,
    SMALL_WORDS,
    YEAR,
    is_town,
    plain,
    town_spellings,
    town_words,
    words_of,
)
from immich_memories.tracks.events import EventShot

if TYPE_CHECKING:
    from immich_memories.analysis.events.recognise import Group


# Words that identify an event, never a particular event's name.
_EVENT_WORDS = frozenset(
    plain(
        "trail ultratrail triathlon triatlon duathlon ironman ekiden criterium crit gravel "
        "cyclosportive cyclo granfondo corrida cyclocross carnival carnaval karneval festivalul "
        "kirmes kermesse regatta festival festivalen festiwal festivalis festa fest festivale "
        "фестиваль フェスティバル 페스티벌 音乐节"
    ).split()
)
_AMBIGUOUS = frozenset(
    plain(
        "challenge classic tour sportive desafio reto "
        "sfida classica výzva uitdaging herausforderung klassiker wyzwanie utmaning вызов "
        "チャレンジ 챌린지 挑战"
    ).split()
)
_COURSE = frozenset(
    [
        "start",
        "finish",
        "depart",
        "arrivee",
        "aankomst",
        "ziel",
        "llegada",
        "meta",
        "arrivo",
        "partenza",
        "traguardo",
    ]
)
_EVENT = _EVENT_WORDS | MARATHON | _AMBIGUOUS
_GENERIC = _EVENT | SMALL_WORDS | HALF | FULL | {"km"}


def _letters(group: Group) -> list[tuple[str, ...]]:
    """One vote per picture. Printed years can be from a previous edition."""
    pictures = {p.asset_id: p for p in group.signs if p.proves and is_a_sign(p.lines)}
    return [tuple(line.strip() for line in p.lines if line.strip()) for p in pictures.values()]


def _printed(lines: tuple[str, ...]) -> tuple[str, ...]:
    return words_of(YEAR.sub(" ", " ".join(lines)))


def _heading(line: str) -> str:
    pieces = YEAR.sub("", line).strip(" .:-·").split()
    return " ".join(_case(word, i) for i, word in enumerate(pieces))


def _case(word: str, i: int) -> str:
    if plain(word) == "km" or (i and plain(word) in SMALL_WORDS | {"for"}):
        return word.lower()
    if len(word) == 3 and word.isupper() and plain(word) not in _GENERIC:
        return word
    return word.capitalize()


def _usable(group: Group) -> bool:
    # A walk past posters where the captions describe only shops isn't an event.
    return bool(
        group.place
        and (group.evidence or (group.sport and not any(p.captioned for p in group.signs)))
    )


def _event(words: tuple[str, ...]) -> bool:
    """An event word and a name, or a distance and a name."""
    rest = set(words) - _GENERIC
    if not any(w.isalpha() for w in rest):
        return False
    if "km" in words:
        return len(words) == 3 and words[0].isdecimal() and words[1] == "km"
    return bool(set(words) & _EVENT) and all(w.isalpha() for w in words)


def _joined(part: tuple[str, ...], words: tuple[str, ...], towns: frozenset[str]) -> bool:
    """Don't attach the adjacent sponsor to an already complete line."""
    if len(part) == 1:
        return True
    last = _printed(part[-1:])
    if _event(last):
        return is_town(words[0], towns)
    return bool(set(last) & _EVENT or is_town(words[-1], towns) or words[0].isdecimal())


def _forms(lines: tuple[str, ...], people: set[str], towns: frozenset[str]):
    """Read up to three lines as in signs.stretches, retaining their original spelling."""
    for i in range(len(lines)):
        for part in (lines[start : i + 1] for start in range(max(0, i - 2), i + 1)):
            words = _printed(part)
            if not _event(words) or len(words) > 7 or len(set(words)) != len(words):
                continue
            if (people | _COURSE).isdisjoint(words) and _joined(part, words, towns):
                yield _heading(" ".join(part))


def _candidates(lines: tuple[str, ...], group: Group, people: set[str], towns: frozenset[str]):
    for label in _forms(lines, people, towns):
        rest = set(words_of(label)) - _GENERIC
        if len(rest) == 1 or _on_route(label, towns) or "km" in words_of(label):
            yield label
    for line in lines:
        words = words_of(line)
        if group.sport in words and not people.intersection(words) and len(words) > 1:
            yield _heading(line)


def _on_route(line: str, towns: frozenset[str]) -> bool:
    return any(is_town(word, towns) for word in words_of(line))


def _kind(lines: tuple[str, ...]) -> str | None:
    """Read the whole distance before comparing it with the recording."""
    labels = {
        _heading(" ".join(lines[i : j + 1]))
        for j in range(len(lines))
        for i in range(max(0, j - 1), j + 1)
    }
    return _one(
        {
            label
            for label in labels
            if set(words_of(label)) & _EVENT and set(words_of(label)) <= _EVENT | HALF | FULL
        }
    )


def _separate(group: Group, pictures: list[tuple[str, ...]], votes: Counter[str]) -> set[str]:
    """When the event word stands alone, the recording and a second sign can supply its town."""
    towns = [
        town
        for town in group.endpoints
        if any(set(words_of(name)) <= votes.keys() for name in town_spellings(town))
    ]
    if len(towns) != 1:
        return set()
    labels = Counter(label for lines in pictures if (label := _kind(lines)))
    return {
        f"{towns[0]} {label}"
        for label, n in labels.items()
        if n >= 2 and _fits(words_of(label), group)
    }


def _fits(words: tuple[str, ...], group: Group) -> bool:
    """Only choose a distance when the missing part of the name is ambiguous."""
    if not set(words) & MARATHON:
        return True
    if not group.metres or group.sport != "running":
        return False
    nearest = min((10000, 21097.5, 42195), key=lambda d: abs(group.metres - d))
    return nearest == (21097.5 if set(words) & HALF else 42195)


def _independent(
    word: str, label: str, pictures: list[tuple[str, ...]], people: set[str], votes: Counter[str]
) -> bool:
    """A heading seen separately from the qualifier, not two lines on one repeated bib."""
    if (
        votes[word] < 2
        or word in people | _GENERIC | _COURSE
        or not word.isalpha()
        or len(word) <= 3
    ):
        return False
    return any(
        word in _printed(lines) and label not in {_heading(s) for s in lines} for lines in pictures
    )


def _with_heading(lines: tuple[str, ...], people: set[str]):
    """An isolated letter among words may be a logo or punctuation."""
    for i, line in enumerate(lines):
        label = _heading(line)
        words = words_of(label)
        if not words or words[-1] not in _EVENT or people.intersection(words):
            continue
        if all(w.isalpha() for w in words):
            suffix = label.split()[-1] if any(len(w) == 1 for w in words) else label
            for above in lines[max(0, i - 2) : i]:
                yield above, label, suffix


def _headings(pictures: list[tuple[str, ...]], votes: Counter[str], people: set[str]) -> set[str]:
    """A repeated heading beside an event word can fill gaps in a longer reading."""
    names: dict[str, int] = {}
    for lines in pictures:
        for above, label, suffix in _with_heading(lines, people):
            word = plain(above)
            if _independent(word, label, pictures, people, votes):
                names[f"{_heading(above)} {suffix}"] = votes[word]
    top = max(names.values(), default=0)
    return {name for name, n in names.items() if n == top}


def _spelled(name: str, group: Group, pairs: tuple[tuple[str, str], ...]) -> str:
    words = name.split()
    for i, word in enumerate(words):
        for town in group.endpoints:
            if is_town(plain(word), frozenset({plain(town)})):
                words[i] = town
    # A hyphen links the two ends of a course that the signs actually name.
    for a, b in pairs:
        for i, (one, two) in enumerate(_adjacent(tuple(words))):
            if (plain(one), plain(two)) == (a, b):
                words[i : i + 2] = [f"{one}-{two}"]
                break
    return " ".join(words)


def _one(names: set[str]) -> str | None:
    if not names:
        return None
    fullest = max(sorted(names), key=len)
    if all(set(words_of(name)) <= set(words_of(fullest)) for name in names):
        return fullest
    return None


def _confirmed(
    group: Group,
    pictures: list[tuple[str, ...]],
    people: set[str],
    towns: frozenset[str],
    pairs: tuple[tuple[str, str], ...],
) -> set[str]:
    """Count each picture only once. A route can also confirm the spelling of a damaged sign."""
    support = Counter(
        name for lines in pictures for name in set(_candidates(lines, group, people, towns))
    )
    names = {
        name
        for name, n in support.items()
        if n >= 3 or (_event(words_of(name)) and (n >= 2 or towns.intersection(words_of(name))))
    }
    for name in support:
        fixed = _spelled(name, group, pairs)
        if _on_route(name, towns) and any(set(words_of(fixed)) > set(pair) for pair in pairs):
            names.add(fixed)
    return names


def _corroborated(name: str, group: Group, towns: frozenset[str]) -> bool:
    """A shop can carry the same words on every picture of a ride."""
    words = set(words_of(name))
    if words <= _GENERIC | {group.sport}:
        return False
    if words.isdisjoint(_AMBIGUOUS) or _on_route(name, towns):
        return True
    for picture in group.signs:
        if not picture.proves or not is_a_sign(picture.lines):
            continue
        printed = set(words_of(" ".join(picture.lines)))
        if picture.shows in {EventShot.START, EventShot.FINISH} or printed & _COURSE:
            return True
        if str(group.span[0].year) in printed and words <= printed:
            return True
    return False


def _current(lines: tuple[str, ...], group: Group) -> bool:
    years = YEAR.findall(" ".join(lines))
    return not years or str(group.span[0].year) in years


def cross_reference(group: Group) -> str | None:
    """Prove a name from distinct pictures or a sign and a recorded place."""
    if not _usable(group):
        return None
    pictures = _letters(group)
    if not group.sport and not any(_current(lines, group) for lines in pictures):
        return None
    people = {w for person in group.people for w in words_of(person)}
    towns = town_words((*group.endpoints, *group.towns)) if group.sport else frozenset()
    pairs = course_pairs(group)
    names = _confirmed(group, pictures, people, towns, pairs)
    votes = Counter(w for lines in pictures for w in set(_printed(lines)))
    separate = _separate(group, pictures, votes)
    if separate and not any(_on_route(n, towns) for n in names):
        names = separate
    longer = _headings(pictures, votes, people)
    if not names or any(set(words_of(n)) < set(words_of(long)) for n in names for long in longer):
        names = longer
    return _one({_spelled(n, group, pairs) for n in names if _corroborated(n, group, towns)})


def _pairs(group: Group, pictures: list[tuple[str, ...]]) -> set[tuple[str, str]]:
    ends = {plain(t) for t in group.endpoints}
    people = {w for name in group.people for w in words_of(name)}
    return {
        (a, b)
        for lines in pictures
        for a, b in _adjacent(_printed(lines))
        if b in ends
        and a.isalpha()
        and len(a) > 3
        and a != b
        and a not in people | _GENERIC | _COURSE
    }


def _adjacent(words: tuple[str, ...]):
    return zip(words, words[1:], strict=False)


def same_course(group: Group, name: tuple[str, ...]) -> bool:
    """The same printed route can appear on two editions with different distances."""
    core = tuple(w for w in name if w not in _GENERIC)
    if len(core) < 2 or not group.endpoints:
        return False
    return sum(set(core) <= set(_printed(lines)) for lines in _letters(group)) >= 2


def course_pairs(group: Group) -> tuple[tuple[str, str], ...]:
    """Only locally observed course words may qualify a public search result."""
    if not group.sport or not _usable(group):
        return ()
    return tuple(sorted(_pairs(group, _letters(group))))


def course_names(pairs: tuple[tuple[str, str], ...], text: str) -> set[str]:
    """A public result may complete a route on a sign with the event's qualifier."""
    found = set()
    parts = re.findall(r"[^\W\d_]+", text)
    for a, b, c in zip(parts, parts[1:], parts[2:], strict=False):
        if (plain(a), plain(b)) in pairs and plain(c) in _EVENT:
            found.add(f"{a}-{b} {c}")
        if (plain(b), plain(c)) in pairs and plain(a) in _EVENT:
            found.add(f"{a} {b}-{c}")
    return found
