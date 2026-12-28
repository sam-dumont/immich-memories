"""The words of a library's captions that can name what a picture shows.

There is no list of subjects. A caption says "a yellow bucket on a beach": the thing it is about
ends its phrase, what only describes it stands before. So a word counts when it mostly ends its
phrase in these very captions. Who is on the picture and what they wear is never a subject.

The captioner writes English whatever the owner's language (`free_text.caption_words`), so the
grammar here is English too.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping

from immich_memories.analysis.stories.threads import is_about_nothing
from immich_memories.free_text.caption_words import PERSON_WORDS

__all__ = ["MOSTLY", "subject_words"]

# More often than not: the one share everything about themes goes by.
MOSTLY = 0.5
# A word read fewer times than this says nothing about how it is used.
_READ = 5

_TOKEN = re.compile(r"[a-z]+|[,.;:]")
_CLOTHES = re.compile(
    r"\b(?:wearing|wears|dressed in)\b.*?"
    r"(?=[,.]|$|\b(?:while|is|are|who|that|standing|sitting|lying|holding|playing|walking"
    r"|eating|looking)\b)"
)
_ARTICLES = ("a", "an", "the")
_PLURALS = (("ies", "y"), ("ches", "ch"), ("shes", "sh"), ("sses", "ss"))


def _one(word: str) -> str:
    """The word for one of them."""
    for ending, single in _PLURALS:
        if word.endswith(ending):
            return word.removesuffix(ending) + single
    return word[:-1] if word.endswith("s") and not word.endswith(("ss", "us", "is")) else word


_PEOPLE = frozenset(map(_one, PERSON_WORDS))


def _phrases(text: str) -> list[tuple[str, bool]]:
    """Every word of a caption that may say what it shows, and whether it ends its phrase there:
    before a stop, or a word that is grammar or as short as grammar mostly is. A person isn't
    ("a young child"), and what stands before an article is no thing ("holding a")."""
    tokens = _TOKEN.findall(_CLOTHES.sub(" ", text.lower()))
    people = [_one(token) in _PEOPLE for token in tokens]
    silent = [is_about_nothing(token) for token in tokens]
    ends = [
        token not in _ARTICLES and not people[n] and (len(token) <= 3 or silent[n])
        for n, token in enumerate(tokens)
    ] + [True]
    return [
        (_one(token), ends[n + 1])
        for n, token in enumerate(tokens)
        if len(token) > 2 and not silent[n] and not people[n]
    ]


def subject_words(captions: Mapping[str, Iterable[str]]) -> dict[str, frozenset[str]]:
    """What each picture's texts say it shows, by picture."""
    read = {
        key: [word for text in texts for word in _phrases(text)] for key, texts in captions.items()
    }
    times = Counter(word for words in read.values() for word, _ends in words)
    ends = Counter(word for words in read.values() for word, last in words if last)
    subjects = {w for w, n in times.items() if n >= _READ and ends[w] >= MOSTLY * n}
    return {key: frozenset(w for w, _ends in words if w in subjects) for key, words in read.items()}
