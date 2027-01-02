"""What a frame of the map shows, and where it says the two shots belong."""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations

import cv2
import numpy as np
import pytest

from immich_memories.route_map.block import Block, Graph, Row
from immich_memories.route_map.buckets import Buckets
from immich_memories.route_map.grounds import Look, Mark, spread
from immich_memories.route_map.highlights import Highlight
from immich_memories.route_map.journey import Moment, Ride, Wait
from immich_memories.route_map.pace import MAP_SECONDS, READ_SECONDS
from immich_memories.route_map.painter import Painter, Place, Said, label_of
from immich_memories.route_map.series import Measured, Series
from immich_memories.route_map.sources import CREDIT
from immich_memories.route_map.splits import Split
from immich_memories.route_map.view import Above, Tilted
from immich_memories.route_map.words import CORNERS, credit_lines, quietest
from immich_memories.titles.map_look import contrast
from immich_memories.titles.map_pins import Box, clear_of, spot_of
from tests.route_map.scenes import across, course, drawn, on_even_ground, shaky

COURSE = course()
TOTAL = COURSE.length
TOTALS = ("12 km", "2 h", "+640 m")


def rows(*totals):
    return [Row(total=words) for words in totals]


SAID = Said(rows(*TOTALS), "From open data")


def painter(
    size=(640, 360),
    said=SAID,
    *,
    tilted=True,
    starts=0.3,
    ends=0.6,
    follows=False,
    on=COURSE,
    waits=(),
):
    moment = Moment(
        starts * on.length,
        ends * on.length,
        MAP_SECONDS + sum(wait.seconds for wait in waits),
        seed=7,
        tilted=tilted,
        follows=follows,
        waits=waits,
    )

    def room(corner):
        return Block(said.rows, on.length, size, corner).box

    names = [label_of(place, size) for place in said.places]
    ground = on_even_ground(
        on,
        lambda style, at: Ride(on, moment, style, size, 30, at, room_for=room, labels=names),
    )
    return Painter(ground.ride, ground.terrain, said)


def on_way(name, metre):
    """A place that stands on the way itself."""
    x, y = COURSE.at(float(metre))
    return Place(name, metre, float(x), float(y))


def _route(one, frame):
    return np.abs(frame.astype(int) - one._ink.line).max(axis=2) < 30


def _at(one, number, metre):
    at, _ = one._placed(one._lens(number), np.array([float(metre)]))
    x, y = at[0].astype(int)
    return x, y


def _letters(one, number):
    """How much of a letter each pixel is."""
    wide, high = one.size
    letters, rims = np.zeros((high, wide), np.float32), np.zeros((high, wide), np.float32)
    for line, share in one._words_at(number):
        if share > 0:
            line.onto(letters, rims, share)
    return letters


@pytest.mark.parametrize("size", [(640, 360), (360, 640), (480, 480)])
@pytest.mark.parametrize("tilted", [True, False])
def test_the_line_and_the_marker_are_on_the_map(size, tilted):
    one = painter(size, tilted=tilted)
    frame = one.frame(120)

    assert frame.shape == (size[1], size[0], 3)
    assert _route(one, frame).sum() > 60
    # The line ends in the marker, a ring in the line's ink around a light middle.
    x, y = _at(one, 120, one.ride.along[120])
    assert frame[y, x].min() > 200
    assert _route(one, frame)[y - 7 : y + 8, x - 7 : x + 8].mean() > 0.15


def test_all_that_lies_on_the_map_takes_its_colours_from_the_look():
    one = painter()
    frame = one.frame(200).astype(int)

    def shows(colour):
        return (np.abs(frame - colour).max(axis=2) < 24).sum() > 20

    assert shows(one._ink.line) and shows(one._ink.rim) and shows(one._ink.letters)
    # Never the orange of a sports app.
    red, _, blue = one._ink.line
    assert blue > red


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
@pytest.mark.parametrize("tilted", [True, False])
def test_nothing_of_the_way_shows_before_the_marker_gets_there(size, tilted, monkeypatch):
    places = (
        on_way("Setting off", 0.05 * TOTAL),
        on_way("Halfway", 0.5 * TOTAL),
        on_way("The end", TOTAL),
    )
    whole = Said(places=places, marked=[Mark(0.45 * TOTAL, 0.7 * TOTAL)])
    one_colour = np.full((size[1], size[0], 3), 226, np.uint8)
    # WHY: on ground of one colour, whatever isn't that colour was drawn on it.
    monkeypatch.setattr(Tilted if tilted else Above, "ground", lambda _self: one_colour.copy())
    one = painter(size, whole, tilted=tilted, starts=0.0, ends=1.0)
    rests = round(one.ride.rests * one.ride.fps)

    for number in range(0, rests, 9):
        here = float(one.ride.along[number])
        drawn = np.abs(one.frame(number).astype(int) - 226).max(axis=2) > 6
        x, y = _at(one, number, here)
        # The marker, its shadow and the name beside it are where it is.
        drawn[max(0, y - 40) : y + 40, max(0, x - 40) : x + 40] = False
        for metre in np.arange(here + 200, TOTAL, 100):
            x, y = _at(one, number, metre)
            behind, _ = one._placed(one._lens(number), np.arange(0, here, 50.0))
            if len(behind) and np.hypot(*(behind - (x, y)).T).min() < 14:
                continue  # it comes back past where it has been
            if 0 <= x < size[0] and 0 <= y < size[1]:
                assert not drawn[y, x], (number, metre)
    # Once it has been there, all of it does.
    drawn = np.abs(one.frame(rests + 20).astype(int) - 226).max(axis=2) > 6
    inside = [_at(one, rests + 20, metre) for metre in np.linspace(0, TOTAL, 30)]
    assert all(drawn[y, x] for x, y in inside)


