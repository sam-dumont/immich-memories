"""The stops of a trip on the opening that travels all of its way.

Tiles are faked with one colour and FFmpeg's stdin is captured, so nothing here reaches a tile
server or writes a video.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories.processing.trip_opening import TripOpening
from immich_memories.titles.map_animation import create_map_fly_video
from immich_memories.titles.map_look import BLUE, ink_on
from immich_memories.titles.map_way import MapWay

HOME = (48.86, 2.35)
FIRST, MIDDLE, LAST = (45.90, 6.13), (45.56, 5.92), (45.19, 5.72)
# A walk away from the first: their names can't both stand on a map of the whole way.
NEXT_DOOR = (45.88, 6.12)


RECORDED = MapWay(((np.linspace(45.90, 45.19, 300), np.linspace(6.13, 5.72, 300)),))
FPS, SECONDS, TRAVELS = 10.0, 9.0, 4.0


def frames(
    stops, names, *, size=(640, 360), opens=True, way=RECORDED, home=HOME, **more
) -> list[np.ndarray]:
    opening = TripOpening(tuple(range(len(stops))), SECONDS, TRAVELS, 2.0) if opens else None
    sent: list[bytes] = []
    pipe = MagicMock(returncode=0)
    pipe.stdin.write.side_effect = sent.append
    pipe.wait.return_value = 0

    def plates(_cmd, stream):
        sent.extend(stream)
        return 0, ""

    # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
    with (
        patch(
            "immich_memories.titles.map_animation.seen_from_above",
            lambda *view: Image.new("RGB", view[3:], (40, 50, 60)),
        ),
        # WHY: fetching ahead would reach the tile host
        patch("immich_memories.titles.map_animation._LOOKAHEAD_VIEWS", 0),
        # WHY: replaces the FFmpeg encodes; the frames they would have written are checked
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        patch("immich_memories.processing.ffmpeg_runner.write_frames_to_ffmpeg", plates),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_fly_video(
            home, stops, "FOUR DAYS IN THE HILLS", Path("unwritten.mp4"), *size,
            duration=SECONDS if opens else 6.0, fps=FPS, way=way, opening=opening,
            destination_names=names, **more,
        )  # fmt: skip
    return [np.frombuffer(raw, np.uint8).reshape(size[1], size[0], 3).astype(int) for raw in sent]


def drawn(film, bare) -> list[np.ndarray]:
    """What the pins and names changed on each frame."""
    return [np.any(one != other, axis=2) for one, other in zip(film, bare, strict=True)]


def groups(changed: np.ndarray) -> int:
    """How many separate things were drawn, a pin and its name being one."""
    joined = cv2.dilate(changed.astype(np.uint8), np.ones((13, 13), np.uint8))
    return cv2.connectedComponents(joined)[0] - 1


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
def test_an_opening_on_the_whole_way_names_every_stop(size) -> None:
    stops = [FIRST, MIDDLE, LAST]
    bare = frames(stops, ["", "", ""], size=size)
    film = frames(stops, ["Lakeside", "Midtown", "Hillfoot"], size=size)

    assert groups(drawn(film, bare)[-1]) == 3
    assert np.array_equal(film[-1], film[-10])


def test_a_stop_the_recording_misses_is_in_sight_too() -> None:
    stops = [FIRST, LAST, (45.05, 7.67)]
    names = ["Lakeside", "Hillfoot", "Faraway"]
    assert groups(drawn(frames(stops, names), frames(stops, ["", "", ""]))[-1]) == 3


def test_of_two_names_with_no_room_the_first_stays_and_the_other_goes_with_its_pin() -> None:
    stops = [FIRST, NEXT_DOOR, LAST]
    film = frames(stops, ["Lakeside", "Nextdoor", "Hillfoot"])
    assert np.array_equal(film[-1], frames(stops, ["Lakeside", "", "Hillfoot"])[-1])


def test_the_last_stop_comes_before_the_ones_on_the_way() -> None:
    stops = [FIRST, (45.21, 5.73), LAST]
    film = frames(stops, ["Lakeside", "Almost", "Hillfoot"])
    assert np.array_equal(film[-1], frames(stops, ["Lakeside", "", "Hillfoot"])[-1])


def test_no_name_is_drawn_over_another() -> None:
    stops = [FIRST, MIDDLE, LAST]
    bare = frames(stops, ["", "", ""])
    film = frames(stops, ["Lakeside", "Midtown", "Hillfoot"])
    alone = frames(stops, ["Lakeside", "", ""])
    seen = [mark.any() for mark in drawn(alone, bare)]
    assert sum(seen) > 10
    for full, one, mark in zip(film, alone, drawn(alone, bare), strict=True):
        assert np.array_equal(full[mark], one[mark])


def test_nothing_of_the_trip_shows_ahead_of_the_point() -> None:
    """Every stop lies further down than the one before it, so what is still to come does too."""
    film = frames([FIRST, MIDDLE, LAST], ["Lakeside", "Midtown", "Hillfoot"])
    # The title has gone and the point stands at the start.
    waits = [k for k, frame in enumerate(film) if len(_rows(frame, film[0])) > 0][0]
    lowest = [_rows(frame, film[0]).max(initial=0) for frame in film]
    landed = round((SECONDS - 2.0 - TRAVELS) * FPS)
    travelling = lowest[landed:-20]

    assert waits < landed
    assert travelling[0] < 0.45 * 360 < 0.7 * 360 < lowest[-1]
    # It goes down step by step, never to the end at once.
    assert max(np.diff(travelling)) < 0.12 * 360
    assert sum(row < lowest[-1] - 30 for row in travelling) > 0.6 * len(travelling)


def test_a_stop_comes_up_when_the_point_gets_there() -> None:
    stops = [FIRST, MIDDLE, LAST]
    bare = frames(stops, ["", "", ""])
    film = frames(stops, ["Lakeside", "Midtown", "Hillfoot"])
    counts = [groups(mark) for mark in drawn(film, bare)]
    first, second, third = (counts.index(number) for number in (1, 2, 3))

    assert first < second - 8 < third - 16


def test_the_title_has_gone_before_the_first_name_comes() -> None:
    stops = [FIRST, MIDDLE, LAST]
    named = drawn(frames(stops, ["Lakeside", "Midtown", "Hillfoot"]), frames(stops, ["", "", ""]))
    film = frames(stops, ["", "", ""])
    title = (slice(int(0.7 * 360), int(0.8 * 360)), slice(120, 520))
    ground = film[-25][5, 5]
    first = next(k for k, mark in enumerate(named) if mark.any())

    assert np.any(film[15][title] != ground)
    assert (film[first][title] != ground).mean() < 0.1


def test_the_end_stands_still_for_two_seconds_with_what_was_travelled() -> None:
    stops = [FIRST, MIDDLE, LAST]
    silent = frames(stops, ["", "", ""])
    film = frames(stops, ["", "", ""], totals=("4 days", "3 places"))

    assert not drawn(film, silent)[-25].any()
    assert drawn(film, silent)[-1].any()
    assert all(np.array_equal(film[-1], frame) for frame in film[-14:])


def test_without_a_home_it_opens_on_the_first_stop() -> None:
    film = frames([FIRST, MIDDLE, LAST], ["Lakeside", "Midtown", "Hillfoot"], home=FIRST)

    assert len(film) == SECONDS * FPS
    assert groups(np.any(film[-1] != film[-1][5, 5], axis=2)) >= 1


def _rows(frame: np.ndarray, plain: np.ndarray) -> np.ndarray:
    """The rows where something of the way stands: its middle columns, without the title's look."""
    return np.flatnonzero(
        np.any(np.abs(frame - plain[5, 5]) > 60, axis=2)[:, 200:440].sum(axis=1) > 2
    )


