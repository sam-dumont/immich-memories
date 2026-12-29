"""What a frame of the map shows, and where it says the two shots belong."""

from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from immich_memories.route_map.journey import Moment, Ride
from immich_memories.route_map.pace import MAP_SECONDS
from immich_memories.route_map.painter import Painter, Place, Said
from immich_memories.route_map.sources import CREDIT
from immich_memories.route_map.words import credit_lines, quietest
from immich_memories.titles.map_look import contrast
from immich_memories.titles.map_pins import Box, clear_of, spot_of
from tests.route_map.scenes import course, on_even_ground

COURSE = course()
TOTAL = COURSE.length
SAID = Said(("12 km", "2 h", "+640 m"), "From open data")


def painter(size=(640, 360), said=SAID, *, tilted=True, starts=0.3, ends=0.6):
    moment = Moment(starts * TOTAL, ends * TOTAL, MAP_SECONDS, seed=7, tilted=tilted)
    ground = on_even_ground(COURSE, lambda style, at: Ride(COURSE, moment, style, size, 30, at))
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
    whole = Said(places=places, marked=((0.45 * TOTAL, 0.7 * TOTAL),))
    one = painter(size, whole, tilted=tilted, starts=0.0, ends=1.0)
    one_colour = np.full((size[1], size[0], 3), 226, np.uint8)
    # WHY: on ground of one colour, whatever isn't that colour was drawn on it.
    monkeypatch.setattr(type(one._view(0)), "ground", lambda _self: one_colour.copy())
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


def test_a_place_the_map_leaves_is_named_before_and_after_and_not_held_at_the_edge(monkeypatch):
    metre = 0.06 * TOTAL
    place = _beside("Setting off", metre, 150)
    one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
    # On the side the camera leaves it by.
    assert one._pins[0].side == "right"
    there, rests = int(np.searchsorted(one.ride.along, metre)), one.still[0]
    spots = {
        number: spot_of(one._pins[0], one._standing(one._lens(number), [place])[0], one.size)
        for number in range(there, rests, 2)
    }
    gone = [number for number, spot in spots.items() if spot is None]
    # The edge would keep the name in the frame, further and further from its place.
    held = [number for number, spot in spots.items() if spot is not None and spot.pushed > 8]

    assert gone and held
    assert max(_shows(one, number, monkeypatch) for number in range(there, gone[0], 2)) > 0.9
    assert not any(_shows(one, number, monkeypatch) for number in held)
    assert _shows(one, rests, monkeypatch) == 1


def test_a_place_gives_way_to_the_words_it_passes_under(monkeypatch):
    one = painter(said=Said(places=(on_way("Halfway", 0.5 * TOTAL),)), starts=0.0, ends=1.0)
    number = one.still[0]
    here = spot_of(one._pins[0], _at(one, number, 0.5 * TOTAL), one.size).letters
    over_it = one._lines(("38 km/h",))[0]._replace(at=(here.left, here.top))

    assert _shows(one, number, monkeypatch, [(over_it, 1.0)]) == 0
    assert _shows(one, number, monkeypatch, [(over_it, 0.0)]) == 1
    assert _shows(one, number, monkeypatch) == 1


def test_the_last_place_comes_up_although_it_was_measured_past_the_end():
    one = painter(said=Said(places=(on_way("The end", TOTAL + 40),)), starts=0.0, ends=1.0)

    assert one._come(TOTAL + 40, one.still[0]) == 1


def test_one_figure_goes_with_the_marker_and_is_not_new_on_every_frame():
    asked = []

    def going(since, until):
        asked.append((since, until))
        return f"{len(asked)} km/h"

    one = painter(said=replace(SAID, going=going))
    said = [
        [line.words for line, share in one._words_at(number) if share > 0]
        for number in range(round(one.ride.rests * 30))
    ]
    figures = [words[-1] for words in said if words and words[-1].endswith("km/h")]

    assert all(sum(word.endswith("km/h") for word in words) <= 1 for words in said)
    # Two or three times a second is as often as anybody reads.
    assert 1 < len(set(figures)) <= len(figures) / 9
    assert all(since < until for since, until in asked)
    # It is gone when the totals stand.
    assert [line.words for line, share in one._words_at(one.still[0]) if share > 0] == [
        "12 km", "2 h", "+640 m", "From open data",
    ]  # fmt: skip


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


def test_the_totals_come_when_everything_stands_and_can_be_read_for_four_seconds():
    one = painter()
    shown = [
        max(share for line, share in one._words_at(number) if line.words in SAID.totals)
        for number in range(0, len(one), 3)
    ]

    assert max(shown[: round(one.ride.rests * 10)]) == 0
    assert sum(share > 0.9 for share in shown) * 3 / one.ride.fps >= 4