def test_a_place_and_its_name_come_up_when_the_marker_arrives():
    one = painter(said=Said(places=(on_way("Halfway", 0.5 * TOTAL),)), starts=0.0, ends=1.0)
    there = int(np.searchsorted(one.ride.along, 0.5 * TOTAL))

    assert [pin.name for pin in one._pins] == ["Halfway"]
    assert one._come(0.5 * TOTAL, there - 2) == 0
    assert one._come(0.5 * TOTAL, there + 15) == 1


def _shows(one, number, monkeypatch, words=()):
    """How much of its only place a map draws."""
    drawn = []

    def spied(frame, spots, _ink):
        drawn.extend(share for _, share in spots)
        return frame

    # WHY: the share is what this is about; how a place looks is checked on its own.
    monkeypatch.setattr("immich_memories.route_map.painter.draw_spots", spied)
    one._places(np.zeros((one.size[1], one.size[0], 3), np.uint8), number, words)
    return drawn[-1]


@pytest.mark.parametrize("measured", [Measured.POWER, Measured.HEART])
def test_the_effort_label_arrives_just_before_the_push_and_leaves_with_it(measured, monkeypatch):
    effort = Highlight(measured, 0.35 * TOTAL, 0.65 * TOTAL, 1.0, 150.0)
    place = on_way("Hardest part", 0.5 * TOTAL)._replace(part=effort)
    said = Said(places=(place,))
    one = painter(said=said, starts=0.0, ends=1.0)
    first, last = np.searchsorted(one.ride.along, [effort.since, effort.until])

    assert _shows(one, first - 30, monkeypatch) == 0
    assert 0 < _shows(one, first - 5, monkeypatch) < 1
    assert _shows(one, first, monkeypatch) == _shows(one, last - 1, monkeypatch) == 1
    assert _shows(one, last + 30, monkeypatch) == 0

    # A previous or later piece only travels part of the same course.
    for starts, ends in [(0.0, 0.25), (0.65, 1.0)]:
        other = painter(said=said, starts=starts, ends=ends)
        assert _shows(other, other.still[0], monkeypatch) == 0


def test_the_effort_label_stays_for_the_reading_pause_then_disappears():
    effort = Highlight(Measured.POWER, 0.35 * TOTAL, 0.65 * TOTAL, 1.0, 220.0)
    place = on_way("Hardest part", 0.5 * TOTAL)._replace(part=effort)
    wait = Wait(effort.until, READ_SECONDS, tells=place.name)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0, waits=(wait,))
    [(pause, start)] = one.ride.waits
    spot = spot_of(one._pins[0], _at(one, 0, place.comes), one.size)
    left, top, right, bottom = map(int, spot.letters)

    def letters(seconds):
        box = one.frame(round(seconds * one.ride.fps))[top:bottom, left:right]
        return np.count_nonzero(box.max(axis=-1) < 150)

    assert letters(start + pause.seconds / 2) > 30
    assert letters(start + pause.seconds + 1) == 0


def test_a_place_that_comes_in_as_the_map_rises_is_not_held_at_the_edge(monkeypatch):
    # Leave enough travel past the edge even when RAQM shapes the name 11 pixels narrower.
    place = _beside("Setting off", 0.75 * TOTAL, 800)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0, follows=True)
    assert one.ride.follows and one._pins
    rests = one.still[0]
    spots = {
        number: spot_of(one._pins[0], one._standing(one._lens(number), [place])[0], one.size)
        for number in range(0, rests)
    }
    # The edge would keep the name in the frame, away from its place.
    held = [number for number, spot in spots.items() if spot is not None and spot.pushed > 8]

    assert held
    assert not any(_shows(one, number, monkeypatch) for number in held)
    assert any(_shows(one, n, monkeypatch) == 1 for n in range(0, rests))
    assert _shows(one, rests, monkeypatch) == 0


