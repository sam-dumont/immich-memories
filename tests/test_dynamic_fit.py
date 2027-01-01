"""What a cut can pay for: which units fit, how long groups last, and where the time comes from."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, read_only
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.timing import (
    LEAST_SHARE,
    MOST_EXTRA_SHARE,
    MOST_EXTRA_WITH_MAP,
)
from immich_memories.analysis.dynamic.units import Need, Picture, Unit, stored_unit

BEAT = 0.6


def day(number: float) -> datetime:
    """Noon of the film's nth day: the first of February, then on."""
    return datetime(2024, 2, 1, 12) + timedelta(days=number)


def cut_of(
    count: int = 20, seconds: float = 4.0, allowed: float = 0.0, **changed: dict
) -> SettledCut:
    """A film of photos on their own, one a day, 5 s at most each; `changed` by shot name."""
    shots = [CutShot(f"p{n}", seconds, taken_at=day(n)) for n in range(count)]
    return SettledCut(
        tuple(replace(shot, **changed.get(shot.asset_id, {})) for shot in shots),
        longest_photo=5.0,
        allowed_seconds=allowed,
    )


def group(*members: str, least: float, comfortable: float, **fields) -> Unit:
    needs = (Need(len(members) + len(fields.get("extra", ())), least, comfortable),)
    pictures = [Picture(key) for key in members]
    # Taken with its first shot, whose name ends in its day.
    for key in fields.pop("extra", ()):
        taken = day(int(members[0].strip("chosen-p"))).isoformat()
        pictures.append(Picture(key, "extra", taken_at=taken))
    return Unit(
        "group", tuple(pictures), "wall", needs=(*needs, *fields.pop("variants", ())), **fields
    )


def faces(at: str, anchor: str | None = None, *, taken=None, count: int = 6, **fields) -> Unit:
    """A run of extra pictures between the cut's shots."""
    fields = {"needs": (Need(count, 4, 6),)} | fields
    pictures = tuple(Picture(f"x{n}", "extra", taken_at=taken) for n in range(count))
    return Unit("run", pictures, "wall", at=at, anchor=anchor, **fields)


def join(before: str, after: str, **fields) -> Unit:
    return Unit("join", (Picture(before), Picture(after)), "swipe", **fields)


def shot(key: str, **fields) -> Unit:
    return Unit("shot", (Picture(key),), "zoom", **fields)


def fit(cut, *units, **kept):
    return fit_units(cut, units, BEAT, **kept)


def shown(film) -> list[str]:
    return [key for row in film.sequence for key in row.shots]


def only(film):
    [row] = film.effects
    return row


def total(cut, film) -> float:
    """The film's seconds, added up from what is on screen rather than asked of the code."""
    overlap = {shot.asset_id: shot.overlap_after for shot in cut.shots}
    screens = [row for row in film.sequence if row.unit.kind != "join"]
    # The shots of a shared screen are on screen together: its first one stands for them.
    later = {key for shot in cut.shots for key in shot.slot[1:]}
    screens = [row for row in screens if row.unit.kind == "group" or not later & {*row.shots}]
    lengths = [film.lengths.get(row.unit.key, row.seconds) for row in screens]
    return sum(lengths) - sum(overlap[row.shots[-1]] for row in film.sequence if row.shots)


def test_a_group_with_many_pictures_gets_more_time_than_one_with_few():
    few = group("p3", "p4", "p5", least=8, comfortable=10)
    many = group("p3", "p4", "p5", extra=[f"x{n}" for n in range(9)], least=20, comfortable=26)

    assert only(fit(cut_of(), few)).seconds == pytest.approx(6.0)
    # More than the 12 s its three shots leave: its pictures decide, not the shots.
    assert only(fit(cut_of(), many)).seconds == pytest.approx(15.6)


def asked_for(cut: SettledCut) -> SettledCut:
    """The cut of a film somebody gave a length, which it fills."""
    return replace(cut, may_grow=0.0, allowed_seconds=cut.seconds)


