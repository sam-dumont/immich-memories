"""English word knowledge for free-text requests: the pinned WordNet 3.0 corpus.

The corpus is the zip `immich-memories models fetch` writes (`free_text.wordnet`), checked
against its pinned digest on load. Nothing here downloads: a missing corpus is an error that
names the command to run.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import warnings
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol
from zipfile import ZipFile

import nltk
from nltk.corpus.reader.wordnet import ADJ, NOUN, VERB, WordNetCorpusReader
from nltk.data import ZipFilePathPointer

# The synsets whose kinds are people: a person, people as a whole, a group of people.
_PERSON = "person.n.01"
_HUMAN = frozenset({_PERSON, "people.n.01", "social_group.n.01"})
# A young person, and someone's child: WordNet files a baby under offspring, not juvenile.
_JUVENILE = "juvenile.n.01"
_YOUNG = frozenset({_JUVENILE, "child.n.02"})
_RELATIVE = "relative.n.01"
_OFFSPRING = frozenset(
    {"male_offspring.n.01", "female_offspring.n.01", "stepchild.n.01", "grandchild.n.01"}
)
_TIME_PERIOD = "time_period.n.01"
# A word whose first sense is a group can also name the building the group uses ("church",
# "school"), looked for in its first senses.
_GROUP = "social_group.n.01"
_BUILDING = "building.n.01"
_EVERYDAY_SENSES = 3
# An hour of the clock ("sunset", "dusk"), and what a day and a night are made of.
_HOURS = frozenset({"hour.n.02", "day.n.04", "night.n.01", "evening.n.01", "morning.n.01"})
# A day or a season people keep ("Christmas", "birthday"), never a day of the week.
_FEASTS = frozenset({"calendar_day.n.01", "season.n.03"})
_ACTS = frozenset({"noun.act", "noun.event", "noun.communication"})
_CONTAINER = "container.n.01"
_VEHICLE = "wheeled_vehicle.n.01"
# What holds or gathers other things: a vase, a bowlful, a bouquet, a pile, a herd.
_HOLDERS = frozenset(
    {_CONTAINER, "containerful.n.01", "arrangement.n.02", "collection.n.01",
     "animal_group.n.01"}
)  # fmt: skip
# Foods, animals and plants: two kinds this near each other are two things.
_LIVING = frozenset({"noun.food", "noun.animal", "noun.plant"})
_KIND_LEVELS = 2
_LAND = "tract.n.01"
_CALENDAR = frozenset(
    {"calendar_month.n.01", "season.n.02", "day_of_the_week.n.01", "week.n.01", "weekend.n.01",
     "year.n.01", "decade.n.01", "time_of_life.n.01"}
)  # fmt: skip
_GROUND = frozenset({"location.n.01", "area.n.05"})
_PLACES = _GROUND | {"structure.n.01", "way.n.06"}
_WEEKDAY = "day_of_the_week.n.01"
_TRAVEL = frozenset(
    {"travel.n.01", "journey.n.01", "trip.n.01", "tour.n.01", "excursion.n.01", "vacation.n.01"}
)

# nltk_data's `packages/corpora/wordnet.zip`, WordNet 3.0 as nltk distributes it.
WORDNET_SHA256 = "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59"


# How far up a thing's kinds its inherited parts are looked for: a house's walls are a building's,
# a structure's are too general to film.
_INHERITED_LEVELS = 3
# How far down its kinds go: a car's kinds and their kinds, not every model of every car.
_KIND_DEPTH = 2
# How many kinds up a word's senses a people-file role is looked for. WordNet files "son" under
# male_offspring and only then under "child", so one level up misses the role the owner wrote
# in the people file; a third level would let a word name any relative or person in general.
_ROLE_LEVELS = 2


@dataclass(frozen=True)
class Relative:
    """A word for a kind or a part of a noun, in the noun's first sense."""

    word: str
    how: str  # "kind" or "part"
    of: str
    # An inherited part belongs to what the noun is a kind of: a wheel is any wheeled vehicle's.
    shared_with: str | None = None

    def label(self) -> str:
        """How the trace and the model's options name the relation."""
        if self.shared_with:
            return f"part of any {self.shared_with} (a {self.of} is one)"
        return f"{self.how} of {self.of}"


class WordNetUnavailable(RuntimeError):
    """The corpus is missing, or is not the pinned one."""