def test_a_place_gives_way_to_the_words_it_passes_under(monkeypatch):
    one = painter(said=Said(places=(on_way("Halfway", 0.5 * TOTAL),)), starts=0.0, ends=1.0)
    number = int(np.searchsorted(one.ride.along, 0.5 * TOTAL)) + one.ride.fps
    here = spot_of(one._pins[0], _at(one, number, 0.5 * TOTAL), one.size).letters
    over_it = (
        painter(said=Said(rows("38 km/h")))._block.totals()[0]._replace(at=(here.left, here.top))
    )

    assert _shows(one, number, monkeypatch, [(over_it, 1.0)]) == 0
    assert _shows(one, number, monkeypatch, [(over_it, 0.0)]) == 1
    assert _shows(one, number, monkeypatch) == 1


def test_the_last_place_comes_up_although_it_was_measured_past_the_end():
    one = painter(said=Said(places=(on_way("The end", TOTAL + 40),)), starts=0.0, ends=1.0)

    assert one._come(TOTAL + 40, one.still[0]) == 1


def curve(*shares):
    return Graph(np.linspace(0, TOTAL, len(shares)), np.array(shares, float))


GRAPHS = [
    Row(lambda metre: f"{metre / 1000:.3f} km", "12 km"),
    Row(lambda metre: f"{metre:.0f} m", "+640 m", curve(0, 1, 0.3, 0.6)),
    Row(lambda metre: f"{metre / 10:.0f} km/h", "38 km/h", curve(0.5, 0.2, 1, 0)),
]


def test_the_figures_go_with_the_marker_and_are_not_new_on_every_frame():
    one = painter(said=Said(GRAPHS, "From open data"), starts=0.0, ends=1.0)
    said = [
        tuple(line.words for line, share in one._words_at(number) if share > 0)
        for number in range(round(one.ride.rests * 30))
    ]
    told = [words for words in said if words and words[0].endswith(".000 km") is False]

    # Two or three times a second is as often as anybody reads.
    assert 5 < len(set(told)) <= len(told) / 9
    # They are gone when the totals stand.
    assert [line.words for line, share in one._words_at(one.still[0]) if share > 0] == [
        "12 km", "+640 m", "38 km/h", "From open data",
    ]  # fmt: skip


@pytest.mark.parametrize("size", [(640, 360), (360, 640), (480, 480)])
@pytest.mark.parametrize("corner", CORNERS)
def test_a_graph_is_drawn_as_far_as_the_marker_is_and_stays_in_its_corner(size, corner):
    block, blank = Block(GRAPHS, TOTAL, size, corner), np.full((size[1], size[0], 3), 226, np.uint8)
    ink, box = painter(size)._ink, block.box
    reached = []
    for share in (0.0, 0.25, 0.5, 1.0):
        frame = blank.copy()
        block.draw(frame, share * TOTAL, ink, lambda _row: 1.0)
        down, right = np.nonzero(np.abs(frame.astype(int) - 226).max(axis=2) > 12)
        one = block._graph_box(1)
        reached.append((right.max() - one.left) / (one.right - one.left))
        # The point is a little wider than the end of the curve it stands on.
        assert right.min() > box.left - 12 and right.max() < box.right + 12
        assert down.min() > box.top - 12 and down.max() < box.bottom + 12
    assert reached == pytest.approx([0.0, 0.25, 0.5, 1.0], abs=0.08)


@pytest.mark.parametrize("size", [(640, 360), (360, 640), (480, 480)])
@pytest.mark.parametrize("follows", [True, False])
def test_the_way_never_runs_under_the_graphs(size, follows):
    one = painter(size, Said(GRAPHS, CREDIT), starts=0.0, ends=1.0, follows=follows)
    left, top, right, bottom = one._block.box
    assert left > 0 and top > 0 and right < size[0] and bottom < size[1]
    for number in range(0, one.still[0], 6):
        way, _ = one._placed(one._lens(number), np.linspace(0, one.ride.along[number], 2000))
        assert not np.all((way > (left, top)) & (way < (right, bottom)), axis=1).any(), number
    for line in one._credit_lines():
        credit = Box(*line.box)
        assert credit.left > right or credit.right < left or credit.top > bottom