def test_the_film_pays_for_a_group_and_no_photo_is_seen_for_less_time():
    cut = cut_of()
    film = fit(cut, group("p9", "p10", extra=["x"], least=14, comfortable=16))

    assert only(film).seconds == pytest.approx(9.6)
    assert not film.lengths
    assert film.extra == pytest.approx(1.6)


def test_in_a_film_of_an_asked_length_the_nearest_photos_pay_for_a_group():
    cut = asked_for(cut_of())
    film = fit(cut, group("p9", "p10", extra=["x"], least=14, comfortable=16))

    assert only(film).seconds == pytest.approx(9.6)
    # 1.6 s more than its shots leave: three photos at 3.5 s, and a fourth for the last tenth.
    assert film.lengths == {"p7": 3.5, "p8": 3.5, "p11": 3.5, "p12": 3.9}
    assert film.extra == pytest.approx(0.0)


def test_a_film_of_an_asked_length_has_no_group_its_photos_cannot_pay_for():
    cut = asked_for(cut_of(seconds=3.5))
    unit = group("p9", "p10", extra=["x"], least=14, comfortable=16)

    film = fit(cut, unit)
    assert not film.effects
    assert total(cut, film) == cut.seconds
    # The seconds selection found no pictures for are inside the length that was asked.
    roomy = replace(cut, allowed_seconds=cut.seconds + 1.5)
    assert only(fit(roomy, unit)).seconds == pytest.approx(8.4)


def test_a_short_film_has_room_for_one_group_and_no_second():
    # 54 s, of which 8% is less than a carousel takes over its own photo.
    cut = cut_of(18, 3.0)
    cut = replace(cut, shortest_photo=3.0)
    first = group("p4", extra=["x1", "x2", "x3", "x4"], least=13, comfortable=15)
    second = group("p12", extra=["y1", "y2", "y3", "y4"], least=13, comfortable=15)

    film = fit(cut, first, second)
    assert only(film).shots == ("p4",)
    assert film.extra == pytest.approx(4.8)
    assert not film.lengths


def test_no_group_makes_a_short_film_more_than_a_sixth_longer():
    cut = replace(cut_of(8, 3.0), shortest_photo=3.0)

    assert not fit(cut, group("p4", extra=["x1", "x2"], least=13, comfortable=15)).effects


def test_rebalancing_leaves_videos_pairs_and_short_photos_alone():
    pair = ("p11", "p12")
    cut = cut_of(
        p7={"moving": True},
        p8={"seconds": 3.0},
        p11={"slot": pair},
        p12={"slot": pair},
    )
    film = fit(cut, group("p9", "p10", extra=["x"], least=28, comfortable=30))

    assert not {"p7", "p8", "p11", "p12"} & film.lengths.keys()
    assert film.lengths
    assert all(3.5 <= seconds <= 5.0 for seconds in film.lengths.values())


def test_the_film_grows_by_eight_percent_at_most():
    cut = cut_of(seconds=3.5)  # nothing to take from any photo
    film = fit(cut, group("p9", "p10", extra=["x"], least=12, comfortable=100))

    limit = cut.seconds * MOST_EXTRA_SHARE
    assert pytest.approx(5.6) == limit
    assert limit - BEAT < film.extra <= limit
    assert total(cut, film) == pytest.approx(cut.seconds + film.extra)


def test_a_group_is_never_squeezed_below_what_its_pictures_need():
    cut = cut_of(seconds=3.5)
    film = fit(cut, group("p9", "p10", extra=["x"], least=32, comfortable=40))

    assert not film.effects
    assert film.left_out == 1
    assert total(cut, film) == cut.seconds


def test_two_groups_share_the_room_instead_of_the_first_taking_it_all():
    cut = cut_of(seconds=3.5)
    film = fit(
        cut,
        group("p3", "p4", extra=["x"], least=12, comfortable=30),
        group("p12", "p13", extra=["y"], least=12, comfortable=30),
    )

    first, second = film.effects
    assert abs(first.seconds - second.seconds) <= BEAT + 1e-6
    assert film.extra <= cut.seconds * MOST_EXTRA_SHARE + 1e-6