class Lexicon(Protocol):
    """What the free-text rules ask of a dictionary."""

    def noun_file(self, word: str) -> str | None:
        """The lexicographer file of the word's first noun sense ("noun.animal"), or None."""
        ...

    def is_common_word(self, word: str) -> bool:
        """Whether the word is also an ordinary English word, not only a name."""
        ...

    def noun_base(self, word: str) -> str | None:
        """The noun a word is a form of ("children": "child"), or None when it is no noun."""
        ...

    def is_human(self, word: str) -> bool:
        """Whether the word's first noun sense is a kind of person, people or social group."""
        ...

    def is_young(self, word: str) -> bool:
        """Whether the word's first noun sense is a young person or someone's child."""
        ...

    def is_relative(self, word: str) -> bool:
        """Whether the word names someone's relative ("sister", "mum"), not just a young person."""
        ...

    def is_group(self, word: str) -> bool:
        """Whether the word is several people at once ("family", "team")."""
        ...

    def is_adult(self, word: str) -> bool:
        """Whether the word's first noun sense is one person, and not a young one ("neighbour")."""
        ...

    def is_time_period(self, word: str) -> bool:
        """Whether the word's first noun sense is a period of time ("years", "summers")."""
        ...

    def is_calendar(self, word: str) -> bool:
        """Whether the word is a stretch of the calendar or of a life ("March", "weekends",
        "years"), which only dates prove; never a feast or a honeymoon."""
        ...

    def is_time_of_day(self, word: str) -> bool:
        """Whether the word is an hour or a part of the day, which a photo shows ("night")."""
        ...

    def is_feast(self, word: str) -> bool:
        """Whether the word is a day people keep ("Christmas", "birthday")."""
        ...

    def is_place(self, word: str) -> bool:
        """Whether the word is ground, a room, a road or a building ("garden", "kitchen")."""
        ...

    def is_ground(self, word: str) -> bool:
        """Whether the word is somewhere to be: land or a room ("garden", "kitchen"), not a
        building or a road, which a caption can be about."""
        ...

    def is_travel(self, word: str) -> bool:
        """Whether the word means being away and nothing a photo shows ("trip", "holidays")."""
        ...

    def names_role(self, word: str, role: str) -> bool:
        """Whether the word names a people-file role: the role itself or a kind of it."""
        ...

    def verb_base(self, word: str) -> str | None:
        """The verb a word is a form of ("hiking": "hike"), or None when it is no verb."""
        ...

    def relatives(self, word: str) -> tuple[Relative, ...]:
        """The kinds and parts of the word's first noun sense, each word in its own first sense.

        Its own kinds (two levels down), its own parts and their kinds, and the parts it
        inherits from what it is a kind of (labelled with that). A word whose everyday meaning
        is something else is left out: WordNet lists "bus" as a kind of car in an old sense.
        """
        ...

    def is_adjective(self, word: str) -> bool:
        """Whether WordNet holds the word as an adjective ("black", "closed", "live")."""
        ...

    def synonyms(self, word: str) -> tuple[str, ...]:
        """Other one-word names of the word's first noun sense, each its own first sense too."""
        ...

    def derived_nouns(self, word: str) -> frozenset[str]:
        """The nouns WordNet forms from the word as a noun, verb or adjective, its own noun included.

        "hiking" gives hiking, hike and hiker; "partying" (no noun) gives party and partier.
        """
        ...

    def doings(self, word: str) -> frozenset[str]:
        """The doer and the verb of an act, or of riding a thing: "hikes" gives hike and hiker,
        "bike" gives cycle, cycling and cyclist. Empty for any other word."""
        ...

    def holds_things(self, word: str, how: str) -> bool:
        """Whether the word only holds or gathers what the caption says next, by the word between:
        "a field of poppies", "a vase with tulips"; "a table with tulips" is a table."""
        ...

    def is_another_kind(self, word: str, noun: str) -> bool:
        """Whether the dictionary knows the word as another thing than the noun: a container beside
        what it holds ("pot" for flowers), or two foods, animals or plants of one near kind (an
        apple beside a strawberry, never a kitten beside a cat, whose definition names it)."""
        ...

    def derived_adjectives(self, noun: str) -> frozenset[str]:
        """The adjectives WordNet forms from the noun or points back to it ("snow": "snowy")."""
        ...


class _EnglishWordNet(WordNetCorpusReader):
    # nltk maps every synset onto WordNet 3.0's own ids for the multilingual data, and to do
    # that it loads a second copy of the corpus through its global search path. English needs
    # neither the map nor the second copy, and that search path is never where this corpus is.
    def map_wn(self, version: str = "wordnet") -> None:
        return None


