"""Where a title breaks into lines.

A title is broken at spaces, and between the characters of a script that
writes without them (Chinese, Japanese), never before punctuation. The dot or
bar the app puts between a title's parts ("23 December · 2008–2025") is the
first place to break, and goes when the line breaks there: the break already
says what it said. An arrow or a dash means "to", so it stays at the end of
its line. A bare year stays with the word before it ("ÉTÉ 2025") and a day
with its month ("24 juin", "June 24"). A break that would put the title on
more lines than it may have, and so shrink its text, loses to one that does
not. Of the ways left, `_line_cost` picks: nothing short left alone on a line,
then the fewest lines, then the most even.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple
from unicodedata import category, east_asian_width

# Written as its own word between two parts of a title, and dropped at a break.
_DROPPED_AT_A_BREAK = frozenset("·・•|")
# Written as its own word too, but it carries a meaning: "Copenhagen → Nordkapp".
_KEPT_AT_A_BREAK = frozenset("→–—")
# A word this short reads as a leftover on a line of its own: "Kit", "24", "de".
_SHORT_WORD = 3
MAX_TITLE_LINES = 3
"""Most lines a title may wrap to before its font shrinks instead."""

Cost = tuple[float, ...]


class _Unit(NamedTuple):
    """A piece no line breaks inside, and what is written before it on the same line."""

    text: str
    before: str = ""
    # The rest of a hyphenated name, which only starts a line when nothing else fits.
    inside_a_name: bool = False

    @property
    def opens_a_part(self) -> bool:
        return self.before.strip() in _DROPPED_AT_A_BREAK if self.before.strip() else False


def _no_space_script(char: str) -> bool:
    return east_asian_width(char) in ("W", "F") and char.isalpha()


def _sticks_to_previous(char: str) -> bool:
    """Punctuation and length marks never begin a line."""
    return category(char)[0] == "P" or category(char) == "Lm"


def _pieces(word: str) -> list[str]:
    """A word cut where a line may break inside it: between CJK characters."""
    pieces: list[str] = []
    for char in word:
        breakable = pieces and _no_space_script(char) and _no_space_script(pieces[-1][-1])
        if breakable and not _sticks_to_previous(char):
            pieces.append(char)
        elif pieces:
            pieces[-1] += char
        else:
            pieces.append(char)
    return pieces


def _is_number(word: str) -> bool:
    return word.rstrip(".,").isdigit()


def _name_parts(word: str) -> list[str]:
    """ "Maximilienne-Alexandrine" at its hyphen, which stays on the first part."""
    parts = word.split("-")
    if len(parts) < 2 or not all(part[:1].isalpha() for part in parts):
        return [word]
    return [f"{part}-" for part in parts[:-1]] + [parts[-1]]


def _sticks_together(piece: str, word: str) -> bool:
    """Whether `word` stays on the line of the piece before it.

    A day number takes its month, and a year the word before it; a whole date
    ("24 juin 2021", "June 24, 2021") may still break before its year.
    """
    words = piece.split()
    if word in _KEPT_AT_A_BREAK or _is_number(piece):
        return True
    return _is_number(word) and not (_is_number(words[0]) or _is_number(words[-1]))


def _units(text: str, too_wide: Callable[[str], bool], split_names: bool) -> list[_Unit]:
    """The pieces of `text` a line may break between.

    Spaces first; a word is cut between its CJK characters only when it is
    wider than a line on its own, so "イタリア" is not split while it fits.
    """
    units: list[_Unit] = []
    before = ""
    for word in text.split():
        if word in _DROPPED_AT_A_BREAK and units:
            before = f" {word} "
            continue
        if units and before == " " and _sticks_together(units[-1].text, word):
            units[-1] = units[-1]._replace(text=f"{units[-1].text} {word}")
            continue
        names = _name_parts(word) if split_names else [word]
        for part, name in enumerate(names):
            for at, piece in enumerate(_pieces(name) if too_wide(name) else [name]):
                units.append(_Unit(piece, before, inside_a_name=part > 0 and at == 0))
                before = ""
        before = " "
    return units


def _written(units: list[_Unit]) -> str:
    return units[0].text + "".join(unit.before + unit.text for unit in units[1:])


def _left_alone(line: str) -> bool:
    """One short word, or one character of a script whose words are a character or two."""
    if any(_no_space_script(char) for char in line):
        return len(line) == 1
    return " " not in line and len(line.strip(".,")) <= _SHORT_WORD


def _line_cost(units: list[_Unit], start: int, end: int, slack: float) -> Cost:
    """What setting `units[start:end]` on one line costs, worst fault first."""
    line = units[start:end]
    opens = start == 0 or units[start].opens_a_part
    closes = end == len(units) or units[end].opens_a_part
    whole_parts = opens and closes
    text = _written(line)
    return (
        float(start > 0 and units[start].inside_a_name),
        # A whole part of the title is no leftover, however short: "Kit" over "2003–2026".
        float(_left_alone(text) and not whole_parts),
        # The end of one part sharing a line with the next reads as one phrase.
        float(any(unit.opens_a_part for unit in line[1:]) and not whole_parts),
        1.0,
        # "Le voyage à" over "Paris": a one-letter word belongs to the word after it.
        float(not closes and len(text.split()[-1]) == 1 and text[-1].isalpha()),
        slack**2,
    )


def _best_lines(
    units: list[_Unit], measure: Callable[[str], float], limit: float, max_lines: int
) -> list[str]:
    """The cheapest way to set the units on at most `max_lines` lines, else on the fewest.

    A piece wider than `limit` on its own still gets a line of its own.
    """
    # best[end][count]: the cost of setting the units before `end` on `count` lines, and
    # where the last of them starts.
    best: list[dict[int, tuple[Cost, int]]] = [{0: ((0.0,) * 6, 0)}]
    for end in range(1, len(units) + 1):
        choices: dict[int, tuple[Cost, int]] = {}
        for start in range(end - 1, -1, -1):
            width = measure(_written(units[start:end]))
            if width > limit and start < end - 1:
                break
            cost = _line_cost(units, start, end, max(0.0, 1 - width / limit))
            for count, (so_far, _) in best[start].items():
                total = tuple(a + b for a, b in zip(so_far, cost, strict=True)), start
                choices[count + 1] = min(total, choices.get(count + 1, total))
        best.append(choices)
    ways = best[-1]
    allowed = [count for count in ways if count <= max_lines] or [min(ways)]
    count, end = min(allowed, key=lambda lines: ways[lines]), len(units)
    lines: list[str] = []
    while end:
        start = best[end][count][1]
        lines.append(_written(units[start:end]))
        end, count = start, count - 1
    return lines[::-1]


def wrap_lines(
    text: str,
    font,
    max_width: float,
    *,
    max_lines: int = MAX_TITLE_LINES,
    split_names: bool = False,
) -> list[str]:
    """`text` broken into lines no wider than `max_width`, at the places a person would.

    More than `max_lines` lines come back only when no way of breaking it needs fewer.
    `split_names` lets a hyphenated name break at its hyphen when it has to. A piece wider
    than `max_width` on its own (one long word) still gets a line of its own; fitting it is
    the font size's job.
    """

    def measure(line: str) -> float:
        left, _, right, _ = font.getbbox(line)
        return right - left

    if measure(text) <= max_width:
        return [text]
    units = _units(text, lambda word: measure(word) > max_width, split_names)
    if not units:
        return [text]
    if "," in text and not any(unit.opens_a_part for unit in units):
        head, tail = (part.strip() for part in text.split(",", 1))
        parts = [f"{head},", tail]
        if all(measure(p) <= max_width and not _left_alone(p) for p in parts):
            return _without_a_dates_comma(parts)
    return _without_a_dates_comma(_best_lines(units, measure, max_width, max_lines))


def _without_a_dates_comma(lines: list[str]) -> list[str]:
    """ "June 24," over "2021" says no more than "June 24" over "2021"."""
    return [
        line.removesuffix(",") if after.isdigit() else line
        for line, after in zip(lines, [*lines[1:], ""], strict=True)
    ]


def keeps_parts_apart(lines: list[str]) -> bool:
    """Whether every part of the title starts a line of its own."""
    return not any(mark in line.split() for line in lines for mark in _DROPPED_AT_A_BREAK)


def fits(lines: list[str], font, max_width: float) -> bool:
    """Whether every line is inside `max_width`."""
    return all(font.getbbox(line)[2] - font.getbbox(line)[0] <= max_width for line in lines)