@pytest.mark.parametrize("size", [(1280, 720), (720, 1280)])
@pytest.mark.parametrize("follows", [True, False])
@pytest.mark.parametrize("on", [COURSE, across(20), shaky(20)], ids=["north", "east", "shaky"])
def test_a_town_of_the_start_or_the_finish_has_its_name_beside_the_graphs(size, follows, on):
    towns = tuple(
        Place(name, share * on.length, float(x) + 100, float(y))
        for name, share in (("Bad Startford", 0.01), ("Castle Endham", 0.99))
        for x, y in [on.at(share * on.length)]
    )
    said = Said(GRAPHS, CREDIT, places=towns)
    one = painter(size, said, starts=0.0, ends=1.0, follows=follows, on=on)
    lens = one._lens(one.still[0])
    way, _ = one._placed(lens, np.linspace(0, on.length, 4000))

    # The way fills the frame first: where both would push it away there is one.
    assert {pin.name for pin in one._pins} & {"Bad Startford", "Castle Endham"}
    for pin in one._pins:
        place = one._named[pin.name]
        assert one._come(place.comes, one.still[0]) == 1
        spot = spot_of(pin, one._standing(lens, [place])[0], size)
        assert spot is not None and spot.pushed == 0
        left, top, right, bottom = spot.letters
        assert clear_of(spot.letters, one._block.box, size) == 1
        assert np.maximum(way - (right, bottom), (left, top) - way).max(axis=1).min() > 0


def test_only_a_height_stands_on_a_filled_shape():
    along = np.linspace(0, TOTAL, 9)
    graphs = {what: Graph.of(Series(what, along, along + 1, 1.0)) for what in Measured}

    assert [what for what, graph in graphs.items() if graph.filled] == [Measured.HEIGHT]


def test_a_map_that_stands_still_is_the_same_picture_but_for_the_marker_and_the_words():
    one = painter(said=Said(), starts=0.0, ends=1.0)
    first, last = one.frame(0).astype(int), one.frame(one.still[0]).astype(int)
    way, _ = one._placed(one._lens(0), np.linspace(0, TOTAL, 2000))
    near = np.zeros(first.shape[:2], bool)
    for x, y in way.astype(int):
        near[max(0, y - 30) : y + 30, max(0, x - 30) : x + 30] = True

    assert (~near).any()
    assert (first[~near] == last[~near]).all()


def test_the_places_of_both_shots_are_where_the_way_passes():
    one = painter()
    landing, opening = one.landing_spots(), one.opening_spots()

    assert len(landing) == 61
    assert all(0 < x < 1 and 0 < y < 1 for x, y in (*landing, *opening))
    # The marker waits where the next shot opens.
    at, _ = one._placed(one._lens(len(one) - 1), np.array([one.ride.along[-1]]))
    assert opening[-1] == pytest.approx(tuple(at[0] / one.size), abs=0.01)


def test_words_go_softly_before_the_next_shot_fills_the_frame():
    one, bare = painter(said=replace(SAID, credit=CREDIT)), painter(said=Said())

    def written(seconds):
        return _letters(one, min(round(seconds * one.ride.fps), len(one) - 1)).max()

    assert written(one.ride.arrives) > 0.9
    assert 0.2 < written(one.ride.arrives + 0.35) < 0.8
    # Most of the next shot's flight is still to come.
    assert written(one.ride.arrives + 0.75) == 0
    assert (one.frame(len(one) - 1) == bare.frame(len(bare) - 1)).all()


def test_the_totals_come_when_everything_stands_and_can_be_read_for_three_seconds():
    one = painter()
    shown = [
        max(share for line, share in one._words_at(number) if line.words in TOTALS)
        for number in range(0, len(one), 3)
    ]

    assert max(shown[: round(one.ride.rests * 10)]) == 0
    assert sum(share > 0.9 for share in shown) * 3 / one.ride.fps >= 3


def test_all_frames_that_stand_still_are_the_same():
    one = painter(said=replace(SAID, credit=CREDIT))

    assert len(one.still) / one.ride.fps > 3
    assert (one.frame(one.still[0]) == one.frame(one.still[-1])).all()
    assert (one.frame(one.still[0]) != one.frame(one.still[0] - 6)).any()


@pytest.mark.parametrize("size", [(720, 1280), (1920, 1080)])
def test_totals_with_long_units_stay_on_the_frame(size):
    said = Said(rows("1 146,5 kilometrů · 26 hodin 53 minut a něco", "+12 345 m"))
    letters = _letters(painter(size, said), 330)

    assert letters.max() > 0.9
    assert letters[:, -40:].max() < 0.05