class WordNetLexicon:
    """Answers from the WordNet corpus."""

    def __init__(self, reader: Any) -> None:
        self._reader = reader

    def noun_file(self, word: str) -> str | None:
        folded = word.strip().lower()
        base = self._reader.morphy(folded, NOUN) or folded
        senses = self._reader.synsets(base, pos=NOUN)
        return str(senses[0].lexname()) if senses else None

    def is_common_word(self, word: str) -> bool:
        # WordNet stores an ordinary word lower-case and a proper name capitalised: "meadow"
        # is a word, "Paris" a name.
        folded = "_".join(word.strip().lower().split())
        return any(
            lemma.name() == folded
            for synset in self._reader.synsets(folded)
            for lemma in synset.lemmas()
        )

    def noun_base(self, word: str) -> str | None:
        folded = word.strip().lower()
        base = self._reader.morphy(folded, NOUN)
        return str(base) if base else None

    def is_human(self, word: str) -> bool:
        kinds = self._kinds(word)
        if not kinds & _HUMAN:
            return False
        return _GROUP not in kinds or not self._names_a_building(word)

    def _names_a_building(self, word: str) -> bool:
        base = self.noun_base(word) or word.strip().lower()
        return any(
            kind.name() == _BUILDING
            for sense in self._reader.synsets(base, pos=NOUN)[:_EVERYDAY_SENSES]
            for path in sense.hypernym_paths()
            for kind in path
        )

    def is_young(self, word: str) -> bool:
        return bool(self._kinds(word) & _YOUNG)

    def is_relative(self, word: str) -> bool:
        kinds = self._kinds(word)
        if _PERSON in kinds:
            return _RELATIVE in kinds and self.is_adult(word)
        # A "mum" is a chrysanthemum first.
        base = self.noun_base(word) or word.strip().lower()
        return any(
            kind.name() == _RELATIVE
            for sense in self._reader.synsets(base, pos=NOUN)[:_EVERYDAY_SENSES]
            for path in sense.hypernym_paths()
            for kind in path
        )

    def is_group(self, word: str) -> bool:
        return _GROUP in self._kinds(word)

    def is_adult(self, word: str) -> bool:
        kinds = self._kinds(word)
        # A son and a daughter are somebody's; WordNet files a baby beside them.
        young = bool(kinds & _YOUNG) and not kinds & _OFFSPRING
        return _PERSON in kinds and not young

    def is_time_period(self, word: str) -> bool:
        return _TIME_PERIOD in self._kinds(word)

    def is_calendar(self, word: str) -> bool:
        return bool(self._kinds(word) & _CALENDAR)

    def is_time_of_day(self, word: str) -> bool:
        return bool(self._kinds(word) & _HOURS)

    def is_feast(self, word: str) -> bool:
        kinds = self._kinds(word)
        return bool(kinds & _FEASTS) and _WEEKDAY not in kinds

    def is_place(self, word: str) -> bool:
        return bool(self._kinds(word) & _PLACES)

    def is_ground(self, word: str) -> bool:
        return bool(self._kinds(word) & _GROUND)

    def is_travel(self, word: str) -> bool:
        base = self.noun_base(word) or word.strip().lower()
        return any(
            str(sense.name()) in _TRAVEL for sense in self._reader.synsets(base, pos=NOUN)[:1]
        )

    def names_role(self, word: str, role: str) -> bool:
        wanted = " ".join(role.lower().split())
        base = self.noun_base(word) or word.strip().lower()
        if base in {wanted, wanted.split()[-1] if wanted else ""}:
            return True
        # The first two senses: "wife" is a spouse, whose names include "partner".
        return any(
            lemma.name().lower().replace("_", " ") == wanted
            for sense in self._reader.synsets(base, pos=NOUN)[:2]
            for synset in self._with_kinds(sense, _ROLE_LEVELS)
            for lemma in synset.lemmas()
        )

    @staticmethod
    def _with_kinds(sense: Any, levels: int) -> list[Any]:
        """The synset and the kinds it is, up to `levels` hypernym steps."""
        found = [sense]
        frontier = [sense]
        for _ in range(levels):
            frontier = [up for synset in frontier for up in synset.hypernyms()]
            found.extend(frontier)
        return found

    def verb_base(self, word: str) -> str | None:
        base = self._reader.morphy(word.strip().lower(), VERB)
        return str(base) if base else None

    def relatives(self, word: str) -> tuple[Relative, ...]:
        head = self.noun_base(word) or word.strip().lower()
        found: dict[str, Relative] = {}
        for sense in self._reader.synsets(head, pos=NOUN)[:1]:
            for other, how, shared in self._related(sense):
                for name in self._everyday_names(other):
                    if name != head:
                        found.setdefault(name, Relative(name, how, head, shared))
        return tuple(found.values())

    def synonyms(self, word: str) -> tuple[str, ...]:
        head = self.noun_base(word) or word.strip().lower()
        return tuple(
            name
            for sense in self._reader.synsets(head, pos=NOUN)[:1]
            for name in self._everyday_names(sense)
            if name != head
        )

    def _everyday_names(self, synset: Any) -> list[str]:
        # One-word names whose first noun sense is this synset; captions have no multi-words.
        names = [str(lemma.name()).lower() for lemma in synset.lemmas()]
        return [
            name
            for name in names
            if "_" not in name and self._reader.synsets(name, pos=NOUN)[:1] == [synset]
        ]

    def _related(self, sense: Any) -> list[tuple[Any, str, str | None]]:
        related: list[tuple[Any, str, str | None]] = [
            (kind, "kind", None)
            for kind in sense.closure(lambda s: s.hyponyms(), depth=_KIND_DEPTH)
        ]
        for part in sense.part_meronyms():
            related += [(part, "part", None)] + [(kind, "part", None) for kind in part.hyponyms()]
        above = {
            ancestor
            for path in sense.hypernym_paths()
            for ancestor in path[-1 - _INHERITED_LEVELS : -1]
        }
        for ancestor in sorted(above, key=lambda s: s.name()):
            shared = str(ancestor.lemmas()[0].name()).replace("_", " ")
            related += [(part, "part", shared) for part in ancestor.part_meronyms()]
        return related

    def is_adjective(self, word: str) -> bool:
        return bool(self._reader.synsets(word.strip().lower(), pos=ADJ))

    def derived_nouns(self, word: str) -> frozenset[str]:
        found: set[str] = set()
        noun = self.noun_base(word)
        if noun:
            found.add(noun)
        for base, pos in ((noun, NOUN), (self.verb_base(word), VERB), (word.lower(), ADJ)):
            if not base:
                continue
            found |= {
                formed.name().lower()
                for synset in self._reader.synsets(base, pos=pos)
                for lemma in synset.lemmas()
                if lemma.name().lower() == base
                for formed in lemma.derivationally_related_forms()
                if formed.synset().pos() == NOUN
            }
        return frozenset(found)

    def doings(self, word: str) -> frozenset[str]:
        base = self.noun_base(word) or word.strip().lower()
        thing = self.noun_file(base) == "noun.artifact"
        if not thing and self.noun_file(base) not in _ACTS:
            return frozenset()
        verbs = self._verbs_of(base)
        if thing:
            # Riding it shows it; painting, training or parking does not.
            motions = [verb.synset() for verb in verbs if verb.synset().lexname() == "verb.motion"]
            verbs = [other for motion in motions for other in motion.lemmas()]
        else:
            verbs = [v for v in verbs if v.name().lower() in {base, self.verb_base(word)}]
        doers = {name for verb in verbs for name in self._doers_of(verb)}
        # "Cycle" is the riding, by its "cycling"; "wheel" and "pedal" are parts first.
        names = {
            name
            for verb in verbs
            if (name := verb.name().lower()) == base or f"{name.removesuffix('e')}ing" in doers
        }
        return frozenset(name for name in doers | names if "_" not in name)

    def _verbs_of(self, noun: str) -> list[Any]:
        """The verbs the noun's first sense is formed from or forms."""
        return [
            verb
            for sense in self._reader.synsets(noun, pos=NOUN)[:1]
            for lemma in sense.lemmas()
            if lemma.name().lower() == noun
            for verb in lemma.derivationally_related_forms()
            if verb.synset().pos() == VERB
        ]

    def _doers_of(self, verb: Any) -> list[str]:
        """The people doing the verb and the doing itself ("cyclist", "cycling")."""
        nouns = [
            formed.name().lower()
            for formed in verb.derivationally_related_forms()
            if formed.synset().pos() == NOUN
        ]
        return [n for n in nouns if self.is_human(n) or self.noun_file(n) == "noun.act"]

    def holds_things(self, word: str, how: str) -> bool:
        base = self.noun_base(word) or word.strip().lower()
        if how == "with":
            # A car is a container too, to WordNet.
            return _CONTAINER in (kinds := self._kinds(base)) and _VEHICLE not in kinds
        holders = _HOLDERS | {_LAND} if how == "of" else _HOLDERS
        return any(
            kind.name() in holders
            for sense in self._reader.synsets(base, pos=NOUN)[:_EVERYDAY_SENSES]
            for path in sense.hypernym_paths()
            for kind in path
        )

    def is_another_kind(self, word: str, noun: str) -> bool:
        base = self.noun_base(noun) or noun.strip().lower()
        ones = self._reader.synsets(self.noun_base(word) or word.strip().lower(), pos=NOUN)[:1]
        others = self._reader.synsets(base, pos=NOUN)[:1]
        if ones and _CONTAINER in self._kinds(word) and not set(others) <= {ones[0]}:
            return True
        if not ones or not others or not {s.lexname() for s in (*ones, *others)} <= _LIVING:
            return False
        near = [self._with_kinds(sense, _KIND_LEVELS) for sense in (*ones, *others)]
        if others[0] in near[0] or ones[0] in near[1] or not set(near[0]) & set(near[1]):
            return False
        said = re.findall(r"[a-z]+", str(ones[0].definition()).lower())
        return not any(base in (one, self.noun_base(one)) for one in said)

    def derived_adjectives(self, noun: str) -> frozenset[str]:
        base = self.noun_base(noun) or noun.strip().lower()
        found: set[str] = set()
        for synset in self._reader.synsets(base, pos=NOUN):
            for lemma in synset.lemmas():
                if lemma.name().lower() != base:
                    continue
                found |= {
                    formed.name().lower()
                    for formed in lemma.derivationally_related_forms()
                    if formed.synset().pos() in (ADJ, "s")
                }
        # Pertainyms point from the adjective to the noun, so the adjective side is read too.
        found |= {
            lemma.name().lower()
            for synset in self._reader.synsets(base, pos=ADJ)
            for lemma in synset.lemmas()
            if any(pertained.name().lower() == base for pertained in lemma.pertainyms())
        }
        return frozenset(name for name in found if "_" not in name)

    def _kinds(self, word: str) -> set[str]:
        base = self.noun_base(word) or word.strip().lower()
        return {
            str(kind.name())
            for sense in self._reader.synsets(base, pos=NOUN)[:1]
            for path in sense.hypernym_paths()
            for kind in path
        }