def test_time_a_group_leaves_holds_every_photo_a_little_longer():
    cut = cut_of()
    film = fit(cut, group("p9", "p10", "p11", least=8, comfortable=12))

    # 12 s of shots become 7.2 s; the other 17 photos share the 4.8 s.
    assert film.lengths == {f"p{n}": 4.282 for n in range(20) if n not in {9, 10, 11}}
    assert -0.02 < film.extra <= 0


def test_no_photo_is_held_past_the_others_to_fill_the_time():
    cut = cut_of(p2={"seconds": 4.6}, p3={"seconds": 4.25})
    film = fit(cut, group("p9", "p10", "p11", least=8, comfortable=12))

    # The two that were longer already stay as they are; the others come up to them.
    assert not {"p2", "p3"} & film.lengths.keys()
    assert set(film.lengths.values()) == {4.319}


def test_little_time_goes_to_a_few_photos_that_can_show_it():
    film = fit(cut_of(), group("p9", "p10", "p11", least=8, comfortable=19))

    # 0.6 s over 17 photos is nothing anyone sees; a tenth each for six of them is.
    assert len(film.lengths) == 6
    assert set(film.lengths.values()) == {4.1}


@pytest.mark.parametrize(("members", "stands"), [(5, True), (8, False), (18, False)])
def test_a_group_that_would_leave_the_film_too_short_is_refused(members, stands):
    cut = cut_of()
    names = [f"p{n}" for n in range(1, 1 + members)]
    film = fit(cut, group(*names, least=members, comfortable=members + 2))

    assert bool(film.effects) == stands
    assert total(cut, film) >= cut.seconds * 0.95
    assert len(shown(film)) == 20


def test_a_plan_that_stood_is_held_to_its_time_as_a_whole():
    cut = cut_of()
    short = group(*(f"p{n}" for n in range(1, 9)), least=8, comfortable=10)
    long = group("p12", "p13", least=52, comfortable=54)

    assert not fit(cut, short).effects
    assert not fit(cut, long).effects
    # What one frees is what the other needs.
    film = fit_units(cut, (short, long), BEAT)
    assert [row.unit.chosen for row in film.effects] == [short.chosen, long.chosen]


@pytest.mark.parametrize(("least", "stands"), [(6, True), (5.9, False)])
def test_every_photo_the_film_chose_keeps_a_beat(least, stands):
    six = group(*(f"p{n}" for n in range(4, 10)), least=least, comfortable=12)

    assert bool(fit(cut_of(), six).effects) == stands


@pytest.mark.parametrize(("enters", "stands"), [((0, 2, 4), True), ((0, 0.5, 4), False)])
def test_a_photo_the_film_chose_is_not_flicked_past_in_a_run(enters, stands):
    run = group("p5", "p6", "p7", least=8, comfortable=8)
    timed = [replace(row, enters=at) for row, at in zip(run.pictures, enters, strict=True)]

    film = fit(cut_of(), replace(run, kind="run", pictures=tuple(timed)))

    assert bool(film.effects) == stands


def test_the_joins_that_go_with_the_moved_shots_are_counted():
    cut = cut_of(8, **{f"p{n}": {"overlap_after": 1.0} for n in range(7)})
    members = [f"p{n}" for n in range(1, 7)]

    # Six shots of 4 s, five of whose joins overlap: 19 s of film, not 24.
    assert cut.freed_seconds(members) == pytest.approx(19.0)
    film = fit(cut, group(*members, least=30, comfortable=40))
    assert total(cut, film) == pytest.approx(cut.seconds + film.extra)
    assert film.extra <= cut.seconds * MOST_EXTRA_SHARE + 1e-6


def test_every_shot_stays_once_in_order_whatever_is_proposed():
    cut = cut_of(p6={"favourite": True})
    film = fit(
        cut,
        group("p5", "p6", "p7", least=8, comfortable=10),
        group("p7", "p8", least=8, comfortable=10),
        shot("p2", seconds=3.5),
        join("p1", "p2"),
    )

    assert shown(film) == [f"p{n}" for n in range(20)]
    assert [row.unit.kind for row in film.effects] == ["join", "shot", "group"]