def test_all_frames_that_stand_still_are_the_same():
    one = painter(said=replace(SAID, credit=CREDIT))

    assert len(one.still) / one.ride.fps > 4
    assert (one.frame(one.still[0]) == one.frame(one.still[-1])).all()
    assert (one.frame(one.still[0]) != one.frame(one.still[0] - 6)).any()


@pytest.mark.parametrize("size", [(720, 1280), (1920, 1080)])
def test_totals_with_long_units_stay_on_the_frame(size):
    said = Said(("1 146,5 kilometrů · 26 hodin 53 minut a něco", "+12 345 m"))
    letters = _letters(painter(size, said), 200)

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
    one = painter(size, replace(SAID, credit=CREDIT), tilted=False)
    # WHY: a ground of one colour, as light as snow or as dark as forest gets on these maps.
    flat = np.full((size[1], size[0], 3), ground, np.uint8)
    monkeypatch.setattr(type(one._view(0)), "ground", lambda _self: flat.copy())
    frame, letters = one.frame(200), _letters(one, 200)

    for line, _ in one._words_at(200):
        left, top, right, bottom = line.box
        shown, ink = frame[top:bottom, left:right], letters[top:bottom, left:right]
        ring = (cv2.dilate(ink, np.ones((3, 3))) > 0.5) & (ink < 0.02)
        reads = contrast(np.median(shown[ink > 0.85], axis=0), np.median(shown[ring], axis=0))
        assert float(reads) >= 4.5, line.words
        # No patch, no band: a line's height away the ground is as it was.
        away = frame[max(0, top - line.size) : top - 6, left:right]
        assert np.abs(away.astype(int) - ground).max() <= 1 or line.words != SAID.totals[0]


def test_the_figures_stand_where_the_ground_is_quiet_and_the_way_is_not():
    calm = np.full((1080, 1920, 3), 228, np.uint8)
    busy = calm.copy()
    busy[600:, :, :] = np.random.default_rng(3).integers(60, 250, (480, 1920, 1), np.uint8)
    ink = painter()._ink
    nowhere = np.empty((0, 2))

    right, top = quietest(SAID.totals, busy, nowhere, ink)
    assert top
    # The way through the upper corner that would have been taken.
    x = 1700.0 if right else 200.0
    way = np.column_stack((np.full(50, x), np.linspace(0, 400, 50)))
    assert quietest(SAID.totals, busy, way, ink) == (not right, True)


def test_the_credit_is_small_and_across_from_the_figures():
    for size in ((1920, 1080), (1080, 1920)):
        one = painter(size, Said(("12 km",), CREDIT))
        lines, figures = one._credit_lines(), one._lines(("12 km",))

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
    parts = painter((1080, 1920), Said(marked=((2_000.0, 9_000.0),)), tilted=False)
    plain = painter((1080, 1920), Said(), tilted=False)
    number = len(parts) - 40

    small, bare = (
        cv2.resize(each.frame(number), (360, 640), interpolation=cv2.INTER_AREA).astype(int)
        for each in (parts, plain)
    )

    brighter = (small.mean(axis=2) - bare.mean(axis=2)) > 40
    assert brighter.sum() > 200


def test_a_marked_part_looks_different_behind_the_marker_alone():
    marked = painter((960, 540), Said(marked=((2_000.0, 9_000.0),)), tilted=False)
    bare = painter((960, 540), Said(), tilted=False)
    number = len(marked) - 40
    apart = np.abs(marked.frame(number).astype(int) - bare.frame(number)).max(axis=2) > 30

    assert apart.sum() > 100
    ahead = painter((960, 540), Said(marked=((11_500.0, 11_900.0),)), tilted=False)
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
    one = painter(size, Said(SAID.totals, SAID.credit, places=places), starts=0.0, ends=1.0)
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
    place = _beside("Lakeside", 0.5 * TOTAL, 900)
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
    for metres_off in range(4500, 5601, 50):
        place = _beside("Next door", 0.5 * TOTAL, metres_off)
        one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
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
    for metres_off in (-3000, -1500, 900, 1500, 3000):
        place = _beside("Setting off", 0.06 * TOTAL, metres_off)
        one = painter(said=Said(places=(place,)), starts=0.0, ends=1.0)
        drawn += len(one._pins)
        assert not one._pins or _shows(one, one.still[0], monkeypatch) == 1
    assert 0 < drawn < 5
