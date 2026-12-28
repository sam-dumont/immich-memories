"""A location card's frames: the camera travels, then sits still for the hold with the name up.

Tiles are faked (a colour that follows the camera) and FFmpeg's stdin is captured, so
nothing here reaches a tile server or writes a video.
"""

from __future__ import annotations

import itertools
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from immich_memories.processing.trip_opening import TripOpening
from immich_memories.titles.map_look import BLUE, ink_on

_W, _H, _FPS = 64, 36, 10.0


@pytest.fixture(autouse=True)
def _no_tiles_ahead(monkeypatch):
    from immich_memories.titles import map_animation

    # WHY: the tiles here are faked frame by frame; fetching ahead would reach the tile host.
    monkeypatch.setattr(map_animation, "_LOOKAHEAD_VIEWS", 0)


def _camera_colour(lat: float, lon: float, zoom: float, w: int, h: int) -> Image.Image:
    return Image.new("RGB", (w, h), (int(lat * 2) % 256, int(lon * 2) % 256, int(zoom * 10)))


class _Pipe:
    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.stdin = MagicMock()
        self.stdin.write.side_effect = self.frames.append
        self.stderr = None
        self.returncode = 0

    def wait(self) -> int:
        return 0


def _render_card(
    tmp_path: Path, came_from, destination, seconds: float, camera=_camera_colour
) -> list[bytes]:
    from immich_memories.titles.map_animation import create_map_move_video

    pipe = _Pipe()
    with (
        # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
        patch("immich_memories.titles.map_animation.seen_from_above", camera),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_move_video(
            came_from, destination, "Newtown", tmp_path / "card.mp4", seconds, _W, _H, _FPS
        )
    return pipe.frames


def test_a_card_reports_its_frames_and_composes_its_hold_once(tmp_path) -> None:
    from immich_memories.titles import map_animation

    reports: list[tuple[int, int]] = []
    composes = []
    compose = map_animation.overlay_composite

    def counted(*args):
        composes.append(1)
        return compose(*args)

    pipe = _Pipe()
    with (
        # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
        patch("immich_memories.titles.map_animation.seen_from_above", _camera_colour),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
        # WHY: counts the label compositing; the frames themselves are checked below
        patch.object(map_animation, "overlay_composite", counted),
    ):
        map_animation.create_map_move_video(
            (48.86, 2.35),
            (45.76, 4.84),
            "Newtown",
            tmp_path / "card.mp4",
            7.0,
            _W,
            _H,
            _FPS,
            frame_progress=lambda done, total: reports.append((done, total)),
        )

    assert reports[-1] == (70, 70)
    assert [done for done, _ in reports] == sorted(done for done, _ in reports)
    assert len(reports) >= 7
    # The label fades in over the last moving frames; the 20-frame hold reuses one frame.
    assert len(composes) <= 70 - 20 + 1
    assert len(pipe.frames) == 70 and all(f == pipe.frames[-1] for f in pipe.frames[-20:])


def test_a_card_flies_then_holds_still_on_the_named_place_for_two_seconds(tmp_path) -> None:
    frames = _render_card(tmp_path, (48.86, 2.35), (45.76, 4.84), 7.0)

    assert len(frames) == 70
    hold = frames[-20:]
    assert all(frame == hold[0] for frame in hold)
    assert frames[0] != hold[0]
    assert frames[10] != frames[30]


def test_the_trip_intro_lands_and_holds_on_its_named_stops(tmp_path) -> None:
    from immich_memories.processing.map_move_timing import MapMoveTiming
    from immich_memories.titles.map_animation import create_map_fly_video

    stops = [(45.76, 4.84), (43.30, 5.37)]
    seconds = MapMoveTiming().intro_seconds((48.86, 2.35), stops)
    pipe = _Pipe()
    with (
        # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
        patch("immich_memories.titles.map_animation.seen_from_above", _camera_colour),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_fly_video(
            (48.86, 2.35),
            stops,
            "A WEEK SOUTH",
            tmp_path / "intro.mp4",
            _W,
            _H,
            duration=seconds,
            fps=_FPS,
            destination_names=["Rivertown", "Porttown"],
        )

    assert 6.0 <= seconds <= 8.0
    assert len(pipe.frames) == round(seconds * _FPS)
    assert len(set(pipe.frames[-20:])) == 1


def _held_frame(tmp_path: Path, w: int, h: int) -> Image.Image:
    from immich_memories.processing.map_move_timing import MapMoveTiming
    from immich_memories.titles.map_animation import create_map_fly_video

    # Two stops north and south of each other, as a lakeside town and the ridge above it.
    stops = [(45.90, 6.13), (45.78, 6.08)]
    seconds = MapMoveTiming().intro_seconds((50.85, 4.35), stops)
    pipe = _Pipe()
    with (
        # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
        patch("immich_memories.titles.map_animation.seen_from_above", _camera_colour),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_fly_video(
            (50.85, 4.35),
            stops,
            "A WEEK IN FRANCE",
            tmp_path / "intro.mp4",
            w,
            h,
            duration=seconds,
            fps=5.0,
            destination_names=["Lakeside", "Ridge"],
        )
    return Image.frombytes("RGB", (w, h), pipe.frames[-1])


def _pin_rows(frame: Image.Image) -> list[int]:
    """Rows holding a pin, in the ink of the look on this ground, which stands over the title."""
    seen = np.asarray(frame).astype(int)
    ink = ink_on(np.tile(seen[2, 2], (4, 1)).astype(np.uint8), BLUE)
    return np.flatnonzero((np.abs(seen - ink.line).max(axis=2) < 25).sum(axis=1) > 1).tolist()


def test_the_held_stops_sit_clear_of_the_trip_title_in_landscape(tmp_path) -> None:
    rows = _pin_rows(_held_frame(tmp_path, 320, 180))

    assert rows, "no pin drawn"
    # The title's band starts about 63 % down a landscape frame; each name sits above its pin.
    assert rows[-1] < 0.6 * 180
    assert rows[0] >= 27


def test_the_held_stops_sit_clear_of_the_trip_title_in_portrait(tmp_path) -> None:
    rows = _pin_rows(_held_frame(tmp_path, 180, 320))

    assert rows, "no pin drawn"
    # A portrait title sits in the middle, its band from about 37 % down.
    assert rows[-1] < 0.37 * 320
    assert rows[0] >= 27


class _DiscardPipe:
    def __init__(self) -> None:
        self.stdin = self
        self.stderr = None
        self.returncode = 0

    def write(self, data: bytes) -> int:
        return len(data)

    def close(self) -> None:
        pass

    def wait(self) -> int:
        return 0


def _camera_path(tmp_path: Path, origin, destination, width: int, height: int, stops=None):
    from immich_memories.titles.map_animation import create_map_fly_video, create_map_move_video

    cameras = []

    def tiles(lat, lon, zoom, w, h):
        cameras.append((lat, lon, width / 2**zoom))
        return Image.new("RGB", (w, h), (40, 50, 60))

    with (
        # WHY: capture geographic framing at the external tile fetch boundary.
        patch("immich_memories.titles.map_animation.seen_from_above", tiles),
        # WHY: geometric tests inspect every frame request without encoding a large movie.
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=_DiscardPipe()),
        # WHY: the stderr reader requires a real encoder pipe.
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        if stops is None:
            create_map_move_video(
                origin, destination, "Newtown", tmp_path / "camera.mp4", 6.0, width, height, 1.0
            )
        else:
            create_map_fly_video(
                origin,
                stops,
                "A WEEK AWAY",
                tmp_path / "camera.mp4",
                width,
                height,
                duration=6.0,
                fps=1.0,
                destination_names=["Firsttown", "Lasttown"],
            )
    # The first look is at the landing alone, for the colours and the quietest corner.
    return cameras[1:]


def test_a_city_flight_is_close_at_both_ends_and_keeps_its_geography_at_4k(tmp_path):
    import pytest

    origin, destination = (50.85, 4.35), (48.86, 2.35)
    hd = _camera_path(tmp_path, origin, destination, 1920, 1080)
    uhd = _camera_path(tmp_path, origin, destination, 3840, 2160)

    assert hd[0][:2] == pytest.approx(origin)
    assert hd[-1][:2] == pytest.approx(destination)
    assert hd[0][2] == pytest.approx(1920 / 2**14)
    assert hd[-1][2] == pytest.approx(1920 / 2**14)
    assert max(view[2] for view in hd) > hd[0][2] * 2
    assert len(hd) == len(uhd)
    for lower, higher in zip(hd, uhd, strict=True):
        assert higher == pytest.approx(lower)


def test_the_intro_lands_close_to_its_first_stop_not_future_stops(tmp_path):
    import pytest

    from immich_memories.titles.map_animation import _geo_to_screen

    origin, paris, brest = (50.85, 4.35), (48.86, 2.35), (48.39, -4.49)
    cameras = _camera_path(tmp_path, origin, paris, 1920, 1080, [paris, brest])

    assert cameras[0][:2] == pytest.approx(origin)
    lat, lon, span = cameras[-1]
    assert span == pytest.approx(1920 / 2**14)
    sx, sy = _geo_to_screen(*paris, lat, lon, 14, 1920, 1080)
    assert 0.3 * 1920 < sx < 0.7 * 1920
    assert 0.12 * 1080 < sy < 0.6 * 1080


def test_stationary_and_nearby_towns_stay_finite_and_portrait_stays_close(tmp_path):
    import math

    import pytest

    origin = (50.85, 4.35)
    for destination in [origin, (50.851, 4.352)]:
        landscape = _camera_path(tmp_path, origin, destination, 1920, 1080)
        portrait = _camera_path(tmp_path, origin, destination, 1080, 1920)
        assert portrait[0][:2] == pytest.approx(origin)
        assert portrait[-1][:2] == pytest.approx(destination)
        for view in portrait:
            assert all(math.isfinite(value) for value in view)
            assert view[2] == pytest.approx(1080 / 2**14)
        for view in landscape:
            assert view[2] == pytest.approx(1920 / 2**14)


def _still_frames(tmp_path: Path, size=(_W, _H), fps=_FPS, **asked) -> tuple[list[bytes], list]:
    """The frames of a card for a film whose backgrounds stand still, and each land asked for."""
    from immich_memories.titles.generator import TitleScreenConfig
    from immich_memories.titles.trip_service import TripService

    frames: list[bytes] = []
    lands = []

    def land(tiles, zoom, center):
        lands.append((center[1], center[0], tiles.width / 2**zoom, tiles.width, tiles.height))
        return _camera_colour(center[1], center[0], zoom, tiles.width, tiles.height)

    def encode(_command, made):
        frames.extend(made)
        return 0, ""

    config = TitleScreenConfig(
        animated_background=False,
        resolution_width=size[0],
        resolution_height=size[1],
        fps=fps,
        map_ground=tmp_path / "ground",
        **asked,
    )
    with (
        # WHY: the satellite tiles come from a third-party server
        patch("immich_memories.titles.satellite_views.CachedStaticMap.render", land),
        # WHY: the heights and the land cover do too, and this map has to do without
        patch("immich_memories.titles.map_animation.Relief.under", side_effect=AssertionError),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.processing.ffmpeg_runner.write_frames_to_ffmpeg", encode),
    ):
        service = TripService(config, MagicMock(), tmp_path)
        assert (
            service.generate_location_move("Paris", (50.85, 4.35), (48.86, 2.35), 7).duration == 7
        )
    return frames, lands


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (3840, 2160)])
def test_with_still_backgrounds_a_map_is_three_small_views(tmp_path, size) -> None:
    _, lands = _still_frames(tmp_path, size, fps=1.0)

    assert len(lands) == 3
    # The tiles of the next whole zoom are at most twice as fine as the 360 pixels asked for.
    assert all(min(land[3:]) <= 2 * 360 for land in lands)
    assert lands[0][:2] == pytest.approx((50.85, 4.35))
    assert lands[-1][:2] == pytest.approx((48.86, 2.35))
    close = 1080 / 2**14 * size[0] / min(size)
    assert lands[0][2] == pytest.approx(close, rel=0.01)
    assert lands[-1][2] == pytest.approx(close, rel=0.01)
    assert lands[1][2] > 2 * close


def test_with_still_backgrounds_a_map_stands_fades_and_stands(tmp_path) -> None:
    frames, _ = _still_frames(tmp_path)

    assert len(frames) == 70
    assert frames[0] is frames[1]
    assert all(frame is frames[-1] for frame in frames[-20:])
    assert frames[0] != frames[-1]
    # Only the two fades of half a second make new frames.
    assert len(set(frames)) <= 3 + 2 * 5


def test_a_still_map_in_hdr_has_no_white_above_that_of_paper() -> None:
    from immich_memories.titles.colors import HDR_GRAPHICS_WHITE
    from immich_memories.titles.map_pins import Pin
    from immich_memories.titles.satellite_views import StillViews, title_on_a_band

    def whitest(hdr: bool) -> int:
        size = (640, 360)
        title = title_on_a_band("Lisbon", size, hdr)
        views = StillViews([Pin(0, 0, "Lisbon")], title, size, hdr, lambda *_: (320, 100))
        # WHY: the satellite tiles come from a third-party server
        with patch(
            "immich_memories.titles.satellite_views.CachedStaticMap.render",
            lambda tiles, **_: Image.new("RGB", (tiles.width, tiles.height)),
        ):
            seen = np.asarray(views.drawn((38.72, -9.14, 12.0), titled=True)).astype(int)
        grey = seen.max(axis=2) - seen.min(axis=2) <= 20
        return int(seen.max(axis=2)[grey].max())

    assert whitest(hdr=True) <= HDR_GRAPHICS_WHITE < whitest(hdr=False)


def _way_frames(tmp_path: Path, way, seconds: float = 7.0) -> list[Image.Image]:
    from immich_memories.titles.map_animation import create_map_move_video

    pipe = _Pipe()
    # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
    with (
        patch("immich_memories.titles.map_animation.seen_from_above", _camera_colour),
        # WHY: replaces the FFmpeg encode; the frames it would have written are what we check
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_move_video(
            (48.86, 2.35), (45.76, 4.84), "Newtown", tmp_path / "way.mp4", seconds, 320, 180, _FPS,
            way=way,
        )  # fmt: skip
    return [Image.frombytes("RGB", (320, 180), frame) for frame in pipe.frames]


def test_a_move_grows_the_way_that_was_recorded_and_changes_nothing_else(tmp_path) -> None:
    from immich_memories.titles.map_way import MapWay

    # South first and then east: far from the straight line the camera flies.
    south = np.linspace(48.86, 45.76, 200)
    way = MapWay(
        (
            (
                np.concatenate([south, np.full(200, 45.76)]),
                np.concatenate([np.full(200, 2.35), np.linspace(2.35, 4.84, 200)]),
            ),
        )
    )

    plain = [np.asarray(f, np.int16) for f in _way_frames(tmp_path, None)]
    drawn = [np.asarray(f, np.int16) for f in _way_frames(tmp_path, way)]
    changed = [int(np.any(a != b, axis=2).sum()) for a, b in zip(plain, drawn, strict=True)]

    assert changed[0] == 0
    assert changed[25] > 50
    # It arrives at the pin from the west, along the frame's own middle row.
    arrived = np.any(plain[-1] != drawn[-1], axis=2)
    assert arrived[:, 20].any() and not arrived[:, 300].any()
    assert all(np.array_equal(frame, drawn[-1]) for frame in drawn[-20:])


def _journey(tmp_path: Path) -> list[np.ndarray]:
    """The opening of a recorded trip: three seconds in the air, four on the way, two at rest."""
    from immich_memories.titles.map_animation import create_map_fly_video
    from immich_memories.titles.map_way import MapWay

    way = MapWay(((np.linspace(45.90, 45.19, 300), np.linspace(6.13, 5.72, 300)),))
    pipe = _Pipe()
    # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
    with (
        patch(
            "immich_memories.titles.map_animation.seen_from_above",
            lambda *view: Image.new("RGB", view[3:], (40, 50, 60)),
        ),
        # WHY: replaces the FFmpeg encode; the frames it would have written are checked
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
    ):
        create_map_fly_video(
            (48.86, 2.35), [(45.90, 6.13)], "FOUR DAYS", tmp_path / "way.mp4", 640, 360,
            duration=9.0, fps=5.0, way=way, opening=TripOpening((0,), 9.0, 4.0, 2.0),
        )  # fmt: skip
    return [np.asarray(Image.frombytes("RGB", (640, 360), raw)).astype(int) for raw in pipe.frames]


def test_a_journey_opens_on_all_of_its_way(tmp_path) -> None:
    frame = _journey(tmp_path)[-1]
    ink = ink_on(np.tile(frame[2, 2], (4, 1)).astype(np.uint8), BLUE)
    rows = np.nonzero(np.abs(frame - ink.line).max(axis=2) < 25)[0]
    # From end to end in sight, and no small thing in a wide country. The title has gone by then.
    assert rows.min() > 0.08 * 360 and rows.max() < 0.92 * 360
    assert rows.max() - rows.min() > 0.36 * 360


def test_a_way_far_from_home_grows_slowly_from_its_start(tmp_path) -> None:
    from immich_memories.titles.map_animation import create_map_fly_video
    from immich_memories.titles.map_way import MapWay

    way = MapWay(((np.linspace(45.90, 45.19, 300), np.linspace(6.13, 5.72, 300)),))
    shares: list[float] = []
    pipe = _Pipe()
    # WHY: replaces the satellite tile fetch, which goes to a third-party tile server
    with (
        patch("immich_memories.titles.map_animation.seen_from_above", _camera_colour),
        # WHY: replaces the FFmpeg encode, which nothing here looks at
        patch("immich_memories.titles.map_animation.subprocess.Popen", return_value=pipe),
        # WHY: the stderr reader thread needs a real pipe
        patch("immich_memories.titles.map_animation.StderrDrain"),
        # WHY: notes how much of the way each frame asks for; test_map_way.py draws it
        patch.object(MapWay, "draw", lambda _self, _f, _to, share, **_: shares.append(share)),
    ):
        create_map_fly_video(
            (48.86, 2.35), [(45.90, 6.13)], "FOUR DAYS", tmp_path / "way.mp4", _W, _H,
            duration=9.0, fps=30.0, way=way, opening=TripOpening((0,), 9.0, 4.0, 2.0),
        )  # fmt: skip

    growing = [share for share in shares if 0 < share < 0.999]
    assert shares[0] <= 0 and shares[-1] == pytest.approx(1.0)
    assert min(growing) < 0.05
    # Four seconds of travelling, and never much of the way at once.
    assert len(growing) > 100
    assert max(np.diff(growing)) < 0.02


def test_views_drawn_side_by_side_are_the_frames_of_one_after_another(tmp_path, monkeypatch):
    from immich_memories.titles import map_animation

    on_paper = map_animation.on_paper
    turn = itertools.count()

    def slower_every_second_time(*args):
        # WHY: later views are done before earlier ones, as on a busy machine.
        time.sleep(0.004 * (next(turn) % 2))
        return on_paper(*args)

    def frames(at_once: int) -> list[bytes]:
        monkeypatch.setattr(map_animation, "map_views_at_once", lambda *_a, **_k: at_once)
        return _render_card(tmp_path, (48.86, 2.35), (45.76, 4.84), 5.0)

    alone = frames(1)
    monkeypatch.setattr(map_animation, "on_paper", slower_every_second_time)
    assert len(set(alone)) > 10
    assert frames(3) == alone


def test_the_tiles_of_a_flight_are_read_by_one_thread_and_few_views_are_open(tmp_path, monkeypatch):
    from immich_memories.titles import map_animation

    readers, opened, printed = set(), [], []
    on_paper = map_animation.on_paper

    def camera(*args):
        readers.add(threading.get_ident())
        opened.append(len(opened) - len(printed))
        return _camera_colour(*args)

    def paper(*args):
        done = on_paper(*args)
        printed.append(1)
        return done

    monkeypatch.setattr(map_animation, "map_views_at_once", lambda *_a, **_k: 2)
    monkeypatch.setattr(map_animation, "on_paper", paper)
    _render_card(tmp_path, (48.86, 2.35), (45.76, 4.84), 5.0, camera)

    assert readers == {threading.get_ident()}
    assert max(opened) <= 2
