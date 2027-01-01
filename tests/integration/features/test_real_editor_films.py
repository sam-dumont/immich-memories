"""Whole films chosen by the real Basic editor on the fixture library, checked against its rules.

A year, a trip and a person film go through `generate` with production selection (no model, no
scripted editor; see `real_editor.py`), are rendered, and are read back from what the run
recorded: the cut its attempt kept, `runs story`, `runs why` and the film file. Each one is held
to the editing rules the docs promise (how-it-chooses/ and reference/selection-internals/):

- a favourite wins its moment, and the near-identical frames beside it never join it;
- the film plays in capture order;
- a starred screenshot and a starred photographed form stay out all the same;
- a person film shows only pictures that person is recognised on;
- every shot says why it plays, in words: no telemetry, no reader vocabulary, no story title;
- the film keeps to the length it was asked for.

Every expectation is derived from the fixture library's own pictures (`fake_library.py`).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from itertools import pairwise
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.units import JOIN, Unit
from immich_memories.processing.drawn_joins import COLOUR, DRAWN_JOINS, INSET
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import CAST, HELD_PICTURES, HOME, LIBRARY, Picture
from tests.features.cli_harness import OutboundTrap, film_facts, films_under
from tests.integration.features.film_slice import stretches_apart
from tests.integration.features.real_editor import (
    SERVED,
    EditedFilm,
    cut_of,
    generate,
    home_on,
    library_with_held,
    run,
)

# The held pictures (a starred screenshot and form) sit only on a fake Immich of the test's own:
# seeding them into the shared real library would put them in every other test's pool.
pytestmark = pytest.mark.fake_immich_only(
    "films a fake Immich of its own that adds the held pictures to the library"
)

YEAR = LIBRARY[0].taken_at[:4]
_RENDER = ("--include-photos", "--no-music", "--quiet")
# What ffprobe reads past the planned length: the last frame's own duration and AAC priming.
_CONTAINER_SLACK = 0.5


@pytest.fixture
def held_immich(tmp_path: Path, fake_immich: FakeImmichServer):
    """This test's own fake Immich: the library, plus the starred pictures that must stay out."""
    with library_with_held(tmp_path / "immich", fake_immich) as server:
        yield server