@pytest.mark.parametrize(
    "unit",
    [
        group("p5", "p7", least=4, comfortable=6),  # not in a row
        group("p6", "p5", least=4, comfortable=6),  # not in the film's order
        group("p5", "p5", least=4, comfortable=6),
        group("p5", "gone", least=4, comfortable=6),
        group("p5", extra=["p9"], least=4, comfortable=6),
        group("p5", "p6", least=4, comfortable=6, at="opening"),  # it stands where its shots are
        faces("opening", "p5"),
        faces("before"),
        faces("before", "gone"),
        faces("middle"),
        faces("before", "p5"),  # undated
        faces("opening", needs=()),
        group("p2", "p3", least=4, comfortable=6),  # p2 is a video
        group("p5", "p6", least=0, comfortable=6),
        group("p5", "p6", least=8, comfortable=6),
        group("p5", "p6", least=4, comfortable=float("inf")),
        group("p5", "p6", least=4, comfortable=6, seconds=3.0),
        group("p5", "p6", least=4, comfortable=6, leaves=7.0),
        replace(group("p5", "p6", least=4, comfortable=6), needs=()),
        shot("p5", beats=1000),
        shot("p5", seconds=1000.0),
        shot("p5", seconds=4.1),
        shot("p5", seconds=2.0),
        shot("p5", speed=2.0),  # a photo has no speed
        shot("p2", seconds=3.0, speed=2.0),  # past the part the cut chose
        shot("p2", seconds=5.0, speed=0.5),  # only a speed ramp may ask for more time
        shot("p2", speed=float("nan")),
        shot("gone"),
        join("p5", "p6", beats=2.0),
        join("p5", "p6", seconds=0.5),
        join("p5", "p7"),
        join("p6", "p5"),
        Unit("hologram", (Picture("p5"),), "wall"),
    ],
)
def test_a_unit_that_does_not_fit_is_left_out_and_the_valid_one_stays(unit):
    cut = cut_of(p2={"moving": True})
    film = fit(cut, unit, group("p12", "p13", least=8, comfortable=10))

    assert film.left_out == 1
    assert only(film).shots == ("p12", "p13")
    assert shown(film) == [f"p{n}" for n in range(20)]


def test_a_video_may_play_slower_within_the_part_the_cut_chose():
    cut = cut_of(p2={"moving": True})
    film = fit(cut, shot("p2", seconds=4.0, speed=0.5))

    assert only(film).seconds == 4.0


def test_a_group_takes_a_live_photo_that_plays_only_when_it_may_stand_still():
    silent = cut_of(p5={"moving": True, "can_stand": True})
    spoken = cut_of(p5={"moving": True})
    unit = group("p5", "p6", least=8, comfortable=10)

    assert only(fit(silent, unit)).shots == ("p5", "p6")
    assert fit(spoken, unit).left_out == 1


@pytest.mark.parametrize("seconds", [4.27, 3.568333, 2.96, 5.16])
def test_a_live_photo_gives_its_half_second_whatever_its_length(seconds):
    """Lengths are kept in thousandths: the one lost in rounding costs no effect."""
    cut = asked_for(cut_of(9, p1={"moving": True, "can_stand": True, "seconds": seconds}))

    # 24 beats are 2.4 s more than its three photos free: all the others give what they can.
    film = fit(cut, group("p3", "p4", "p5", least=24, comfortable=24))

    assert not film.refused
    assert film.lengths["p1"] == pytest.approx(seconds - 0.5, abs=0.0011)


def test_a_group_never_lands_between_the_halves_of_a_shared_screen():
    pair = ("p6", "p7")
    cut = cut_of(p6={"slot": pair}, p7={"slot": pair})

    assert fit(cut, group("p5", "p6", least=4, comfortable=6)).left_out == 1
    assert fit(cut, group("p7", "p8", least=4, comfortable=6)).left_out == 1
    assert fit(cut, join("p6", "p7")).left_out == 1
    whole = only(fit(cut, group("p5", "p6", "p7", least=4, comfortable=6)))
    assert whole.shots == ("p5", "p6", "p7")
    # The pair was on one screen, so moving it frees one shot's time.
    assert cut.freed_seconds(["p5", "p6", "p7"]) == 8.0


