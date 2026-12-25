"""Words that say nothing of their own: every reader of a request passes them by.

A request is read by several readers (who, when, where, the subject, what is left out, what is
printed in the photos). A word such as "just", "this" or "last" belongs to none of them, and
WordNet holds many as nouns, so each reader asks here before it takes a word nobody else read.
"""

from __future__ import annotations

from immich_memories.free_text import negation
from immich_memories.free_text.linking import FIRST_PERSON, GLUE, PREPOSITIONS

# English's closed classes: determiners, pronouns, conjunctions, prepositions, focus adverbs.
FUNCTION_WORDS = (
    GLUE
    | PREPOSITIONS
    | frozenset(
        {
            "again", "all", "also", "always", "another", "any", "anyone", "anything", "both", "each",
            "either",
            "else", "even", "ever", "every", "everybody", "everyone", "everything", "few", "here",
            "it", "just", "last", "less", "many", "mere", "merely", "more", "most", "mostly", "much",
            "neither", "never", "next", "no", "nobody", "none", "not", "nothing", "only", "other",
            "own", "previous", "quite", "rather", "really", "same", "several", "simply", "someone",
            "something", "still", "such", "that", "there", "these", "this", "those", "too", "very",
            "after", "although", "because", "before", "but", "except", "excluding", "how", "if",
            "into", "than", "then", "until", "what", "when", "where", "which", "while", "who",
            "whose", "why", "without", "he", "him", "she", "them", "they", "you",
        }
    )
)  # fmt: skip


def is_function_word(word: str) -> bool:
    """Whether the word names nothing: an English function word, a first person, or an article, a
    conjunction, a negation or an "only" of any spaced locale."""
    return (
        word in FUNCTION_WORDS
        or word in FIRST_PERSON
        or negation.is_article(word)
        or negation.is_conjunction(word)
        or negation.is_skip_word(word)
    )