def test_words_never_run_out_of_the_frame():
    # The narrowest film there is.
    credited = painter((720, 1280), Said(credit=CREDIT))
    letters = _letters(credited, round(credited.ride.arrives * credited.ride.fps))

    assert letters[:, :3].max() < 0.05 and letters[:, -3:].max() < 0.05


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
@pytest.mark.parametrize("ground", [(252, 252, 252), (232, 226, 208), (150, 146, 130)])
def test_all_words_can_be_read_without_anything_behind_them(size, ground, monkeypatch):
    # WHY: a ground of one colour, as light as snow or as dark as forest gets on these maps.
    flat = np.full((size[1], size[0], 3), ground, np.uint8)
    monkeypatch.setattr(Above, "ground", lambda _self: flat.copy())
    one = painter(size, replace(SAID, credit=CREDIT), tilted=False)
    frame, letters = one.frame(330), _letters(one, 330)

    for line, _ in one._words_at(330):
        left, top, right, bottom = line.box
        shown, ink = frame[top:bottom, left:right], letters[top:bottom, left:right]
        ring = (cv2.dilate(ink, np.ones((3, 3))) > 0.5) & (ink < 0.02)
        reads = contrast(np.median(shown[ink > 0.85], axis=0), np.median(shown[ring], axis=0))
        assert float(reads) >= 4.5, line.words
        # No patch, no band: a line's height away the ground is as it was.
        away = frame[max(0, top - line.size) : top - 6, left:right]
        assert np.abs(away.astype(int) - ground).max() <= 1 or line.words != TOTALS[0]


def test_the_figures_stand_where_the_ground_is_quiet_and_the_way_is_not():
    calm = np.full((1080, 1920, 3), 228, np.uint8)
    busy = calm.copy()
    busy[600:, :, :] = np.random.default_rng(3).integers(60, 250, (480, 1920, 1), np.uint8)
    ink = painter()._ink
    nowhere = np.empty((0, 2))

    right, top = quietest(TOTALS, busy, nowhere, ink)
    assert top
    # The way through the upper corner that would have been taken.
    x = 1700.0 if right else 200.0
    way = np.column_stack((np.full(50, x), np.linspace(0, 400, 50)))
    assert quietest(TOTALS, busy, way, ink) == (not right, True)


def test_the_credit_is_small_and_across_from_the_figures():
    for size in ((1920, 1080), (1080, 1920)):
        one = painter(size, Said(rows("12 km"), CREDIT))
        lines, figures = one._credit_lines(), one._block.totals()

        assert {line.size for line in lines} == {13}
        assert len(lines) <= 2
        assert " ".join(line.words for line in lines).replace("\N{NO-BREAK SPACE}", " ") == CREDIT
        assert all(line.box[1] > size[1] * 0.85 for line in lines)
        assert not any(
            line.box[0] < figure.box[2] and line.box[2] > figure.box[0]
            and line.box[1] < figure.box[3] and line.box[3] > figure.box[1]
            for line in lines for figure in figures
        )  # fmt: skip


def test_a_marked_part_is_told_from_the_rest_at_the_size_of_a_phone():
    """A third of the film's size, where a line is three pixels wide."""
    parts = painter((1080, 1920), Said(marked=[Mark(2_000.0, 9_000.0)]), tilted=False)
    plain = painter((1080, 1920), Said(), tilted=False)
    number = len(parts) - 40

    small, bare = (
        cv2.resize(each.frame(number), (360, 640), interpolation=cv2.INTER_AREA).astype(int)
        for each in (parts, plain)
    )

    brighter = (small.mean(axis=2) - bare.mean(axis=2)) > 40
    assert brighter.sum() > 200


@pytest.mark.parametrize("closer", [1.0, 1.9, 2.0, 3.7])
def test_beads_stay_where_they_are_as_the_camera_comes_closer(closer):
    far, _ = spread(100.0, 1_000.0, 80.0, 1.0)
    near, sizes = spread(100.0, 1_000.0, 80.0, closer)

    assert set(far) <= set(near) and near.min() >= 100 and near.max() <= 1_000
    assert np.diff(np.sort(near)).min() >= 80 / 2 / closer
    assert ((sizes > 0) & (sizes <= 1)).all()


def test_each_ground_looks_different_on_the_map_and_in_its_strip():
    pictures = []
    for look in Look:
        marks = [Mark(1_000.0, 9_000.0, look)]
        one = painter((960, 540), Said([Row(total="9 km", ground=marks)], marked=marks))
        frame = one.frame(len(one) - 50).astype(int)
        pictures.append(frame)
        box = one._block.box
        strip = frame[int(box.bottom) - 14 : int(box.bottom) + 2, int(box.left) : int(box.right)]
        assert (np.abs(strip - one._ink.line).max(axis=2) < 30).any()
    for one, two in combinations(pictures, 2):
        assert (np.abs(one - two).max(axis=2) > 60).sum() > 150