def load_wordnet(path: Path, *, sha256: str = WORDNET_SHA256) -> WordNetLexicon:
    """Open the corpus zip at `path`; refuse a missing file, a file another account could have
    written, or any other corpus.

    The file is read once, judged on the opened descriptor and checked against its digest, and
    nltk reads those same bytes from memory: what was checked is what is loaded, and nothing
    reopens the path afterwards.
    """
    corpus = path.expanduser().resolve()
    if not corpus.is_file():
        raise WordNetUnavailable(
            f"the WordNet corpus is missing at {corpus}. Run immich-memories models fetch"
        )
    with corpus.open("rb") as handle:
        if refusal := _written_by_another_account(os.fstat(handle.fileno())):
            raise WordNetUnavailable(
                f"{corpus}: {refusal}, so a planted file would be read. Make this account its "
                "owner and drop that write bit"
            )
        data = handle.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise WordNetUnavailable(
            f"{corpus}: digest {digest[:12]} is not the pinned WordNet corpus. "
            "Run immich-memories models fetch"
        )
    # Security review (SECURITY.md, Reviewed NLTK advisory): this reads only the corpus whose
    # digest was just checked. The advisory's model save/load APIs (TransitionParser,
    # AveragedPerceptron, PerceptronTagger, maxent) are never called; keep it that way.
    # nltk still names each entry by the corpus path and reads only under its own path list.
    if str(corpus.parent) not in nltk.data.path:
        nltk.data.path.append(str(corpus.parent))
    archive = ZipFile(BytesIO(data))
    archive.filename = str(corpus)
    with warnings.catch_warnings():
        # The multilingual data is not loaded, and nltk says so on every open.
        warnings.simplefilter("ignore", UserWarning)
        reader = _EnglishWordNet(ZipFilePathPointer(archive, "wordnet/"), None)
    return WordNetLexicon(reader)


def _written_by_another_account(st: os.stat_result) -> str | None:
    """Why another account could have planted or rewritten this file, or None when none could.

    nltk's own rule refuses any group write bit, which refuses every Kubernetes volume mounted
    with `fsGroup`: there the files belong to the pod's group and are group-writable by design.
    A group this process is itself in is not another account, so its write bit is allowed; a
    foreign owner, a foreign group's write bit and a world write bit are not. Root's files are
    trusted like this account's own. POSIX only.
    """
    if os.name != "posix":
        return None
    if st.st_uid not in (os.geteuid(), 0):
        return f"it is owned by another account (uid {st.st_uid})"
    if st.st_mode & stat.S_IWOTH:
        return "it is world-writable"
    if st.st_mode & stat.S_IWGRP and st.st_gid not in {os.getegid(), *os.getgroups()}:
        return f"it is group-writable by a group this account is not in (gid {st.st_gid})"
    return None