def test_a_unit_may_hold_the_film_s_first_or_last_shots():
    film = fit(
        cut_of(),
        group("p0", "p1", least=8, comfortable=10),
        group("p18", "p19", least=8, comfortable=10),
    )

    assert [row.shots for row in film.effects] == [("p0", "p1"), ("p18", "p19")]


def test_a_join_stands_beside_a_group_and_never_inside_one():
    wall = group("p5", "p6", least=8, comfortable=10)

    assert fit(cut_of(), wall, join("p6", "p7")).left_out == 0
    assert fit(cut_of(), wall, join("p5", "p6")).left_out == 1


def without(cut, *gone):
    return replace(cut, shots=tuple(row for row in cut.shots if row.asset_id not in gone))


def test_a_shot_the_owner_removed_drops_its_group_alone():
    wall = group("p5", "p6", "p7", least=8, comfortable=10, variants=(Need(2, 6, 8),))
    other = group("p12", "p13", least=8, comfortable=10)
    cut = without(cut_of(), "p6")
    film = fit(cut, wall, other)

    assert only(film).shots == ("p12", "p13")
    assert shown(film) == [row.asset_id for row in cut.shots]


def test_a_missing_source_leaves_the_rest_of_its_group_or_its_smaller_layout():
    cut = without(cut_of(), "p6")
    wall = group("p5", "p6", "p7", least=8, comfortable=10)
    smaller = replace(wall, needs=(*wall.needs, Need(2, 6, 8)))

    assert not fit(cut, wall, departed=["p6"]).effects
    row = only(fit(cut, replace(smaller, beats=10.0), departed=["p6"]))
    assert row.shots == ("p5", "p7")
    assert row.unit.beats == 8  # what two pictures need, not what three did


def test_kept_lengths_stand_until_the_units_around_them_change():
    wall = replace(group("p9", "p10", extra=["x"], least=14, comfortable=16), beats=16.0)
    kept = {"p2": 3.5, "p3": 3.5, "p4": 3.5, "p5": 3.9}

    assert fit(cut_of(), wall, lengths=kept).lengths == kept
    assert fit(cut_of(), lengths={"p2": 3.0}).lengths == {}  # shorter than a photo may be
    assert fit(cut_of(), lengths={"p2": float("nan")}).lengths == {}


def test_facts_are_read_only_all_the_way_down():
    facts = read_only({"members": ["a", {"b": [1]}]})

    with pytest.raises(TypeError):
        facts["members"] = ()
    with pytest.raises(TypeError):
        facts["members"][1]["b"] = 2
    with pytest.raises((TypeError, AttributeError)):
        facts["members"][1]["b"].append(2)


# --- cards, dates and stars ----------------------------------------------------------------


def month_of(number: int) -> dict:
    """A cut whose card "March" stands before p29's day."""
    return {f"p{number}": {"card": "month_divider_03"}}


def test_a_group_stays_on_one_side_of_a_card():
    cut = cut_of(
        35, **month_of(29)
    )  # the 29th day after the first of February is the first of March

    assert fit(cut, group("p28", "p29", least=8, comfortable=10)).left_out == 1
    assert fit(cut, group("p27", "p28", least=8, comfortable=10)).left_out == 0
    assert fit(cut, group("p29", "p30", least=8, comfortable=10)).left_out == 0


