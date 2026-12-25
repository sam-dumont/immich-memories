"""The score Flash writes before a song, read into bars and sections.

The layout (header, `V:` voice blocks, `%` section marks, `Z` rests) is the one of real Flash
scores; the notes here are made up.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.audio.abc_score import parse_score


def score(body: str, *, metre: str = "4/4", tempo: str = "1/4=120") -> str:
    return (
        f"X:1\nT:\nM:{metre}\nL:1/32\nQ:{tempo}\n"
        'V: Vocal clef=treble name="Vocal Melody" snm="Vocal"\n'
        'V: Ins clef=treble name="Ins Melody" snm="Inst."\n'
        f"K:Dm\n{body}"
    )


def block(section: str | None, vocal: str, ins: str) -> str:
    mark = f"% {section}\n" if section else ""
    return f"{mark}V: Vocal\n{vocal}\nV: Ins\n{ins}\n"


def test_bars_and_sections_are_read_from_a_score() -> None:
    body = (
        block("intro", 'Z2|z24"Dm"z8|"Dm"z32|', "Z|A4A4|z32|d4d2|")
        + block("intro", '"A"z32|"A"z32|', "A8|B8|")
        + block("verse", "Z4|", "A8|B8|C8|D8|")
    )

    read = parse_score(score(body, tempo="1/4=172"))

    assert read is not None
    assert read.bpm == 172
    assert read.metres == ((4, 4),) * 10
    assert read.sections == (("intro", 0, 6), ("verse", 6, 10))


def test_the_notes_of_every_voice_are_read_with_their_places_and_pitches() -> None:
    # D minor flattens B; a natural holds to the end of its bar; a tie strikes once.
    body = block("intro", "Z|z32|", '"Dm"A8B8=B8B8-|B8^c8z16|')

    read = parse_score(score(body))

    assert read is not None
    assert read.notes == ((0.0, 9), (1.0, 10), (2.0, 11), (3.0, 11), (5.0, 1))


def test_a_change_of_metre_inside_the_score_holds_from_its_bar_on() -> None:
    body = block(
        "intro",
        '[M:3/8]z12|[M:7/8]"Dm"z28|"Dm"z28|',
        "[M:3/8]z12|[M:7/8]D8|E8|",
    )

    read = parse_score(score(body, metre="7/8"))

    assert read is not None
    assert read.metres == ((3, 8), (7, 8), (7, 8))


def test_a_metre_line_in_the_body_changes_the_bars_after_it() -> None:
    body = "V: Vocal\nz32|\nM:3/4\nz24|z24|\n"

    read = parse_score(score(body))

    assert read is not None
    assert read.metres == ((4, 4), (3, 4), (3, 4))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not a score",
        score(block("intro", "z32|", "z32|"), tempo="fast"),
        score(block("intro", "z32|z32|", "z32|")),
        score(block("intro", "z32|z32", "z32|z32")),
        score(block("intro", "|:z32:|", "|:z32:|")),
        score(block("intro", "z32|[Q:1/4=90]z32|", "z32|z32|")),
        score(block("intro", "z32|", "z32|") + "Q:1/4=90\n"),
        score(""),
    ],
    ids=[
        "empty",
        "no-header",
        "no-tempo",
        "voices-disagree",
        "unfinished-bar",
        "repeat",
        "inline-tempo-change",
        "tempo-change",
        "no-bars",
    ],
)
def test_a_score_that_cannot_be_read_exactly_is_refused(text: str) -> None:
    assert parse_score(text) is None


def test_chord_symbols_are_read_with_where_they_sound(tmp_path: Path) -> None:
    path = tmp_path / "song.abc"
    path.write_text(score(block("intro", '"Am"z32|"F#m7"z16"C/G"z16|"odd"z32|', "C32|C32|C32|")))

    chords = parse_score(path.read_text()).chords

    assert chords == ((0, (9, 0, 4), 9), (4, (6, 9, 1, 4), 6), (6, (0, 4, 7), 7))
