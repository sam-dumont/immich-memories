"""What a cut can pay for: which units fit, how long groups last, and where the time comes from."""

from __future__ import annotations

from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, read_only
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.timing import MOST_EXTRA_SHARE
from immich_memories.analysis.dynamic.units import Need, Picture, Unit

BEAT = 0.6


def cut_of(count: int = 20, seconds: float = 4.0, **changed: dict) -> SettledCut:
    """A full film of photos on their own, 5 s at most each; `changed` by shot name."""
    shots = [CutShot(f"p{n}", seconds) for n in range(count)]
    return SettledCut(
        tuple(replace(shot, **changed.get(shot.asset_id, {})) for shot in shots), longest_photo=5.0
    )


def group(*members: str, least: float, comfortable: float, **fields) -> Unit:
    needs = (Need(len(members) + len(fields.get("extra", ())), least, comfortable),)
    pictures = [Picture(key) for key in members]
    pictures += [Picture(key, "extra") for key in fields.pop("extra", ())]
    return Unit(
        "group", tuple(pictures), "wall", needs=(*needs, *fields.pop("variants", ())), **fields
    )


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
    rows = [row for row in film.sequence if row.shots]
    lengths = [film.lengths.get(row.shots[0], row.seconds) for row in rows]
    return sum(lengths) - sum(overlap[row.shots[-1]] for row in rows)


def test_a_group_with_many_pictures_gets_more_time_than_one_with_few():
    few = group("p3", "p4", "p5", least=8, comfortable=10)
    many = group("p3", "p4", "p5", extra=[f"x{n}" for n in range(9)], least=20, comfortable=26)

    assert only(fit(cut_of(), few)).seconds == pytest.approx(6.0)
    # More than the 12 s its three shots leave: its pictures decide, not the shots.
    assert only(fit(cut_of(), many)).seconds == pytest.approx(15.6)


def test_what_a_group_needs_comes_from_the_nearest_photos_before_the_film_grows():
    cut = cut_of()
    film = fit(cut, group("p9", "p10", extra=["x"], least=14, comfortable=16))

    assert only(film).seconds == pytest.approx(9.6)
    # 1.6 s more than its shots leave: three photos at 3.5 s, and a fourth for the last tenth.
    assert film.lengths == {"p7": 3.5, "p8": 3.5, "p11": 3.5, "p12": 3.9}
    assert film.extra == pytest.approx(0.0)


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
    film = fit(cut, group("p9", "p10", extra=["x"], least=22, comfortable=30))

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


def test_time_a_group_leaves_holds_the_photos_beside_it_longer():
    cut = cut_of()
    film = fit(cut, group("p9", "p10", "p11", least=8, comfortable=12))

    # 12 s of shots become 7.2 s; each neighbour may be held a second longer.
    assert film.lengths == {"p8": 5.0, "p12": 5.0}
    assert film.extra == pytest.approx(-2.8)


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
        group("p0", "p1", least=4, comfortable=6),  # the title plays the first shot
        group("p18", "p19", least=4, comfortable=6),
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
