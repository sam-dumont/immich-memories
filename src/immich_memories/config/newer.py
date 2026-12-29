"""What a newer version wrote into the settings and this one doesn't know.

Going back to an older version must not lock anybody out of the app. A section or a choice this
version doesn't know is named and left out, as an unknown key inside a section already is. The
exception is a setting whose default could open the app, move a credential or show more pictures
than the owner allowed: there the app stops and says so.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from difflib import get_close_matches
from typing import Any

from pydantic import BaseModel, ValidationError

from immich_memories.config.unknown import field_of, nested_model

Path = tuple[str, ...]

# Who gets in, which hosts are spoken to and with which credential, and who may see the film.
_PROTECTED = ("auth", "server", "database", "immich", "network", "render", "llm")
_PROTECTED_KEYS = ("defaults.sharing",)
# Not from a newer version: `Config` refuses these two itself and says what to change.
_REFUSED_BY_NAME = ("title_llm", "advanced")
_UNKNOWN_CHOICE = ("literal_error", "enum")

_left_out: ContextVar[tuple[Path, ...]] = ContextVar("settings_left_out", default=())


def is_protected(key: str) -> bool:
    """Whether a setting is about security or privacy, so its value is never replaced silently."""
    return key.split(".", 1)[0] in _PROTECTED or key in _PROTECTED_KEYS


def known_sections(model: type[BaseModel], data: dict[str, Any]) -> dict[str, Any]:
    """`data` without the sections `model` has never heard of."""
    return {
        name: value
        for name, value in data.items()
        if name in _REFUSED_BY_NAME or not isinstance(name, str) or field_of(model, name)
    }


def unknown_sections(model: type[BaseModel], data: dict[str, Any]) -> list[str]:
    """The names `known_sections` leaves out."""
    return [name for name in data if name not in known_sections(model, data)]


def did_you_mean(model: type[BaseModel], key: str) -> str:
    """` (did you mean x?)` when an unknown section looks like a misspelt one, else nothing."""
    if "." in key:
        return ""
    close = get_close_matches(key.lower(), list(model.model_fields), n=1, cutoff=0.75)
    return f" (did you mean {close[0]}?)" if close else ""


def unknown_choices(model: type[BaseModel], error: ValidationError) -> tuple[Path, ...]:
    """The settings whose value this version doesn't know, or none when something else is wrong too."""
    problems: dict[Path, list[Mapping[str, Any]]] = {}
    for detail in error.errors(include_input=False, include_url=False):
        problems.setdefault(_setting(model, detail["loc"]), []).append(detail)
    for path, details in problems.items():
        a_choice = any(detail["type"] in _UNKNOWN_CHOICE for detail in details)
        if not path or not a_choice or is_protected(".".join(path)):
            return ()
    return tuple(problems)


def _setting(model: type[BaseModel], loc: tuple[int | str, ...]) -> Path:
    """The setting an error is about: its location without a union's branch or a list's index."""
    path: list[str] = []
    inside: type[BaseModel] | None = model
    for part in loc:
        field = field_of(inside, part) if inside is not None and isinstance(part, str) else None
        if field is None:
            break
        path.append(str(part))
        inside = nested_model(field.annotation)
    return tuple(path)


@contextmanager
def leaving_out(paths: tuple[Path, ...]) -> Iterator[None]:
    """Build a `Config` in this block as if nobody had set the settings at `paths`."""
    token = _left_out.set(paths)
    try:
        yield
    finally:
        _left_out.reset(token)


def without_left_out(data: Any) -> Any:
    """`data`, all sources merged, without the settings `leaving_out` names."""
    if not isinstance(data, dict):
        return data
    for path in _left_out.get():
        data = _without(data, path)
    return data


def _without(data: dict[str, Any], path: Path) -> dict[str, Any]:
    name, *rest = path
    if name not in data:
        return data
    if not rest:
        return {key: value for key, value in data.items() if key != name}
    inside = data[name]
    return data | {name: _without(inside, tuple(rest))} if isinstance(inside, dict) else data