@pytest.mark.parametrize(
    ("members", "taken", "card", "stands"),
    [
        (("p10", "p11"), day(10.5), None, True),
        (("p10", "p11"), day(9), None, True),  # with the shot before
        (("p10", "p11"), day(8), None, False),
        (("p10", "p11"), day(12.1), None, False),
        (("p29", "p30"), day(28.6), "month_divider_03", True),  # the first of March, early
        (("p29", "p30"), day(28.2), "month_divider_03", False),  # February, after its card
        (("p27", "p28"), day(28.6), "month_divider_03", False),  # March, before its card
        (("p27", "p28"), day(28.4), "month_divider_03", True),
        (("p29", "p30"), day(28.9), "location_there", False),  # nobody can tell which place
        (("p27", "p28"), day(28.1), "location_there", False),
        (("p0", "p1"), day(-0.4), None, True),  # the film's first day
        (("p0", "p1"), day(-1), None, False),
        (("p33", "p34"), day(35), None, False),
        (("p10", "p11"), None, None, False),
    ],
)
def test_an_extra_picture_only_shows_where_the_film_is_at_its_date(members, taken, card, stands):
    cut = cut_of(35, **({"p29": {"card": card}} if card else {}))
    wall = group(*members, extra=["x"], least=8, comfortable=10)
    dated = replace(wall.pictures[-1], taken_at=taken and taken.isoformat())

    film = fit(cut, replace(wall, pictures=(*wall.pictures[:-1], dated)))

    assert bool(film.effects) == stands


def test_a_starred_photo_moves_only_when_the_unit_says_so():
    cut = cut_of(p6={"favourite": True})
    wall = group("p5", "p6", least=8, comfortable=10)
    meant = (wall.pictures[0], replace(wall.pictures[1], starred=True))

    assert fit(cut, wall).left_out == 1
    assert only(fit(cut, stored_unit(replace(wall, pictures=meant)))).shots == ("p5", "p6")


def test_the_shortest_a_photo_gets_follows_the_configured_length():
    cut = asked_for(replace(cut_of(seconds=6.0), longest_photo=7.0, shortest_photo=5.5))
    film = fit(cut, group("p9", "p10", extra=["x"], least=28, comfortable=30))

    assert film.lengths
    assert min(film.lengths.values()) == 5.5
    assert fit(cut, shot("p3", seconds=5.0)).left_out == 1


# --- units with only extra pictures --------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "place"),
    [
        (faces("opening"), 0),
        (faces("ending"), 20),
        (faces("before", "p5", taken=day(4.5).isoformat()), 5),
        (faces("after", "p5", taken=day(5.5).isoformat()), 6),
    ],
)
def test_a_unit_of_extra_pictures_stands_where_it_says_and_is_paid_like_any_other(unit, place):
    cut = asked_for(cut_of())
    film = fit(cut, unit)

    [row] = film.effects
    assert film.sequence.index(row) == place
    assert row.shots == ()
    assert shown(film) == [f"p{n}" for n in range(20)]
    # Six beats: the photos around give half a second each.
    assert sum(4.0 - seconds for seconds in film.lengths.values()) == pytest.approx(3.6)
    assert film.extra == pytest.approx(0, abs=0.01)


def test_a_unit_of_extra_pictures_stays_on_its_side_of_a_card():
    cut = cut_of(35, **month_of(29))

    def stands(at, anchor, number):
        return not fit(cut, faces(at, anchor, taken=day(number).isoformat())).left_out

    assert stands("before", "p29", 28.6)
    assert not stands("before", "p29", 28.2)
    assert stands("after", "p28", 28.4)
    assert not stands("after", "p28", 28.6)


def test_only_one_unit_stands_in_a_place_and_none_inside_a_group():
    wall = group("p5", "p6", least=8, comfortable=10)
    inside = faces("before", "p6", taken=day(5.5).isoformat())

    assert [row.unit.kind for row in fit(cut_of(), wall, inside).effects] == ["group"]
    assert [row.unit.kind for row in fit(cut_of(), inside, wall).effects] == ["run"]
    twice = fit(cut_of(), faces("opening"), replace(faces("opening"), effect="other"))
    assert len(twice.effects) == 1
    assert fit(cut_of(), inside, join("p5", "p6")).left_out == 1