def test_a_part_is_marked_with_its_words_and_not_on_a_way_that_has_shades():
    part = Highlight(Measured.HEIGHT, 4_000.0, 8_000.0, 1.0, 0.08)
    x, y = (float(each) for each in COURSE.at(6_000.0))
    place = Place("Climb · 4 km · 8%", 6_000.0, x, y, part)
    named = painter((960, 540), Said(places=[place]))
    assert named._parts == [part]

    along = np.linspace(0, COURSE.length, 160)
    speed = Series(Measured.SPEED, along, np.linspace(5, 9, 160), 1.0)
    shaded = Row(graph=Graph.of(speed, Buckets.of(speed)))
    assert painter((960, 540), Said([shaded], places=[place]))._parts == []


def test_a_marked_part_looks_different_behind_the_marker_alone():
    marked = painter((960, 540), Said(marked=[Mark(2_000.0, 9_000.0)]), tilted=False)
    bare = painter((960, 540), Said(), tilted=False)
    number = len(marked) - 40
    apart = np.abs(marked.frame(number).astype(int) - bare.frame(number)).max(axis=2) > 30

    assert apart.sum() > 100
    ahead = painter((960, 540), Said(marked=[Mark(11_500.0, 11_900.0)]), tilted=False)
    assert float(ahead.ride.along[60]) < 11_500
    assert (ahead.frame(60) == bare.frame(60)).all()


def test_the_sign_of_copyright_stays_with_the_name_after_it():
    credit = f"{CREDIT} · Esri, Maxar, Earthstar Geographics · © OpenStreetMap contributors"
    broken = 0
    for wide in range(600, 1921, 24):
        lines = credit_lines(credit, (wide, 1080), (False, False))
        broken += len(lines) > 1
        assert not any(line.words.endswith("©") for line in lines)
    assert broken


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_no_name_stands_on_the_way_and_all_are_as_large_on_an_upright_film(size):
    places = tuple(on_way(f"Village {n}", n / 5 * TOTAL) for n in range(6))
    one = painter(size, Said(SAID.rows, SAID.credit, places=places), starts=0.0, ends=1.0)
    lens = one._lens(one._at_rest())
    way, _ = one._placed(lens, np.linspace(0, TOTAL, 4000))

    assert one._pins
    for pin in one._pins:
        at, _ = one._placed(lens, np.array([one._named[pin.name or ""].comes]))
        spot = spot_of(pin, (float(at[0][0]), float(at[0][1])), size)
        assert spot is not None and getattr(spot.font, "size", 0) == 56
        left, top, right, bottom = spot.letters
        off = np.maximum(way - (right, bottom), (left, top) - way).max(axis=1)
        # Half the line and its rim are eight pixels wide.
        assert off.min() > 10


def _beside(name, metre, metres_off):
    """A place this far east of where the way is at a metre."""
    place = on_way(name, metre)
    return place._replace(x=place.x + metres_off)


@pytest.mark.parametrize("tilted", [True, False])
def test_a_place_beside_the_way_is_named_where_it_is_and_covers_nothing(tilted):
    place = _beside("Lakeside", 0.5 * TOTAL, 450)
    one = painter(said=replace(SAID, places=(place,)), tilted=tilted, starts=0.0, ends=1.0)
    number = one.still[0]
    lens = one._lens(number)
    [at], _ = lens.place(
        np.array([place.x]), np.array([place.y]), one._terrain.height_at(place.x, place.y)
    )
    way, _ = one._placed(lens, np.linspace(0, TOTAL, 4000))

    [pin] = one._pins
    spot = spot_of(pin, one._standing(lens, [place])[0], one.size)
    assert np.hypot(*(spot.at - at)) < 3 < np.hypot(*(way - spot.at).T).min()
    left, top, right, bottom = spot.letters
    assert np.maximum(way - (right, bottom), (left, top) - way).max(axis=1).min() > 0
    for line, share in one._words_at(number):
        if share > 0.9:
            assert clear_of(spot.letters, Box(*line.box), one.size) == 1


def test_a_place_outside_the_picture_has_no_name():
    far = _beside("Elsewhere", 0.5 * TOTAL, 90_000)
    one = painter(said=Said(places=(far, on_way("Halfway", 0.5 * TOTAL))), starts=0.0, ends=1.0)

    assert [pin.name for pin in one._pins] == ["Halfway"]


