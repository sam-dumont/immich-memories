"""Flash's score, rearranged to a film's plan: intro, build, quiet part, peak, outro."""

from __future__ import annotations

import re

import pytest

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.score_shape import (
    FilmShape,
    Part,
    plan_bars,
    shape_for_film,
    shape_score,
)

_PITCHES = "CDEFGABcdefgab"
_PLAN = (Part("intro", 4), Part("build", 16), Part("quiet", 8), Part("peak", 16), Part("outro", 8))


def _bar(number: int, units: int) -> str:
    """A bar whose notes say which one it is."""
    first, second = _PITCHES[number % 14], _PITCHES[number // 14]
    return f"{first}{units // 2}{second}{units - units // 2}"


def _score(
    sections=(("intro", 4), ("verse", 8), ("chorus", 8), ("outro", 4)),
    metre="4/4",
    units=16,
    voices=("Vocal", "Ins"),
    extra="",
) -> str:
    lines = ["X:1", f"M:{metre}", "L:1/16", "Q:1/4=120", "K:C"]
    number = 0
    for name, count in sections:
        lines.append(f"% {name}")
        for voice in voices:
            if voice:
                lines.append(f"V: {voice}")
            if voice == "Vocal":
                lines.append("".join(f'"C"z{units}|' for _ in range(count)))
            else:
                lines.append("".join(_bar(number + i, units) + "|" for i in range(count)))
        number += count
    return "\n".join(lines) + "\n" + extra


def _bars(score: str, voice: str = "Ins") -> list[str]:
    bars, current = [], ""
    for line in score.split("K:C\n")[1].splitlines():
        if line.startswith("V:"):
            current = line[2:].strip()
        elif not line.startswith("%") and current == voice:
            bars += line.split("|")[:-1]
    return bars


def _sounds(bar: str) -> bool:
    return any(c in "CDEFGABcdefgab" for c in bar.split('"')[-1])


def test_the_shaped_score_has_the_planned_bars_and_sections():
    shaped = shape_score(_score(), _PLAN)

    assert shaped.reason == ""
    read = parse_score(shaped.score)
    assert read is not None and len(read.metres) == 52 and read.bpm == 120
    assert [(n, b - a) for n, a, b in read.sections] == [
        ("intro", 4),
        ("verse", 16),
        ("breakdown", 8),
        ("chorus", 16),
        ("outro", 8),
    ]


# Four rhythms of one 4/4 bar in sixteenths, of four to six notes.
_RHYTHMS = (
    "{a}2{b}2{c}4{d}2{e}2{f}4",
    "{a}6{b}2{c}2{d}2{e}4",
    "z2{a}2{b}6{c}2{d}2{e}2",
    "{a}4{b}1{c}1{d}2{e}8",
)


def _busy(number: int) -> str:
    notes = {name: _PITCHES[(number + i) % 14] for i, name in enumerate("abcdef")}
    return _RHYTHMS[number % 4].format(**notes)


def _busy_score(voices=("Vocal", "Ins"), bar=_busy) -> str:
    own = _score(voices=voices)
    for number in range(23, -1, -1):
        for before in ("|", "\n"):
            own = own.replace(f"{before}{_bar(number, 16)}|", f"{before}{bar(number)}|")
    return own


def _count(bar: str) -> int:
    return len(re.findall("[A-Ga-g]", re.sub(r'"[^"]*"', "", bar)))


_SILENT_OPENING = _score().replace(f"{_bar(0, 16)}|{_bar(1, 16)}|", "Z|Z|")


@pytest.mark.parametrize(
    "own",
    [
        _score(),
        _score(voices=("",)),
        _busy_score(),
        _score((("intro", 4), ("verse", 4), ("chorus", 4))),
        _SILENT_OPENING.replace('"C"z16|', "Z|"),
    ],
    ids=["two voices", "one voice", "busy", "little material", "silent opening"],
)
def test_a_shaped_score_has_no_silent_bar_that_flash_did_not_leave_there(own):
    shaped = shape_score(own, _PLAN)

    assert shaped.reason == ""
    bars = _bars(shaped.score, "Ins" if "V:" in own else "")
    silent = [i for i, bar in enumerate(bars) if not _count(bar)]
    # Flash's own ending is kept as it is; nothing before it may fall silent.
    assert not [i for i in silent if i < 44]


def test_a_quiet_bar_is_the_first_note_of_flashs_bar_and_then_rest():
    own = _busy_score()

    quiet = _bars(shape_score(own, _PLAN).score)[20:27]

    firsts = {re.sub(r'"[^"]*"', "", bar).lstrip("z0123456789")[0] for bar in _bars(own)[:24]}
    assert all(_count(bar) == 1 and bar.endswith("8z8") for bar in quiet)
    assert {re.sub(r'"[^"]*"', "", bar)[0] for bar in quiet} <= firsts


def test_only_the_first_quiet_bar_names_a_chord_and_the_peak_names_its_own_again():
    shaped = shape_score(_busy_score(), _PLAN).score
    chords, tune = _bars(shaped, "Vocal")[20:29], _bars(shaped)[20:28]

    assert chords[0] == '"C"z16'
    assert chords[1:8] == ["z16"] * 7
    assert not any('"' in bar for bar in tune[1:])
    assert chords[8].startswith('"C"')


def test_the_quiet_part_leads_into_the_peak_with_flashs_own_pickup():
    own = _busy_score()

    shaped = _bars(shape_score(own, _PLAN).score)

    # The peak opens on the chorus, Flash's bar 12: the last quiet bar ends as its bar 11 did.
    assert shaped[28] == _bars(own)[12]
    assert shaped[27].endswith(_bars(own)[11][-2:])


def test_without_a_pickup_a_note_of_the_chord_is_held_into_the_peak():
    own = _busy_score(bar=lambda n: _busy(n) if n != 11 else "C8z8")

    assert _bars(shape_score(own, _PLAN).score)[27] == "=C16"


def test_the_peak_is_flashs_chorus_before_anything_else():
    own = _bars(_score())

    peak = _bars(shape_score(_score(), _PLAN).score)[28:44]

    assert peak[:8] == own[12:20]


def test_the_build_uses_other_passages_before_it_repeats_one():
    own = _score((("intro", 4), ("verse", 8), ("interlude", 8), ("chorus", 8), ("outro", 4)))

    build = _bars(shape_score(own, _PLAN).score)[4:20]

    assert len(set(build)) == 16


def test_a_passage_played_again_turns_differently():
    own = _score((("intro", 4), ("verse", 4), ("chorus", 4), ("outro", 4)))

    build = _bars(shape_score(own, _PLAN).score)[4:20]
    phrases = [tuple(build[i : i + 4]) for i in range(0, 16, 4)]

    assert all(a != b for a, b in zip(phrases, phrases[1:], strict=False))


@pytest.mark.parametrize(("metre", "units"), [("3/4", 12), ("6/8", 12), ("2/4", 8)])
def test_other_metres_keep_their_bar_length(metre, units):
    shaped = shape_score(_score(metre=metre, units=units), _PLAN)

    read = parse_score(shaped.score)
    assert shaped.reason == "" and len(read.metres) == 52
    assert set(read.metres) == {tuple(map(int, metre.split("/")))}


def test_a_score_with_one_unnamed_voice_is_shaped():
    shaped = shape_score(_score(voices=("",)), _PLAN)

    assert shaped.reason == "" and len(parse_score(shaped.score).metres) == 52


def test_a_tie_into_a_bar_that_no_longer_follows_is_dropped():
    own = _score().replace(_bar(3, 16) + "|", _bar(3, 16) + "-|")

    shaped = shape_score(own, _PLAN).score

    after = _bars(shaped)
    assert after[3].endswith("-") is (after[4] == _bars(own)[4])


@pytest.mark.parametrize(
    "score",
    [
        _score((("verse", 4),)),
        _score(extra="|: C16 :|\n"),
        _score(extra="V: Vocal\n[M:3/4]z12|\nV: Ins\n[M:3/4]C12|\n"),
        _score().replace("L:1/16\n", ""),
        "not a score",
    ],
    ids=["too short", "repeat sign", "metre change", "no unit length", "no score"],
)
def test_a_score_that_cannot_be_shaped_safely_comes_back_with_the_reason(score):
    shaped = shape_score(score, _PLAN)

    assert shaped.score == score and shaped.reason


def _bars_of(plan) -> dict[str, int]:
    return {part.role: part.bars for part in plan}


# Five invented films: (film, moment, calm before it, title card, ending card) in seconds.
_LONG_CALM = FilmShape(120.0, 72.0, 18.0, 3.5, 2.5)
_SHORT_CALM = FilmShape(120.0, 72.0, 7.0, 3.5, 2.5)
_NO_CALM = FilmShape(120.0, 72.0, 0.0, 3.5, 2.5)


@pytest.mark.parametrize(
    ("film", "bar_seconds", "plan"),
    [
        (_LONG_CALM, 2.0, {"intro": 2, "build": 26, "quiet": 8, "peak": 22, "outro": 2}),
        (_SHORT_CALM, 2.0, {"intro": 2, "build": 30, "quiet": 4, "peak": 22, "outro": 2}),
        (_NO_CALM, 2.0, {"intro": 2, "build": 34, "peak": 22, "outro": 2}),
    ],
    ids=["long calm", "short calm", "no calm"],
)
def test_the_quiet_part_lasts_as_long_as_the_films_calm(film, bar_seconds, plan):
    assert _bars_of(plan_bars(film, bar_seconds)) == plan


@pytest.mark.parametrize("bar_seconds", [1.125, 2.73], ids=["fast 2/4", "slow 4/4"])
def test_fast_and_slow_songs_give_the_quiet_part_about_the_same_seconds(bar_seconds):
    plan = _bars_of(plan_bars(_LONG_CALM, bar_seconds))

    assert plan["quiet"] * bar_seconds == pytest.approx(18.0, abs=bar_seconds)
    assert (plan["intro"] + plan["build"] + plan["quiet"]) * bar_seconds == pytest.approx(
        72.0, abs=bar_seconds
    )


@pytest.mark.parametrize("moment", [4.0, 114.0], ids=["opens the film", "closes the film"])
def test_a_moment_with_no_room_around_it_plays_through(moment):
    assert plan_bars(FilmShape(120.0, moment, 10.0), bar_seconds=2.0) == ()


def test_a_film_without_a_calm_lead_in_still_has_its_peak_on_the_moment():
    shaped = shape_for_film(_score(), FilmShape(film_seconds=89.0, moment_seconds=48.0))

    assert [(n, a) for n, a, _ in parse_score(shaped.score).sections][2] == ("chorus", 24)
    assert len(parse_score(shaped.score).metres) == 45


def test_a_verse_flash_wrote_twice_over_is_still_only_heard_the_same_once():
    """Flash often writes a verse again note for note: that is one passage, not two."""
    own = _score()
    verse = "".join(_bar(4 + i, 16) + "|" for i in range(4))
    again = "".join(_bar(8 + i, 16) + "|" for i in range(4))
    own = own.replace(again, verse)

    build = _bars(shape_score(own, _PLAN).score)[4:20]
    phrases = [tuple(build[i : i + 4]) for i in range(0, 16, 4)]

    assert len(set(phrases)) == len(phrases)
