"""Cut a GPX or TCX file down to its route while it is being read.

A file of 25 MB can grow into a gigabyte of objects once it is parsed, so it never is: its
elements go by one at a time, the few a route needs are written into small documents, and the
rest is dropped, names, notes and heart rate included. A file that goes past a limit is refused
on the spot, whatever is left of it.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr  # noqa: S406 - writes XML, reads none

# About three days at one point a second.
MAX_TRACK_POINTS = 250_000
# A real file has a dozen kinds of elements, ten levels and some eight elements a point.
MAX_NAMES = 1_000
MAX_DEPTH = 50
MAX_ELEMENTS = 3_000_000
_LONGEST_TEXT = 1_000
_READ_AT_ONCE = 64 * 1024
# A tag this long is no tag of a track.
_LONGEST_TAG = 512 * 1024
_POINTS_A_DOCUMENT = 10_000
_MAKERS = {"Creator", "Author"}


class TooMuch(Exception):
    """The file goes past a limit."""


class OtherRoot(Exception):
    """The file is another kind of XML."""


@dataclass(frozen=True)
class Schema:
    """What to keep: each parent with its children, and a point with what it can't miss."""

    root: str
    children: Mapping[str, tuple[str, ...]]
    attributes: Mapping[str, tuple[str, ...]]
    point: str
    needs: str
    # Of an element and all inside it, where a reader asks for one.
    namespaces: Mapping[str, str] = field(default_factory=dict)
    # The element a device sums up, and the sums to read from it. They never reach a parser.
    whole: str = ""
    totals: tuple[str, ...] = ()


class Sieve:
    """What the parser hands every element to. `makers` is who wrote the file, `totals` what it
    says of each whole recording in it."""

    def __init__(self, schema: Schema) -> None:
        self.makers: list[str] = []
        self.totals: list[dict[str, str]] = []
        self.elements = 0
        self._schema = schema
        self._names: set[str] = set()
        # The kept elements that are open, with the tag that opened each.
        self._open: list[tuple[str, str]] = []
        self._depth = 0
        self._skipping_from: int | None = None
        self._maker_at: int | None = None
        self._reads_maker = False
        self._text = ""
        self._point: list[str] | None = None
        self._is_whole = False
        self._points = self._points_here = 0
        self._document: list[str] = []
        self.ready: list[bytes] = []

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        self._depth += 1
        self.elements += 1
        self._names.update((tag, *attributes))
        if self.elements > MAX_ELEMENTS or self._depth > MAX_DEPTH or len(self._names) > MAX_NAMES:
            raise TooMuch
        name = _local(tag)
        self._text = ""
        if self._depth == 1:
            if name != self._schema.root:
                raise OtherRoot
            self.makers.append(attributes.get("creator", ""))
        self._look_for_the_maker(name)
        if self._skipping_from is not None:
            return
        if self._open and name not in self._schema.children.get(self._open[-1][0], ()):
            self._skipping_from = self._depth
            return
        self._keep(name, attributes)

    def _look_for_the_maker(self, name: str) -> None:
        if name in _MAKERS:
            self._maker_at = self._depth
        self._reads_maker = name == "Name" and self._maker_at == self._depth - 1

    def _keep(self, name: str, attributes: dict[str, str]) -> None:
        kept = {key: attributes.get(key, "") for key in self._schema.attributes.get(name, ())}
        if name in self._schema.namespaces:
            kept["xmlns"] = self._schema.namespaces[name]
        head = f"<{name}{''.join(f' {key}={quoteattr(value)}' for key, value in kept.items())}>"
        self._open.append((name, head))
        if name in self._schema.totals:
            return
        if name == self._schema.whole:
            self.totals.append({})
        if name == self._schema.point:
            self._point, self._is_whole = [], False
        self._write(head)

    def data(self, text: str) -> None:
        self._text += text
        if self._skipping_from is not None and not self._reads_maker:
            self._text = ""
        elif len(self._text) > _LONGEST_TEXT and not self._text.isspace():
            raise TooMuch

    def end(self, _tag: str) -> None:
        depth, self._depth = self._depth, self._depth - 1
        if self._reads_maker:
            self.makers.append(self._text)
            self._reads_maker = False
        if self._maker_at == depth:
            self._maker_at = None
        if self._skipping_from is not None:
            if self._skipping_from == depth:
                self._skipping_from, self._text = None, ""
            return
        name, _ = self._open.pop()
        if name in self._schema.totals:
            self.totals[-1][name] = self._text
            self._text = ""
            return
        if name not in self._schema.children:
            self._write(escape(self._text))
            self._is_whole |= name == self._schema.needs and bool(self._text)
        self._text = ""
        self._write(f"</{name}>")
        if name == self._schema.point:
            self._end_point()

    def _end_point(self) -> None:
        if self._is_whole and self._point:
            self._document += self._point
            self._points += 1
            self._points_here += 1
        self._point = None
        if self._points > MAX_TRACK_POINTS:
            raise TooMuch
        if self._points_here >= _POINTS_A_DOCUMENT:
            self._cut()

    def _cut(self) -> None:
        """Close the document here and open the next one inside the same elements."""
        closing = [f"</{name}>" for name, _ in reversed(self._open)]
        self.ready.append("".join([*self._document, *closing]).encode())
        self._document = [head for _, head in self._open]
        self._points_here = 0

    def _write(self, text: str) -> None:
        (self._document if self._point is None else self._point).append(text)

    def close(self) -> None:
        if self._points_here or not self._points:
            self._cut()


def documents(payload: bytes, sieve: Sieve) -> Iterator[bytes]:
    """The route of an XML file as small documents. One with a DTD, so with entities, fails."""
    from defusedxml.ElementTree import XMLParser

    parser = XMLParser(target=sieve, forbid_dtd=True)
    quiet = seen = 0
    for at in range(0, len(payload), _READ_AT_ONCE):
        parser.feed(payload[at : at + _READ_AT_ONCE])
        quiet = 0 if sieve.elements > seen else quiet + _READ_AT_ONCE
        seen = sieve.elements
        if quiet > _LONGEST_TAG:
            raise TooMuch
        while sieve.ready:
            yield sieve.ready.pop(0)
    parser.close()
    yield from sieve.ready


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]