def test_a_place_the_edge_cuts_off_has_no_name():
    """Its name would stand alone at the edge, right over the figures."""
    cut_off = 0
    # Hold the view fixed. Fitting the camera to each label can jump past the edge.
    view = painter(said=Said(), starts=0.0, ends=1.0)
    for metres_off in range(4500, 11001, 100):
        place = _beside("Next door", 0.5 * TOTAL, metres_off)
        one = Painter(view.ride, view._terrain, Said(places=(place,)))
        (x, y), room = one._standing(one._lens(one._at_rest()), [place])[0], 15 * one._unit
        wide, high = one.size
        if not (room < x < wide - room and room < y < high - room):
            cut_off += -room < x < wide + room and -room < y < high + room
            assert not one._pins, metres_off
    assert cut_off
    assert painter(said=Said(places=(on_way("Halfway", 0.5 * TOTAL),)), starts=0.0, ends=1.0)._pins


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
@pytest.mark.parametrize("tilted", [True, False])
def test_no_name_lies_on_the_way_while_the_map_still_moves(size, tilted):
    places = tuple(on_way(f"Village {n}", n / 8 * TOTAL) for n in range(9))
    one = painter(size, Said(places=places), tilted=tilted, starts=0.0, ends=1.0)

    assert one._pins
    for number in range(0, one.still[0], 5):
        lens, here = one._lens(number), float(one.ride.along[number])
        way, _ = one._placed(lens, np.arange(0, here + 1, 20.0))
        for pin in one._pins:
            place = one._named[pin.name or ""]
            spot = spot_of(pin, one._standing(lens, [place])[0], size)
            if spot is None or spot.pushed > 0 or not one._come(place.comes, number):
                continue
            left, top, right, bottom = spot.letters
            off = np.maximum(way - (right, bottom), (left, top) - way).max(axis=1)
            assert off.min() > 0, (pin.name, number)


def test_a_name_that_the_edge_would_push_at_rest_takes_another_side_or_goes(monkeypatch):
    drawn = 0
    for metres_off in (-1500, -450, 300, 450, 1500):
        place = _beside("Setting off", 0.06 * TOTAL, metres_off)
        one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
        drawn += len(one._pins)
        number = int(np.searchsorted(one.ride.along, place.comes)) + one.ride.fps
        assert not one._pins or _shows(one, number, monkeypatch) == 1
        assert not one._pins or _shows(one, one.still[0], monkeypatch) == 0
    assert 0 < drawn < 5


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
@pytest.mark.parametrize("on", [COURSE, across(20), shaky(20)], ids=["north", "east", "shaky"])
def test_the_way_stays_as_large_as_the_frame_allows_however_many_towns_are_beside_it(size, on):
    towns = tuple(
        Place(f"A Town With A Long Name {n}", n / 6 * on.length, float(x) + off, float(y))
        for n, off in enumerate((-900, 900, -1800, 1800, 600, -600, 1200))
        for x, y in [on.at(n / 6 * on.length)]
    )
    bare, named = (
        painter(size, Said(GRAPHS, CREDIT, places=places), starts=0.0, ends=1.0, on=on)
        for places in ((), towns)
    )

    large = [
        np.ptp(one._placed(one._rest[0], np.linspace(0, on.length, 900))[0], axis=0).max()
        for one in (bare, named)
    ]
    assert large[1] > 0.8 * large[0]
    assert len(named._pins) <= 2


def test_a_town_far_beside_the_way_is_not_named():
    town = _beside("Over there", 0.5 * TOTAL, 2600)
    one = painter(said=Said(places=(town,)), starts=0.0, ends=1.0)
    way, _ = one._placed(one._rest[0], np.linspace(0, TOTAL, 900))
    [at] = one._standing(one._rest[0], [town])

    assert np.all((at > 0) & (at < one.size)) and np.hypot(*(way - at).T).min() > 90 * one._unit
    assert not one._pins


def _climb(*spots):
    part = Highlight(Measured.HEIGHT, 0.2 * TOTAL, 0.6 * TOTAL, 1.0, 0.08, "Col")
    first, *others = [on_way(name, share * TOTAL)._replace(part=part) for name, share in spots]
    return first._replace(others=others)


def test_a_climb_is_told_with_fewer_words_where_there_is_no_room_for_all():
    long = "A col with a name far too long for any frame " * 3
    one = painter(said=Said(places=(_climb((long, 0.4), ("Col", 0.4), ("Other", 0.5)),)))

    assert [pin.name for pin in one._pins] == ["Col"]
    # The line has its mark as soon as something says what it is.
    assert [part.name for part in one._parts] == ["Col"]
    assert not painter(said=Said(places=(_climb((long, 0.4)),)))._parts


