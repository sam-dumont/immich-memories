"""The submission contract. Unknown fields are rejected, enums are strict."""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.features import FEATURE_SLUGS
from app.setup_fields import SETUP_SLUGS

Text = Field(default="", max_length=2000)
KEPT_CONTROLS = {"\n", "\t"}
# Code points Unicode marks Default_Ignorable that are not category Cf, so they would pass the
# check below and still draw nothing: variation selectors, fillers, the combining grapheme joiner,
# Mongolian and Khmer invisibles, the unassigned slots reserved inside the format ranges.
INVISIBLE = (
    (0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2065, 0x2065),
    (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
    (0xE0000, 0xE0FFF),
)  # fmt: skip
MAX_MARKS = 4  # combining marks kept in a row: enough for any script, not for stacked "zalgo"
MARKS = {"Mn", "Mc", "Me"}
LINE_SEPARATORS = str.maketrans({"\u2028": "\n", "\u2029": "\n"})


def _invisible(char: str) -> bool:
    code = ord(char)
    # Cn: a code point this Python's Unicode version has not assigned (a newer release can draw
    # it as a combining mark) must not break up a run of marks.
    category = unicodedata.category(char)
    return category in {"Cf", "Cn"} or any(lo <= code <= hi for lo, hi in INVISIBLE)


def _clean_text(value: str) -> str:
    """Refuse what no person types, drop what only disguises text.

    Every control character (Unicode category Cc: C0, DEL and the C1 range with U+009B, a one
    character terminal escape) except newline and tab, and lone surrogates (not encodable), are an
    error. Format characters (category Cf: bidi overrides,
    zero-width spaces, joiners) and the other default-ignorable code points (variation selectors,
    fillers) can reorder or hide text in the report, so they are removed, and so are unassigned code points. A line or paragraph
    separator becomes a newline. Runs of more than four combining marks are cut to four.
    """
    for char in value:
        if (unicodedata.category(char) == "Cc" and char not in KEPT_CONTROLS) or (
            "\ud800" <= char <= "\udfff"
        ):
            raise ValueError("control character")
    visible = (c for c in value.translate(LINE_SEPARATORS) if not _invisible(c))
    return _cap_marks(visible).strip()


def _cap_marks(chars) -> str:
    """Keep at most MAX_MARKS combining marks in a row: stacks of them draw over other lines."""
    kept, run = [], 0
    for char in chars:
        run = run + 1 if unicodedata.category(char) in MARKS else 0
        if run <= MAX_MARKS:
            kept.append(char)
    return "".join(kept)


def _setup_field(name: str) -> str:
    """A setup enum validated against the one list; absent means the client did not say."""
    allowed = SETUP_SLUGS[name]
    return Field(default="unknown", pattern=f"^({'|'.join(sorted(allowed))})$")


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    source: Literal["app", "readme"]
    version: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9._+\- ]+$")
    interface: Literal["gui", "cli"]
    uses_other_interface: bool
    uses_scheduler: Literal["yes", "no", "didnt_know"]
    features: list[str] = Field(default_factory=list, max_length=len(FEATURE_SLUGS))
    install_tier: str = _setup_field("install_tier")
    music_generation: str = _setup_field("music_generation")
    cpu_cores: str = _setup_field("cpu_cores")
    gpu: str = _setup_field("gpu")
    ram: str = _setup_field("ram")
    runs_on: str = _setup_field("runs_on")
    liked_most: str = Text
    missed_most: str = Text
    hurdles: str = Text
    other: str = Text
    altcha: str = Field(default="", max_length=8192)
    website: str = Field(default="", max_length=200)

    @field_validator("liked_most", "missed_most", "hurdles", "other")
    @classmethod
    def _free_text(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("features")
    @classmethod
    def _known_features(cls, value: list[str]) -> list[str]:
        if set(value) - FEATURE_SLUGS:
            raise ValueError("unknown feature")
        return sorted(set(value))
