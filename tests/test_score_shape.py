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
        # The quiet part is no section of its own to Flash.
        ("verse", 24),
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


def test_a_quiet_bar_keeps_the_tune_at_half_its_pace():
    """The first note of each half of Flash's bar, held to the end of that half."""
    own = _busy_score()

    quiet = _bars(shape_score(own, _PLAN).score)[20:28]

    assert all(re.fullmatch(r"((z\d)?[A-Ga-g]\d){2}", bar) for bar in quiet), quiet
    assert parse_score(shape_score(own, _PLAN).score) is not None
    assert not set(quiet) & set(_bars(own))


def test_the_quiet_part_keeps_its_own_chord_on_every_bar():
    chords = _bars(shape_score(_busy_score(), _PLAN).score, "Vocal")[20:29]

    assert chords == ['"C"z16'] * 9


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


_CHAPTERS = (40.0, 80.0, 160.0)


def _quiet_stretches(film: FilmShape) -> list[tuple[int, int]]:
    stretches = []
    start = 0
    for part in plan_bars(film, bar_seconds=2.0):
        if part.role == "quiet":
            stretches.append((start, start + part.bars))
        start += part.bars
    return stretches


def test_each_chapter_opens_after_two_quiet_bars():
    film = FilmShape(200.0, 120.0, chapter_seconds=_CHAPTERS)

    assert plan_bars(film, bar_seconds=2.0) == (
        Part("intro", 4),
        Part("build", 14),
        Part("quiet", 2),
        Part("build", 18),
        Part("quiet", 2),
        Part("build", 20),
        Part("peak", 18),
        Part("quiet", 2),
        Part("build", 12),
        Part("outro", 8),
    )


def test_a_long_video_gets_its_full_six_quiet_bars():
    film = FilmShape(200.0, 120.0, video_stretches=((40.0, 52.0),))

    assert _quiet_stretches(film) == [(20, 26)]


def test_videos_take_priority_over_chapters_and_leave_the_calm_and_peak_alone():
    film = FilmShape(
        120.0,
        60.0,
        quiet_seconds=16.0,
        chapter_seconds=(24.0, 40.0, 90.0),
        # Too short, in the calm, across the moment, too soon after it, then one that fits.
        video_stretches=((18.0, 20.0), (48.0, 52.0), (40.0, 84.0), (72.0, 80.0), (80.0, 94.0)),
    )

    assert _quiet_stretches(film) == [(10, 12), (22, 30), (40, 47)]


def test_without_a_biggest_moment_the_chapters_still_get_quiet_bars():
    film = FilmShape(200.0, None, chapter_seconds=(40.0, 80.0))

    assert _quiet_stretches(film) == [(18, 20), (38, 40)]
    assert all(part.role != "peak" for part in plan_bars(film, bar_seconds=2.0))


def test_without_a_moment_or_a_quiet_stretch_the_song_plays_through():
    assert plan_bars(FilmShape(200.0, None), bar_seconds=2.0) == ()


def test_of_two_chapters_four_seconds_apart_only_the_first_gets_a_quiet_part():
    film = FilmShape(200.0, 120.0, chapter_seconds=(40.0, 44.0))

    assert _quiet_stretches(film) == [(18, 20)]


def test_a_four_minute_film_has_room_for_four_extra_quiet_parts():
    film = FilmShape(240.0, None, chapter_seconds=tuple(range(20, 241, 20)))

    assert _quiet_stretches(film) == [(8, 10), (18, 20), (28, 30), (38, 40)]


def test_each_chapter_starts_a_new_section_in_the_score():
    film = FilmShape(200.0, 120.0, chapter_seconds=_CHAPTERS)
    own = _score((("intro", 4), ("verse", 64), ("chorus", 24), ("outro", 8)))

    shaped = shape_for_film(own, film)

    assert shaped.reason == ""
    assert [(name, start) for name, start, _ in parse_score(shaped.score).sections] == [
        ("intro", 0),
        ("verse", 4),
        ("bridge", 20),
        ("verse", 40),
        ("chorus", 60),
        ("bridge", 80),
        ("outro", 92),
    ]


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