def _drawn(graph):
    """What a graph alone leaves on an even frame, halfway and at the end."""
    block = Block([Row(total="", graph=graph)], TOTAL, (960, 540), CORNERS[0])
    ink, frames = painter()._ink, []
    for share in (0.5, 1.0):
        frame = np.full((540, 960, 3), 200, np.uint8)
        block.draw(frame, share * TOTAL, ink, lambda _row: 1.0)
        frames.append(np.abs(frame.astype(int) - 200).max(axis=2) > 6)
    return [np.ptp(np.flatnonzero(frame.any(axis=0))) for frame in frames]


def test_bars_and_zones_open_as_the_marker_goes():
    along = np.linspace(0, TOTAL, 50)
    split = [(Split(at * TOTAL / 5, (at + 1) * TOTAL / 5, 3.0, at % 4), 0.5) for at in range(5)]
    for graph in (
        Graph(along, along / TOTAL, bars=split),
        Graph(along, along / TOTAL, zones=(0.2, 0.0, 0.5, 0.3)),
    ):
        half, whole = _drawn(graph)
        assert half == pytest.approx(whole / 2, abs=4)


def test_a_route_name_has_time_to_be_read_then_leaves_the_map():
    place = on_way("Ridge", 0.5 * TOTAL)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
    here = np.searchsorted(one.ride.along, place.comes)
    assert one._visibility(place, here - 1) == 0
    assert one._visibility(place, here + one.ride.fps) == 1
    assert one._visibility(place, here + 3 * one.ride.fps) == 0
    next_piece = painter(said=Said(places=(place,)), starts=0.5, ends=1.0)
    assert all(next_piece._visibility(place, n) == 0 for n in range(len(next_piece)))


def test_a_later_crossing_does_not_hide_a_name_that_has_already_faded():
    route = drawn([-2000, 0, 2000, 2000, 0, 0], [0, 0, 0, 2000, 2000, -2000])
    x, y = route.at(2000.0)
    place = Place("The Ridge", 2000.0, float(x), float(y), quiet=True)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=0.45, on=route, tilted=False)
    assert [pin.name for pin in one._pins] == [place.name]


@pytest.mark.parametrize("share", [0.75, 0.82, 0.91])
def test_a_moving_camera_must_not_lose_a_name_that_fits_at_rest(share, monkeypatch):
    route = across(40)
    metre = route.length * share
    x, y = route.at(metre)
    place = Place("Ridge", metre, float(x), float(y))
    one = painter(
        said=Said(places=(place,)), starts=0, ends=1, on=route, tilted=False, follows=True
    )
    assert place.name in one.told
    here = int(np.searchsorted(one.ride.along, metre))
    assert _shows(one, here + one.ride.fps, monkeypatch) == 1


def test_a_shared_prefix_does_not_extend_a_label_through_a_later_pause():
    first = on_way("Point", 0.1 * TOTAL)
    other = on_way("Point Two", 0.9 * TOTAL)
    waits = [Wait(p.comes, READ_SECONDS, tells=p.name) for p in (first, other)]
    one = painter(said=Said(places=(first, other)), starts=0, ends=1, waits=waits)
    later = round(one.ride.waits[-1][1] * one.ride.fps)
    assert one._visibility(first, later) == 0


def test_finish_name_fades_before_the_renderer_reuses_a_frame():
    place = on_way("Finish", TOTAL)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
    here = round(one.ride.rests * one.ride.fps)
    assert one._visibility(place, here + one.ride.fps) == 1
    assert one.still and one._visibility(place, one.still[0]) == 0
    assert np.array_equal(one.frame(one.still[0]), one.frame(one.still[-1]))


def test_a_point_from_another_piece_cannot_take_a_label_slot():
    first = on_way("First", 0.2 * TOTAL)
    last = on_way("Last", 0.9 * TOTAL)
    one = painter(said=Said(places=(first, last)), starts=0.5, ends=1.0)
    assert "First" not in one.told
    assert "Last" in one.told


def test_a_name_frees_its_place_when_the_way_returns_long_after_it_faded():
    route = drawn([-3000, 0, 3000, 0, -3000], [0, 0, 0, 0, 0])
    x, y = route.at(3000.0)
    first = Place("Ridge", 3000.0, float(x), float(y))
    last = Place("Pass", 9000.0, first.x, first.y)
    one = painter(said=Said(places=(first, last)), starts=0, ends=1, on=route, tilted=False)
    assert one.told == {"Ridge", "Pass"}


def test_a_name_keeps_its_place_while_the_marker_is_still_there():
    first = on_way("Ridge", 0.4 * TOTAL)
    other = first._replace(name="Pass")
    one = painter(said=Said(places=(first, other)), starts=0, ends=1, tilted=False)
    assert one.told == {"Ridge"}