@pytest.fixture
def home(tmp_path: Path, held_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    return home_on(tmp_path / "home", held_immich, outbound_trap.env())


@pytest.fixture
def home_with_effects(tmp_path: Path, held_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    chosen = {
        "IMMICH_MEMORIES_EFFECTS__LEVEL": "auto",
        # WHY a named style: "auto" draws one by lot for every render, and a film is compared
        # with its re-render here.
        "IMMICH_MEMORIES_TITLE_SCREENS__STYLE_MODE": "modern_warm",
        # Compare joins over identical cards. Auto can animate the opening on CPU.
        "IMMICH_MEMORIES_TITLE_SCREENS__ANIMATED_BACKGROUND": "false",
        # The title and the ending go through a blur of the pictures otherwise.
        "IMMICH_MEMORIES_TITLE_SCREENS__FADE_COLOR": "white",
        # Photos filling the screen would differ from the plain re-render in every shot.
        # `test_photo_framing.py` checks that look.
        "IMMICH_MEMORIES_DEFAULTS__SCALE_MODE": "blur",
    }
    return home_on(tmp_path / "home", held_immich, outbound_trap.env() | chosen)


# ── the rules, read on a finished cut ────────────────────────────────────────

# Two stills of one scene this close in time are one picture taken twice.
_NEAR_IDENTICAL_SECONDS = 120


def _scene(picture: Picture) -> list[Picture]:
    """A picture and the near-identical frames the library holds beside it (minutes apart)."""
    return [p for p in SERVED.values() if p.scene == picture.scene]


def assert_capture_order(film: EditedFilm) -> None:
    kept = film.kept()
    assert [p.taken_at for p in kept] == sorted(p.taken_at for p in kept), [
        p.asset_id for p in kept
    ]
    assert [s.at for s in film.shots] == sorted(s.at for s in film.shots)
    assert [s.day for s in film.shots] == [p.day for p in kept]


def assert_favourites_win_their_moment(film: EditedFilm) -> None:
    """Where a moment holds a star, the star plays for it, by the editor's moments and the library's.

    A video beside it is a shot of its own (a video is never a repeat of a still), so it may
    play too; a still never takes the star's place.
    """
    pool = film.pool()
    kept = {p.asset_id for p in film.kept()}
    for picture in film.kept():
        starred = {
            p.asset_id
            for p in SERVED.values()
            if p.is_favorite
            and p.asset_id in pool
            and (p.asset_id in film.moment_of(picture) or p.scene == picture.scene)
        }
        if not starred or picture.asset_id in starred:
            continue
        assert picture.is_video and starred & kept, (
            f"{picture.asset_id} plays for a moment whose favourite {sorted(starred)} does not"
        )


def _seconds_apart(left: Picture, right: Picture) -> float:
    def instant(picture: Picture) -> datetime:
        return datetime.fromisoformat(picture.taken_at.replace("Z", "+00:00"))

    return abs((instant(left) - instant(right)).total_seconds())


def _twins(film: EditedFilm, picture: Picture, later: list[Picture]) -> list[Picture]:
    """The later stills that are this one taken twice.

    A lone photo of the canvas's other shape gets a partner of its own occasion on its
    screen, however close in time (`shared_partners`); those two are twins only when the
    library calls the later one a near-copy.
    """
    leads = {row["asset_id"]: row.get("partner_of") for row in film.carriers}

    def partners(other: Picture) -> bool:
        return (
            picture.asset_id == leads[other.asset_id] or other.asset_id == leads[picture.asset_id]
        )

    return [
        p
        for p in later
        if p.scene == picture.scene
        and _seconds_apart(p, picture) <= _NEAR_IDENTICAL_SECONDS
        and (not partners(p) or "near-copy" in (p.drop_reason or ""))
    ]


def assert_one_frame_per_moment(film: EditedFilm) -> None:
    """Near-identical stills (the same scene, minutes apart) compete for one place.

    A scene is one photographer's run of shots without a long gap, so two of its stills half
    an hour apart are two pictures; two taken within a couple of minutes are the same one,
    unless one was put beside the other on purpose.
    """
    stills = [p for p in film.kept() if not p.is_video]
    for index, picture in enumerate(stills):
        twins = _twins(film, picture, stills[index + 1 :])
        assert not twins, [picture.asset_id, *(p.asset_id for p in twins)]


def assert_held_out(home, film: EditedFilm) -> list[Picture]:
    """Each held picture the period holds reached the editor, starred, and stayed out.

    `runs why` names the hold: the screen size of a screenshot, the document Immich's OCR read.
    """
    held = [p for p in HELD_PICTURES if p.asset_id in film.pool()]
    kept = {p.asset_id for p in film.kept()}
    for picture in held:
        assert picture.is_favorite
        assert picture.asset_id not in kept, f"{picture.asset_id} plays in the film"
        why = run(home, "runs", "why", picture.asset_id, "--run", film.run_id)
        assert why.returncode == 0, why.explain()
        named = "document" if picture.ocr else "screenshot"
        assert named in why.stdout and "passed the final cut" not in why.stdout, why.stdout
    return held


def assert_vouched_before_a_favourite_leaves(film: EditedFilm) -> None:
    """A favourite is never dropped while a shot nothing vouches for still plays."""
    kept = film.kept()
    held = {p.asset_id for p in HELD_PICTURES}
    left_out = [
        p
        for p in SERVED.values()
        if p.is_favorite
        and p.asset_id in film.pool()
        and p.asset_id not in held
        and p not in kept
        and not any(k.scene == p.scene for k in kept)
    ]
    if left_out:
        unvouched = [p.asset_id for p in kept if not (p.is_favorite or p.is_video or p.people)]
        assert not unvouched, (
            f"{[p.asset_id for p in left_out]} left out while {unvouched} play, vouched for by nothing"
        )


# What a reason must never print: the reader's own words, the line's timestamps, detector heads
# and labels, framing numbers, resolutions and the media tag (#2487).
_NOT_WORDS = re.compile(
    r"capture group|best frame of its moment|\d{4}-\d\d-\d\d|\d\d:\d\d|=|%|\d+x\d+"
    r"|subject-framing|resolution|VIDEO \d|\b(?:posing|sport-active|eating-drinking|sightseeing"
    r"|animal-nature|celebration|working)\b"
)
_REASON_CHARS = 80


def assert_every_shot_says_why_in_words(film: EditedFilm) -> None:
    """Each shot's reason, in the plan and in `runs story`, is a short line a person would write."""
    titles = {e["episode"]: e["title"] for e in film.plan["story"]["episodes"]}
    for row in film.carriers:
        why = str(row.get("why") or "")
        title = titles.get(row.get("story_episode"), "")
        assert why and len(why) <= _REASON_CHARS, (row["asset_id"], why)
        assert not _NOT_WORDS.search(why), (row["asset_id"], why)
        assert not title or not why.startswith(title), (row["asset_id"], why)
    # `runs story` prints "<story label>: <reason>"; the label is the story's, the reason the shot's.
    reasons = [shot.why.split(": ", 1)[-1] for shot in film.shots]
    assert reasons and not any(_NOT_WORDS.search(reason) for reason in reasons), reasons


def _looking_time(film: EditedFilm) -> float:
    """Seconds the shared screens hold past one shot's own, on top of the film's length."""
    shown = dict(zip((r["asset_id"] for r in film.carriers), film.shots, strict=True))
    planned = {row["asset_id"]: float(row["seconds"]) for row in film.carriers}
    screens = {tuple(r["slot"]) for r in film.carriers if len(r.get("slot") or ()) > 1}
    return sum(
        max(0.0, shown[screen[0]].seconds - max(planned[key] for key in screen))
        for screen in screens
    )


def assert_within(film: EditedFilm, seconds: float) -> None:
    allowed = seconds + _looking_time(film) + _CONTAINER_SLACK
    assert film_facts(film.film).duration <= allowed, film.output


def assert_the_editing_rules(home, film: EditedFilm) -> None:
    assert film.kept(), film.output
    assert_capture_order(film)
    assert_favourites_win_their_moment(film)
    assert_one_frame_per_moment(film)
    assert_vouched_before_a_favourite_leaves(film)
    assert_held_out(home, film)
    assert_every_shot_says_why_in_words(film)


def _planned_joins(film: EditedFilm) -> list[Unit]:
    """What the dynamic plan lies over the cut: joins of different kinds, and no other length."""
    plan = read_dynamic_plan(Path(film.plan["__attempt_dir__"]))
    assert plan is not None and plan.lengths == {}
    assert {unit.kind for unit in plan.units} == {JOIN}, plan.units
    kinds = [unit.effect for unit in plan.units]
    assert set(kinds) <= DRAWN_JOINS and len(set(kinds)) == len(kinds), kinds
    return list(plan.units)


def _shot_times(film: EditedFilm) -> dict[str, list[float]]:
    """The second each shot begins at and how long it lasts, from the run's own record:
    `runs story` tells the whole second only."""
    return json.loads((film.film.parent / "run_metadata.json").read_text())["shot_times"]


def _but_for_shared_screens(
    film: EditedFilm, stretches: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """These stretches without the first second of each shared screen: its pictures are there from
    its first frame in a film with effects, and come in one way or another in a film without."""
    times = _shot_times(film)
    begin = [times[row["asset_id"]][0] for row in film.carriers if len(row.get("slot") or ()) > 1]
    return [
        (start, end)
        for start, end in stretches
        if not any(at - 0.1 <= start and end < at + 1 for at in begin)
    ]


def assert_a_few_joins_are_drawn_over_the_same_film(home, film: EditedFilm) -> None:
    """The app's own joins stand on cuts between two shots that follow each other, and the film
    is otherwise the one it is without them: as long, and the same picture everywhere else, but for
    the start of a photo's own move and the way the pictures of a shared screen come in."""
    joins = _planned_joins(film)
    kept = [picture.asset_id for picture in film.kept()]
    places = [kept.index(join.chosen[0]) for join in joins]
    assert [join.chosen[1] for join in joins] == [kept[place + 1] for place in places]
    # The film opens on its first shot, and no shot has a join on both sides.
    assert places[0] > 0 and all(b - a > 1 for a, b in pairwise(places)), places
    for join in joins:
        before, after = (SERVED[asset_id] for asset_id in join.chosen)
        # These two let a photo in to be looked at; the small one covers no face, so it needs a
        # photo under it too.
        assert join.effect not in {COLOUR, INSET} or not after.is_video, join
        assert join.effect != INSET or not before.is_video, join

    films = set(films_under(home.videos))
    off = {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
    plain = run(home, "runs", "render", film.run_id, "--no-music", env=off)
    assert plain.returncode == 0, plain.explain()
    [without] = set(films_under(home.videos)) - films
    # While a join is drawn the film shows something else, for under two seconds. A photo full of
    # small windows is up to 22 levels from itself a second further on in its move.
    drawn = _but_for_shared_screens(film, stretches_apart(film.film, without, by=25))
    assert len(drawn) == len(joins), drawn
    assert all(end - start < 2 for start, end in drawn), drawn
    # A photo already moves while it comes in, so it starts a little ahead. It is back where it
    # would have been before it leaves, and from there on, the ending too, the film is the same.
    apart = _but_for_shared_screens(film, stretches_apart(film.film, without, by=3))
    assert len(apart) == len(joins), apart
    times = _shot_times(film)
    for join, (start, end) in zip(joins, apart, strict=True):
        (begins, _), (cuts, lasts) = (times[asset_id] for asset_id in join.chosen)
        assert begins <= start and end < cuts + lasts, (join.chosen, begins, cuts, lasts, apart)


# ── the films ────────────────────────────────────────────────────────────────


@pytest.mark.feature(
    "selection.real-editor-rules",
    "privacy.documents-held",
    "memory-type.year-in-review",
    "generate.duration",
    "runs.story",
)
def test_a_year_through_the_real_editor_keeps_its_rules_and_its_minute(home):
    seconds = 60
    year = generate(
        home,
        "--memory-type",
        "year_in_review",
        "--year",
        YEAR,
        "--duration",
        str(seconds),
        *_RENDER,
    )

    assert_the_editing_rules(home, year)
    # Both held pictures fall in the year, so both reached the editor and both stayed out.
    assert {p.asset_id for p in assert_held_out(home, year)} == {p.asset_id for p in HELD_PICTURES}
    assert f"Duration {seconds}s, set by --duration" in year.output, year.result.explain()
    assert_within(year, seconds)


def _away(picture: Picture) -> bool:
    """Taken more than a day's drive from home: over a degree of latitude or longitude away.

    Only a picture whose file holds GPS can say where it was taken.
    """
    place = picture.place
    return place is not None and (
        abs(place.latitude - HOME.latitude) > 1 or abs(place.longitude - HOME.longitude) > 1
    )


@pytest.mark.feature("cut.include-exclude", "memory-type.trip")
def test_trip_keeps_requested_photos_and_leaves_out_excluded_favourites(home):
    # Two unstarred photos on different days, and the two favourites the trip normally shows.
    keep = ("north-0716-0184", "north-0722-0411")
    leave = ("north-0716-0196", "north-0721-0339")
    plan = cut_of(
        home,
        "--memory-type", "trip", "--year", YEAR, "--trip-index", "1",
        "--duration", "60", *_RENDER,
        "--include", keep[0], "--include", keep[1],
        "--exclude", leave[0], "--exclude", leave[1],
    )  # fmt: skip

    shown = {row["asset_id"] for row in plan["carriers"]}
    assert set(keep) <= shown
    assert shown.isdisjoint(leave)


@pytest.mark.feature("selection.real-editor-rules", "privacy.documents-held", "memory-type.trip")
def test_a_trip_through_the_real_editor_films_the_time_away_by_its_rules(home):
    away = [p for p in LIBRARY if _away(p)]
    trip = generate(
        home,
        "--memory-type",
        "trip",
        "--year",
        YEAR,
        "--near-date",
        min(p.day for p in away),
        *_RENDER,
    )

    window = re.search(r"Generating trip: .+ \((\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)", trip.output)
    assert window, trip.result.explain()
    first, last = window.groups()
    # The trip is the stretch of days the library spent away.
    assert (first, last) == (min(p.day for p in away), max(p.day for p in away))
    kept = trip.kept()
    # Its photos were taken away; its clips (a phone writes no GPS into them) are the trip's days.
    assert all(first <= p.day <= last and (p.is_video or _away(p)) for p in kept), [
        p.asset_id for p in kept
    ]
    assert_the_editing_rules(home, trip)
    # The form photographed at the campsite is in the trip's pool, starred, and stays out.
    assert [p.asset_id for p in assert_held_out(home, trip)] == [
        p.asset_id for p in HELD_PICTURES if first <= p.day <= last and _away(p)
    ]
    target = re.search(r"Duration (\d+)s", trip.output)
    assert target, trip.result.explain()
    assert_within(trip, float(target.group(1)))


@pytest.mark.feature("selection.real-editor-rules", "memory-type.person-spotlight")
def test_a_person_film_through_the_real_editor_shows_them_on_every_picture(home):
    person = max(CAST, key=lambda name: sum(name in p.people for p in LIBRARY))
    spotlight = generate(
        home, "--memory-type", "person_spotlight", "--person", person, "--year", YEAR, *_RENDER
    )

    assert spotlight.pool() == {p.asset_id for p in SERVED.values() if person in p.people}
    kept = spotlight.kept()
    # Strict per picture: recognised on that very picture, not merely on the same afternoon.
    assert all(person in p.people for p in kept), [
        (p.asset_id, p.people) for p in kept if person not in p.people
    ]
    assert_the_editing_rules(home, spotlight)
    target = re.search(r"Duration (\d+)s", spotlight.output)
    assert target, spotlight.result.explain()
    assert_within(spotlight, float(target.group(1)))


# ── on this day ──────────────────────────────────────────────────────────────

# The library's first day away, looked back on from the same date a year later.
_ANNIVERSARY = f"{int(YEAR) + 1}-07-12"


def _on_this_day(years_back: int) -> tuple[str, ...]:
    return (
        "--memory-type",
        "on_this_day",
        "--day",
        _ANNIVERSARY,
        "--years-back",
        str(years_back),
        *_RENDER,
    )


@pytest.mark.feature("memory-type.on-this-day")
def test_on_this_day_one_year_back_renders_the_cut_the_editor_made(home_with_effects):
    # One year asked for is one occurrence: its day is the film, not a decline (#2467).
    day = generate(home_with_effects, *_on_this_day(1))

    kept = day.kept()
    assert kept, day.result.explain()
    assert all(f"{YEAR}-07-11" <= p.day <= f"{YEAR}-07-13" for p in kept), [
        p.asset_id for p in kept
    ]
    assert "Nothing worth a film" not in day.output
    assert_capture_order(day)
    assert_a_few_joins_are_drawn_over_the_same_film(home_with_effects, day)


@pytest.mark.feature("memory-type.on-this-day")
def test_on_this_day_with_one_year_of_two_holding_pictures_says_why_it_made_no_film(home):
    # The library starts in YEAR: of the two years asked for, one holds pictures. A film about a
    # day coming back needs two, and the run says so rather than a bare decline.
    result = run(home, "generate", *_on_this_day(2))

    assert result.returncode == 0, result.explain()
    declined = re.search(r"Nothing worth a film in [^\n]*?: (.+)", result.output)
    assert declined, result.explain()
    assert "1 of the 2 years" in declined.group(1), result.explain()
    assert not home.videos.exists() or not films_under(home.videos)
