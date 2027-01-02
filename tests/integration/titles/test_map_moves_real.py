"""A location card through real FFmpeg: it flies, then holds still on the named place.

The tile server is the only fake: every tile is a flat dark colour picked from its
address, so the camera's position is visible in the frames and nothing leaves
the machine.

Run: make test-integration-titles
"""

from __future__ import annotations

import io
import zlib

import httpx
import numpy as np
import pytest
from PIL import Image

from immich_memories.config.models.network import MAP_TILE_HOST
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.titles import map_tiles
from immich_memories.titles.map_animation import create_map_move_video
from tests.integration.titles.conftest import extract_frame_rgb, ffprobe_stream

pytestmark = [pytest.mark.integration]

_W, _H, _FPS = 320, 180, 10.0


def _tile(url: str) -> bytes:
    shade = zlib.crc32(url.encode())
    image = Image.new("RGB", (256, 256), (shade & 0x7F, (shade >> 8) & 0x7F, (shade >> 16) & 0x7F))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def satellite_tiles(monkeypatch):
    requests = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.host))
        return httpx.Response(200, content=_tile(str(request.url)))

    # Consecutive cards share the tiles of the last view. Separate tests must not.
    map_tiles.tile_cache.clear()
    try:
        # WHY: replace the tile host for both frame draws and look-ahead downloads.
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            monkeypatch.setattr(map_tiles, "_tile_client", client)
            yield
    finally:
        map_tiles.tile_cache.clear()
    # The renderer can fall back to grey when a request fails in a worker thread.
    assert set(requests) == {("GET", MAP_TILE_HOST)}


def test_a_card_moves_then_holds_two_still_seconds_with_its_name(tmp_path) -> None:
    timing = MapMoveTiming()
    seconds = timing.seconds_between((48.86, 2.35), (45.76, 4.84))
    out = create_map_move_video(
        (48.86, 2.35), (45.76, 4.84), "Rivertown", tmp_path / "card.mp4", seconds, _W, _H, _FPS
    )

    duration = float(ffprobe_stream(out)["duration"])
    total = round(seconds * _FPS)
    first, moving = (extract_frame_rgb(out, i, _W, _H) for i in (0, total // 3))
    hold = [extract_frame_rgb(out, i, _W, _H) for i in (total - 20, total - 10, total - 1)]

    assert 6.0 <= duration <= 8.1
    assert np.abs(first.astype(int) - moving.astype(int)).mean() > 5
    for frame in hold[1:]:
        assert np.abs(frame.astype(int) - hold[0].astype(int)).mean() < 1.0
    # The name sits in the lower third during the hold: dark letters in a rim of paper.
    label_rows = hold[0][int(_H * 0.62) : int(_H * 0.82)]
    assert label_rows.max() > 200
    assert label_rows.max(axis=2).min() < 110


def test_an_opening_has_exact_frames_silent_audio_and_an_arrival_hold(tmp_path):
    import subprocess

    from immich_memories.titles.map_animation import create_map_fly_video

    duration = 6.0
    out = create_map_fly_video(
        (50.85, 4.35),
        [(48.86, 2.35), (48.39, -4.49)],
        "A WEEK AWAY",
        tmp_path / "intro.mp4",
        _W,
        _H,
        duration,
        _FPS,
        destination_names=["Paris", "Brest"],
    )
    video = ffprobe_stream(out)
    assert int(video["nb_frames"]) == 60
    assert float(video["duration"]) == pytest.approx(duration)
    first, overview, arrival = (extract_frame_rgb(out, i, _W, _H) for i in [0, 25, 40])
    assert np.abs(first.astype(int) - overview.astype(int)).mean() > 5
    assert np.abs(overview.astype(int) - arrival.astype(int)).mean() > 5
    for i in [45, 55, 59]:
        frame = extract_frame_rgb(out, i, _W, _H)
        assert np.abs(frame.astype(int) - arrival.astype(int)).mean() < 1.0
    assert arrival[int(_H * 0.65) : int(_H * 0.85)].max() > 200
    audio = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(out),
            "-map",
            "0:a:0",
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-",
        ]
    )
    assert len(audio) > 0
    assert np.abs(np.frombuffer(audio, dtype="float32")).max() < 1e-6


def test_a_card_preserves_an_explicit_hdr_plan_in_portrait(tmp_path):
    from dataclasses import replace

    from immich_memories.processing.encoding_plan import HdrTransfer, OutputCodec
    from immich_memories.titles.encoding import standalone_title_encoding_plan

    plan = replace(
        standalone_title_encoding_plan(),
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "20"),
        target_transfer=HdrTransfer.PQ,
        pixel_format="yuv420p10le",
    )
    out = create_map_move_video(
        (50.85, 4.35),
        (50.86, 4.36),
        "Newtown",
        tmp_path / "hdr-card.mp4",
        6,
        180,
        320,
        10,
        encoding_plan=plan,
    )
    stream = ffprobe_stream(out)
    assert stream["codec_name"] == "hevc"
    assert stream["pix_fmt"] == "yuv420p10le"
    assert stream["color_transfer"] == "smpte2084"
    assert stream["color_primaries"] == "bt2020"
    assert (stream["width"], stream["height"], int(stream["nb_frames"])) == (180, 320, 60)
    import subprocess

    from immich_memories.processing.hdr_utilities import get_hdr_conversion_filter

    # PQ samples are not SDR brightness values; review them through the production conversion.
    conversion = get_hdr_conversion_filter("pq", "sdr", source_primaries="bt2020", required=True)
    pixels = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(out),
            "-vf",
            f"select=eq(n\\,59),{conversion.removeprefix(',')},format=rgb24",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    frame = np.frombuffer(pixels, dtype="uint8").reshape(320, 180, 3)
    assert frame.max() > 150
    assert frame.mean() > 5


@pytest.mark.parametrize("blocked", ["refused", "forbidden"])
def test_every_trip_map_is_drawn_where_only_the_ground_hosts_are_blocked(
    tmp_path, monkeypatch, blocked
):
    """Somebody whose firewall lets the satellite pictures through and nothing new keeps the maps."""
    from immich_memories.route_map.sources import GroundStore
    from immich_memories.titles import map_relief
    from immich_memories.titles.map_animation import create_map_fly_video
    from immich_memories.titles.map_still import still_map

    asked = []

    def firewall(request):
        asked.append(request.url.host)
        if blocked == "refused":
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(403)

    # WHY: simulate a firewall blocking the two ground hosts on S3.
    client = httpx.Client(transport=httpx.MockTransport(firewall))
    monkeypatch.setattr(map_relief, "GroundStore", lambda at: GroundStore(at, client=client))
    here, there = (48.86, 2.35), (45.76, 4.84)

    def maps(ground, name):
        flight, move = tmp_path / f"{name}-flight.mp4", tmp_path / f"{name}-move.mp4"
        create_map_fly_video(here, [there], "AWAY", flight, _W, _H, 6.0, _FPS, ground=ground)
        create_map_move_video(here, there, "Rivertown", move, 6.0, _W, _H, _FPS, ground=ground)
        still = still_map([here, there], ["Rivertown", "Hilltown"], (_W, _H), ground)
        return [*(extract_frame_rgb(film, 59, _W, _H) for film in (flight, move)), still.land]

    drawn = maps(tmp_path / "ground", "blocked")

    assert asked
    for picture, plain in zip(drawn, maps(None, "plain"), strict=True):
        assert picture.std() > 5
        assert np.abs(picture.astype(int) - plain.astype(int)).mean() < 1.0