def test_the_names_come_up_without_a_jump() -> None:
    stops = [FIRST, MIDDLE, LAST]
    bare = frames(stops, ["", "", ""])
    film = frames(stops, ["Lakeside", "Midtown", "Hillfoot"])
    counts = [groups(mark) for mark in drawn(film, bare)]
    # Once a stop shows it stays.
    assert counts == sorted(counts) and counts[-1] == 3


def test_an_opening_on_the_first_stop_stays_as_it_was() -> None:
    stops = [FIRST, NEXT_DOOR, LAST]
    film = frames(stops, ["Lakeside", "Nextdoor", "Hillfoot"], opens=False)
    first = frames(stops, ["Lakeside", "", ""], opens=False)
    assert all(np.array_equal(a, b) for a, b in zip(film, first, strict=True))


def test_the_way_the_pins_and_the_names_take_their_colours_from_the_look() -> None:
    names = ["Lakeside", "Midtown", "Hillfoot"]
    last = frames([FIRST, MIDDLE, LAST], names, size=(1280, 720))[-1]
    ink = ink_on(np.tile(last[5, 5], (4, 1)).astype(np.uint8), BLUE)

    for colour in (ink.line, ink.rim, ink.letters):
        assert (np.abs(last - colour).max(axis=2) < 40).sum() > 20
