"""Why automation proposes a film or leaves one out, as text that can be said in any language.

A reason stays the English sentence the terminal, the logs and `auto suggest --json` print. It
also carries the template and values it was made from, so the web client can word it from the
interface catalogue (`ui.po`), where the template is the message id. `web/src/lib/reasons.ts`
registers every template; a test holds the two together.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal, Union


@dataclass(frozen=True)
class Day:
    """A date inside a reason, which each language writes its own way."""

    day: date
    style: Literal["date", "month", "month_name", "day_of_year"] = "date"

    def __str__(self) -> str:
        if self.style == "month":
            return f"{self.day:%B %Y}"
        if self.style == "month_name":
            return f"{self.day:%B}"
        if self.style == "day_of_year":
            return f"{self.day.day} {self.day:%B}"
        return self.day.isoformat()


# What a template can be filled with; several reasons read as one list.
Value = Union[int, str, Day, "Reason", tuple["Reason", ...]]


class Reason(str):
    """An English sentence that remembers how it was made.

    A string, so everything that prints, stores or sorts reasons keeps working; stored or sent
    as plain text it is only the English.
    """

    template: str
    params: Mapping[str, Value]

    def __new__(
        cls, text: str, template: str | None = None, params: Mapping[str, Value] | None = None
    ) -> Reason:
        """`template` is the catalogue's message id, the text itself when left out."""
        made = super().__new__(cls, text)
        made.template = text if template is None else template
        made.params = dict(params or {})
        return made


def because(template: str, **params: Value) -> Reason:
    """The reason `template` words with `params`."""
    return Reason(
        template.format_map({name: _english(value) for name, value in params.items()}),
        template,
        params,
    )


def named(text: str, label: str | None = None) -> Reason:
    """A name inside a reason (a season, a holiday, a kind of film): `text` in English, worded
    elsewhere as the interface's own `label` for it. A name the catalogue lacks stays as it is."""
    return Reason(text, label)


def _english(value: Value) -> str:
    return "; ".join(value) if isinstance(value, tuple) else str(value)
