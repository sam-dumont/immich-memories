"""Cross-check lettering from independent pictures with the outing it belongs to."""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from immich_memories.analysis.events.course_distance import closest_course
from immich_memories.analysis.events.proof import dates_on
from immich_memories.analysis.events.signs import is_a_sign
from immich_memories.analysis.events.words import (
    FULL,
    HALF,
    MARATHON,
    SMALL_WORDS,
    YEAR,
    is_number,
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
COURSE_WORDS = frozenset(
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
_LINKS = SMALL_WORDS | {"for"}
_GENERIC = _EVENT | SMALL_WORDS | HALF | FULL | {"km"}


def event_word(word: str) -> bool:
    return word in _EVENT


def distinctive(word: str) -> bool:
    """A name needs more than an event kind, distance or a start marker."""
    return word.isalpha() and len(word) >= 3 and word not in _GENERIC | COURSE_WORDS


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
    if plain(word) == "km" or (i and plain(word) in _LINKS):
        return word.lower()
    if (
        len(word) == 3
        and i == 0
        and word.isupper()
        and not re.search("[AEIOU]", word[1:])
        and plain(word) not in _GENERIC
    ):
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
            if (people | COURSE_WORDS).isdisjoint(words) and _joined(part, words, towns):
                yield _heading(" ".join(part))


def _candidates(lines: tuple[str, ...], group: Group, people: set[str], towns: frozenset[str]):
    yield from _forms(lines, people, towns)
    for line in lines:
        words = words_of(line)
        if not words or people.intersection(words) or COURSE_WORDS.intersection(words):
            continue
        if (
            group.sport in words
            and len(words) > 1
            or _standalone(line, lines)
            and not set(words) <= _GENERIC | towns
        ):
            yield _heading(line)


def _standalone(line: str, lines: tuple[str, ...]) -> bool:
    """An unclassified heading must stand alone, apart from timing or course markings."""
    words = words_of(line)
    return (
        len(words) <= 7
        and len(line) > 3
        and all(w.isalpha() for w in words)
        and all(other == line or set(words_of(other)) <= COURSE_WORDS for other in lines)
    )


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


def _split_distance(words: tuple[str, ...]) -> tuple[str, ...]:
    """Recognise a distance joined to the place in scripts written without spaces."""
    if len(words) == 1 and not words[0].isascii() and words[0] not in MARATHON:
        for unit in sorted(MARATHON, key=len, reverse=True):
            if words[0].endswith(unit):
                return words[0].removesuffix(unit), unit
    return words


def recorded_distance_fits(
    words: tuple[str, ...], sport: str, metres: float | None, *, courses: tuple[float, ...] = ()
) -> bool:
    """Reject explicit distances that disagree with the activity, even on repeated signs."""
    if not metres:
        return True
    targets = [
        float(n.replace(",", ".")) * 1000
        for n, unit in _adjacent(words)
        if unit in {"k", "km"} and is_number(n)
    ]
    words = _split_distance(words)
    if not MARATHON.isdisjoint(words):
        if sport != "running":
            return False
        # An unqualified meeting name may cover several races. An explicit
        # half, full or numeric course still has to fit on its own.
        if not targets and (FULL | HALF).isdisjoint(words):
            targets.extend(courses)
        if not targets:
            targets.append(21097.5 if not HALF.isdisjoint(words) else 42195)
    match = closest_course(metres, targets)
    return not targets or (match is not None and match.confidence != "low")


def _fits(words: tuple[str, ...], group: Group) -> bool:
    return bool(group.metres) and recorded_distance_fits(words, group.sport, group.metres)


def _independent(
    word: str, label: str, pictures: list[tuple[str, ...]], people: set[str], votes: Counter[str]
) -> bool:
    """A heading seen separately from the qualifier, not two lines on one repeated bib."""
    if (
        votes[word] < 2
        or word in people | _GENERIC | COURSE_WORDS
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
    # Only prefer the shorter reading when independently repeated. A
    # connector on its own line can also be part of the only printed name.
    shorter = {words_of(n) for n in names if support[n] >= 2}
    for lines in pictures:
        for i in range(len(lines) - 2):
            a, link, b = lines[i : i + 3]
            if plain(link) in SMALL_WORDS and _printed((a, b)) in shorter:
                names.discard(_heading(f"{a} {link} {b}"))
    return names


def _result_card(group: Group, words: set[str], towns: frozenset[str]) -> bool:
    """A dated finish result can prove a meeting’s name independently of its shorter race."""
    if words.isdisjoint(MARATHON) or words & (HALF | FULL | {"km"}) or group.sport != "running":
        return False
    match = closest_course(group.metres, (21097.5, 42195.0))
    if not match or match.confidence == "low" or words.isdisjoint(towns):
        return False
    day = group.span[0].date()
    for lines in _letters(group):
        text = plain(" ".join(lines))
        if (
            words <= set(words_of(text))
            and dates_on(text, day)
            and re.search(r"\b\d{1,2}:\d{2}:\d{2}\b", text)
        ):
            return True
    return False


def _matching_pictures(group: Group, words: set[str]) -> tuple[set[str], bool]:
    """Pictures carrying the name, and whether one also shows course or date evidence."""
    matches = set()
    for picture in group.signs:
        if not picture.proves or not is_a_sign(picture.lines):
            continue
        printed = set(words_of(" ".join(picture.lines)))
        if not words <= printed:
            continue
        matches.add(picture.asset_id)
        if picture.shows in {EventShot.START, EventShot.FINISH} or printed & COURSE_WORDS:
            return matches, True
        if picture.crowd_at in words or str(group.span[0].year) in printed:
            return matches, True
    return matches, False


def _corroborated(name: str, group: Group, towns: frozenset[str]) -> bool:
    """A shop can carry the same words on every picture of a ride."""
    words = set(words_of(name))
    if words <= _GENERIC | {group.sport}:
        return False
    if not recorded_distance_fits(words_of(name), group.sport, group.metres):
        return _result_card(group, words, towns)
    if group.metres and set(_split_distance(words_of(name))) & (MARATHON | {"km", "k"}):
        return True
    matches, marked = _matching_pictures(group, words)
    if marked:
        return True
    if _on_route(name, towns) and any(words > set(pair) for pair in course_pairs(group)):
        return True
    if len(matches) >= 2 and words & _EVENT and _on_route(name, towns):
        return True
    return _independent_heading(group, name, matches)


def _slogan(words: tuple[str, ...], sport: str) -> bool:
    return any(
        a == sport and b in _LINKS and distinctive(c)
        for a, b, c in zip(words, words[1:], words[2:], strict=False)
    )


def _independent_heading(group: Group, name: str, matches: set[str]) -> bool:
    """A separately printed heading can tie an event line to a second photograph."""
    words = set(words_of(name))
    distinct = words - _GENERIC
    # A slogan links a recorded sport to a cause. The sport alone
    # could just be on a shop front.
    if len(matches) >= 3 and _slogan(words_of(name), group.sport):
        return True
    # A single occurrence of a brand above a generic label is not
    # confirmed by seeing just the brand a second time.
    if len(matches) < 2 and len(distinct) < 2:
        return False
    return bool(
        words & _EVENT
        and matches
        and any(
            p.asset_id not in matches
            and p.proves
            and any(set(words_of(line)) == {word} for word in distinct for line in p.lines)
            for p in group.signs
        )
    )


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
    best = _complete_name(group, towns, names, longer)
    best = _of_this_place(best, group, pictures)
    return _one({_spelled(n, group, pairs) for n in best})


def _of_this_place(names: set[str], group: Group, pictures: list[tuple[str, ...]]) -> set[str]:
    """A runner's or sponsor's name beside the event word gives way to the town the recording
    starts or finishes in. Another kind of event stays a rival."""
    here = town_words(group.endpoints)
    tied = {n for n in names if set(words_of(n)) & _EVENT and _on_route(n, here)}
    if not group.sport or len({frozenset(words_of(n)) for n in tied}) != 1:
        return names
    kind = set(words_of(min(tied))) & _EVENT
    rivals = {n for n in names - tied if (said := set(words_of(n)) & _EVENT) and not said & kind}
    printed = [f" {' '.join(_printed(lines))} " for lines in pictures]
    seen = {n: sum(f" {' '.join(words_of(n))} " in text for text in printed) for n in tied}
    return rivals | {min(tied, key=lambda n: (-seen[n], n))}


def _complete_name(
    group: Group, towns: frozenset[str], names: set[str], longer: set[str]
) -> set[str]:
    """Only supported readings compete with a more complete name."""
    names = {n for n in names if _corroborated(n, group, towns)}
    longer = {n for n in longer if _corroborated(n, group, towns)}
    if any(_on_route(n, towns) for n in names):
        # A separate sponsor line cannot extend a complete heading
        # already tied to the recorded place.
        return names
    if not names or any(
        all(set(words_of(n)) < set(words_of(long)) for n in names) for long in longer
    ):
        return longer
    return names


def _possible_pairs(lines: tuple[str, ...]):
    """Don't take a sponsor above an event heading for the other end of the ride."""
    previous: tuple[str, ...] = ()
    for line in lines:
        words = _printed((line,))
        if not words:
            continue
        if previous and not _event(words):
            yield previous[-1], words[0]
        yield from _adjacent(words)
        previous = words


def _pairs(group: Group, pictures: list[tuple[str, ...]]) -> set[tuple[str, str]]:
    ends = {plain(t) for t in group.endpoints}
    people = {w for name in group.people for w in words_of(name)}
    return {
        (a, b)
        for lines in pictures
        for a, b in _possible_pairs(lines)
        if b in ends
        and a.isalpha()
        and len(a) > 3
        and a != b
        and a not in people | _GENERIC | COURSE_WORDS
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