def test_a_missing_extra_picture_leaves_the_smaller_layout_or_none():
    wall = group("p5", "p6", extra=["x", "y"], least=8, comfortable=10)
    smaller = replace(wall, needs=(*wall.needs, Need(3, 6, 8)))

    assert not fit(cut_of(), wall, departed=["y"]).effects
    row = only(fit(cut_of(), smaller, departed=["y"]))
    assert row.unit.extra == ("x",)
    assert row.unit.beats == 8
    assert not fit(cut_of(), faces("opening"), departed=[f"x{n}" for n in range(6)]).effects


# --- a plan that stands --------------------------------------------------------------------


def test_units_that_only_fit_together_stand_in_any_order():
    cut = cut_of(seconds=3.5)
    needs = group("p9", "p10", extra=["x"], least=34, comfortable=36)  # 13 s more, 5.6 allowed
    leaves = group(*(f"p{n}" for n in range(1, 7)), least=14, comfortable=15)

    assert not fit(cut, needs).effects
    assert len(fit(cut, needs, leaves).effects) == len(fit(cut, leaves, needs).effects) == 2


def proposals(dice: random.Random, count: int) -> list[Unit]:
    units = []
    for number in range(dice.randint(2, 9)):
        first = dice.randrange(count - 1)
        names = [f"p{n}" for n in range(first, min(count, first + dice.randint(1, 5)))]
        least = dice.randint(4, 24)
        extra = [f"x{number}"] * dice.randint(0, 1)
        units.append(
            dice.choice(
                [
                    group(*names, extra=extra, least=least, comfortable=least + dice.randint(0, 9)),
                    shot(names[0], seconds=3.5),
                    join(names[0], f"p{first + 1}"),
                    replace(faces(dice.choice(["opening", "ending"])), effect=f"e{number}"),
                ]
            )
        )
    return units


@pytest.mark.parametrize("seed", range(150))
def test_a_plan_replays_the_same_from_any_order(seed):
    dice = random.Random(seed)  # noqa: S311
    count = dice.randint(6, 30)
    cut = cut_of(
        count,
        seconds=dice.choice([3.5, 4.0, 4.4]),
        **{
            f"p{n}": {"moving": dice.random() < 0.15, "card": "month_divider_03" * (n == 29)}
            for n in range(count)
        },
    )
    planned = fit_units(cut, (), BEAT, proposed=proposals(dice, count))
    stored = [stored_unit(row.unit) for row in planned.effects]

    assert LEAST_SHARE * cut.seconds - 0.15 <= total(cut, planned)
    assert total(cut, planned) <= cut.seconds * (1 + MOST_EXTRA_WITH_MAP) + 1e-6
    assert shown(planned) == [f"p{n}" for n in range(count)]
    for _ in range(3):
        dice.shuffle(stored)
        assert fit(cut, *stored, lengths=planned.lengths) == replace(planned, refused=())


def test_the_cut_s_length_counts_each_join_once():
    shots = cut_of(
        3, p0={"overlap_after": 1.0}, p1={"overlap_after": 1.0}, p2={"overlap_after": 1.0}
    )

    # The last shot's overlap is with what follows this cut, none of its own time.
    assert shots.seconds == pytest.approx(10.0)


def test_a_group_cannot_spend_the_time_a_shared_screen_needs():
    # 149 screens of four seconds leave four seconds. The pair needs at least
    # one of those seconds just to hold the second photo in view.
    pair = ("p11", "p12")
    cut = replace(
        cut_of(150, allowed=600, p11={"slot": pair}, p12={"slot": pair}),
        may_grow=0,
    )
    film = fit(cut, group("p3", "p4", extra=["x"], least=20, comfortable=20))

    assert len(film.effects) == 1
    assert cut.seconds + film.extra + 1 <= 600
    assert not set(pair).intersection(film.lengths)


def test_a_short_film_keeps_the_existing_allowance_for_shared_screens():
    pair = ("p11", "p12")
    cut = replace(cut_of(20, allowed=80, p11={"slot": pair}, p12={"slot": pair}), may_grow=0)
    film = fit(cut, group("p3", "p4", extra=["x"], least=20, comfortable=20))

    assert film.extra == pytest.approx(4.0)
    assert not film.lengths
