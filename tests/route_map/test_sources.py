"""The ground from open map data: which tiles are asked for, what is kept, and when it gives up."""

from __future__ import annotations

import hashlib
import re
import struct
import time
import zlib
from itertools import product

import cv2
import httpx
import numpy as np
import pytest

from immich_memories.route_map.plane import Grid, Plane
from immich_memories.route_map.sources import GroundStore, NoGround, heights_and_land
from immich_memories.route_map.tiff import RemoteTiff, UnknownTiff
from immich_memories.titles import map_relief
from immich_memories.titles.map_look import BLUE
from immich_memories.tracks.line import EARTH_RADIUS_M


def tiff(west, north, pixels, *, cell=1 / 128, tile=64, levels=2, order="<", differences=False):
    """A tiled, deflated TIFF of `pixels`, and halves of it, packed as the public files are: the
    index of everything first, then the tiles."""
    index = []
    for number in range(levels):
        picture = pixels[:: 2**number, :: 2**number]
        high, wide, bands = picture.shape
        tiles = []
        for y, x in product(range(0, high, tile), range(0, wide, tile)):
            part = np.zeros((tile, tile, bands), picture.dtype)
            found = picture[y : y + tile, x : x + tile]
            part[: found.shape[0], : found.shape[1]] = found
            if differences:
                part = np.diff(part, axis=1, prepend=np.zeros_like(part[:, :1]))
            tiles.append(zlib.compress(part.astype(part.dtype.newbyteorder(order)).tobytes()))
        tags = {
            256: ("H", [wide]), 257: ("H", [high]), 258: ("H", [8 * picture.itemsize] * bands),
            259: ("H", [8]), 277: ("H", [bands]), 317: ("H", [2 if differences else 1]),
            322: ("H", [tile]), 323: ("H", [tile]), 325: ("I", [len(one) for one in tiles]),
        }  # fmt: skip
        if not number:
            tags |= {33550: ("d", [cell, cell, 0.0]), 33922: ("d", [0, 0, 0, west, north, 0])}
        index.append((tags, tiles))
    # How long the index is doesn't depend on where the tiles are.
    head = _index(index, 0, order)
    return _index(index, len(head), order) + b"".join(one for _, tiles in index for one in tiles)


def _index(index, start, order):
    out = bytearray(struct.pack(order + "2sHI", b"II" if order == "<" else b"MM", 42, 8))
    for number, (tags, tiles) in enumerate(index):
        offsets = []
        for one in tiles:
            offsets.append(start)
            start += len(one)
        rows = sorted((tags | {324: ("I", offsets)}).items())
        room = len(out) + 2 + 12 * len(rows) + 4
        entries, beside = b"", b""
        for tag, (kind, values) in rows:
            raw = struct.pack(f"{order}{len(values)}{kind}", *values)
            if len(raw) > 4:
                at = struct.pack(order + "I", room + len(beside))
                beside, raw = beside + raw, at
            code = {"H": 3, "I": 4, "d": 12}[kind]
            entries += struct.pack(order + "HHI", tag, code, len(values)) + raw.ljust(4, b"\0")
        following = room + len(beside) if number + 1 < len(index) else 0
        out += struct.pack(order + "H", len(rows)) + entries
        out += struct.pack(order + "I", following) + beside
    return bytes(out)


@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize("differences", [True, False])
def test_a_tile_is_read_as_it_was_packed(order, differences):
    pixels = np.random.default_rng(3).integers(0, 5000, (150, 200, 4)).astype(np.uint16)
    raw = tiff(10, 50, pixels, order=order, differences=differences)
    asked = []

    def read(parse, start, size):
        asked.append(size)
        return parse(raw[start : start + size])

    found = RemoteTiff(read)
    assert (found.west, found.north) == (10, 50)
    assert [(level.width, level.height) for level in found.levels] == [(200, 150), (100, 75)]
    assert found.levels[1].cell == pytest.approx(2 / 128)
    np.testing.assert_array_equal(found.tile(0, 1, 1), pixels[64:128, 64:128])
    np.testing.assert_array_equal(found.tile(0, 3, 2)[:22, :8], pixels[128:, 192:])


@pytest.mark.parametrize(
    "raw", [b"", b"II*\0", b"<html>not a picture</html>", b"II*\0\xff\xff\xff\x7f" + bytes(99)]
)
def test_what_is_no_such_file_is_refused(raw):
    with pytest.raises(UnknownTiff):
        RemoteTiff(lambda parse, start, size: parse(raw[start : start + size]))


def test_a_damaged_tile_is_refused():
    raw = bytearray(tiff(0, 0, np.full((64, 64, 1), 7, np.uint8), levels=1))
    raw[-12:] = bytes(12)
    with pytest.raises(UnknownTiff):
        RemoteTiff(lambda parse, start, size: parse(bytes(raw[start : start + size]))).tile(0, 0, 0)


class World:
    """An invented country behind the hosts: a hill, woods in the west, fields in the east."""

    def __init__(self, *, fails=(), slow=0.0, lacks=()):
        self.asked: list[str] = []
        # The same as address, start and size, which is what the store names a kept piece by.
        self.parts: list[tuple[str, int, int | None]] = []
        self._fails, self._slow, self._lacks = fails, slow, lacks
        self._files: dict[str, bytes] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        time.sleep(self._slow)
        if any(part in url for part in self._fails):
            return httpx.Response(503)
        if any(part in url for part in self._lacks):
            return httpx.Response(404)
        if url not in self._files:
            self._files[url] = self._made(url)
        content = self._files[url]
        if "range" not in request.headers:
            self.parts.append((url, 0, None))
            return httpx.Response(200, content=content)
        first, last = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        self.parts.append((url, first, last - first + 1))
        return httpx.Response(206, content=content[first : last + 1])

    @staticmethod
    def _made(url: str) -> bytes:
        if "terrarium" in url:
            high = np.full((256, 256), 32768 + 400, np.int32)
            picture = np.dstack([np.zeros_like(high), high % 256, high // 256]).astype(np.uint8)
            return cv2.imencode(".png", picture)[1].tobytes()
        if "World_Imagery" in url:
            return cv2.imencode(".png", np.full((256, 256, 3), 120, np.uint8))[1].tobytes()
        name = url.split("v200_")[1]
        south, west = (int(name[n : n + d]) * (1 if name[n - 1] in "NE" else -1)
                       for n, d in ((1, 2), (4, 3)))  # fmt: skip
        if name.endswith("Map.tif"):
            land = np.full((384, 384, 1), 10, np.uint8)
            land[:, 192:] = 40
            return tiff(west, south + 3, land, levels=4)
        grey = np.full((128, 128, 4), 900, np.uint16)
        return tiff(west, south + 1, grey, levels=4, differences=True)


def _store(folder, world, **more):
    client = httpx.Client(transport=httpx.MockTransport(world))
    return GroundStore(folder, client=client, **more)


# A wide view of the invented country and a close one, in pixels of the whole world 256 wide.
_MIDDLE = 134.4, 87.2
_VIEWS = [(*_MIDDLE, 1.2), (*_MIDDLE, 0.1)]


@pytest.fixture
def country(tmp_path, monkeypatch):
    """The ground of a trip map, from these hosts."""

    def make(world, *, folder=tmp_path, **more):
        # WHY: the two hosts are other people's; the store is the app's own around them.
        monkeypatch.setattr(map_relief, "GroundStore", lambda where: _store(where, world, **more))
        return map_relief.Relief.under(_VIEWS, 9 / 16, BLUE, folder)

    return make


def test_the_ground_is_what_the_hosts_say(country):
    found = country(World())

    assert found is not None
    assert "ESA WorldCover" in found.credit
    seen = found.seen(_VIEWS[0], (64, 36)).rows(slice(None))
    # Even land, half of it woods and half of it fields, and no water.
    assert seen.light[18] == pytest.approx(1, abs=0.02)
    assert 0.05 < seen.green.min() < 0.2 and seen.green.max() > 0.8
    assert not seen.water.any()


def test_a_film_made_again_asks_for_nothing(country, tmp_path):
    first, again = World(), World()

    assert country(first) is not None and first.asked
    assert country(again) is not None
    assert again.asked == []
    assert not list(tmp_path.glob("*.partial"))


def test_only_whole_tiles_are_asked_for_and_never_a_position(country):
    world = World()
    country(world)

    heights = [url for url in world.asked if "terrarium" in url]
    assert heights and all(re.search(r"/\d+/\d+/\d+\.png$", url) for url in heights)
    land = {url for url in world.asked if "terrarium" not in url}
    assert land and all(re.search(r"_[NS]\d\d[EW]\d{3}_Map\.tif$", url) for url in land)
    assert len(set(world.asked)) < 150


@pytest.mark.parametrize("host", ["terrarium", "_Map.tif"])
def test_a_host_that_does_not_answer_leaves_the_map_without_hills(country, host, caplog):
    assert country(World(fails=(host,))) is None
    assert "without its hills" in caplog.text
    # No address: it would name the area.
    assert "http" not in caplog.text


def test_an_area_without_any_land_file_is_not_painted_as_water(country, caplog):
    assert country(World(lacks=("_Map.tif",))) is None
    assert "without its hills" in caplog.text


class Planet(World):
    """The same hosts, with land west of Greenwich and a deep sea east of it."""

    @staticmethod
    def _made(url: str) -> bytes:
        if "terrarium" not in url:
            return World._made(url)
        zoom, column = (int(part) for part in url.split("/")[-3:-1])
        across = (column + (np.arange(256) + 0.5) / 256) / 2**zoom
        high = 32768 + np.where(across < 0.5, 400, -3000)
        high = np.broadcast_to(high, (256, 256)).astype(np.int32)
        picture = np.dstack([np.zeros_like(high), high % 256, high // 256]).astype(np.uint8)
        return cv2.imencode(".png", picture)[1].tobytes()


def _ground_over(folder, world, degrees):
    """The heights and land of an area this wide around where the invented coast is."""
    plane = Plane(0.5, 0.33, 2 * np.pi * EARTH_RADIUS_M * 0.5)
    half = degrees / 360 * plane.world / 2
    grid = Grid.over((-half, -half, half, half), half / 100)
    with _store(folder, world) as store:
        return heights_and_land(store, plane, grid)


def test_a_map_of_several_countries_has_its_hills_without_hundreds_of_land_files(tmp_path):
    world = Planet()

    heights, land, whole = _ground_over(tmp_path, world, degrees=40)

    assert not whole
    assert not [url for url in world.asked if "_Map.tif" in url]
    assert len(world.asked) < 100
    assert heights[:, 10] == pytest.approx(400)
    # The sea is water and flat, the land isn't.
    assert np.all(land[:, -10] == 80) and np.all(heights[:, -10] == 0)
    assert not np.any(land[:, 10] == 80)


def test_a_map_of_one_area_has_its_woods_too(tmp_path):
    world = Planet()

    _, land, whole = _ground_over(tmp_path, world, degrees=2)

    assert whole
    assert np.any(land == 10)


def test_far_out_at_sea_where_there_is_no_land_file_is_water(tmp_path):
    _, land, whole = _ground_over(tmp_path, Planet(lacks=("E000_Map.tif",)), degrees=2)

    assert whole
    assert np.all(land[:, -10] == 80)


def _spoil(folder, world, host, left):
    """Leave this share of the last piece asked of a host: a tile, its file's index came before."""
    url, start, size = [part for part in world.parts if host in part[0]][-1]
    kept = folder / hashlib.sha256(f"{url}|{start}|{size}".encode()).hexdigest()
    content = kept.read_bytes()
    kept.write_bytes(content[: int(len(content) * left)])
    return kept, content


BROKEN = pytest.mark.parametrize("left", [0.0, 0.5], ids=["empty", "cut off"])
EACH_KIND = pytest.mark.parametrize("host", ["terrarium", "_Map.tif"])


@BROKEN
@EACH_KIND
def test_a_kept_tile_that_cannot_be_read_is_fetched_again(country, tmp_path, host, left):
    first, again = World(), World()
    whole = country(first)
    kept, content = _spoil(tmp_path, first, host, left)

    healed = country(again)

    assert healed is not None and whole is not None
    assert len(again.asked) == 1 and host in again.asked[0]
    assert kept.read_bytes() == content
    assert (healed.copies[0] == whole.copies[0]).all()


@EACH_KIND
def test_a_broken_tile_from_the_host_is_asked_for_once_and_never_kept(country, tmp_path, host):
    """The whole map goes without hills, not with a flat piece where the tile should be."""
    first = World()
    assert country(first) is not None
    kept, _ = _spoil(tmp_path, first, host, 0.5)
    asked = []

    def broken(request):
        asked.append(str(request.url))
        size = 206 if "range" in request.headers else 200
        return httpx.Response(size, content=b"not a tile")

    assert country(broken) is None
    assert len(asked) == 1 and host in asked[0]
    assert not kept.exists()


def test_a_slow_host_holds_the_film_up_only_so_long(country):
    began = time.monotonic()

    assert country(World(slow=0.2), patience=0.5) is None
    assert time.monotonic() - began < 3


def test_the_cache_keeps_to_its_size_the_oldest_going_first(tmp_path):
    def answer(request):
        return httpx.Response(200, content=bytes(1000))

    client = httpx.Client(transport=httpx.MockTransport(answer))
    for number in range(4):
        with GroundStore(tmp_path, client=client, most_bytes=2500) as store:
            store.read(f"https://example.test/{number}", bytes)
        client = httpx.Client(transport=httpx.MockTransport(answer))
        time.sleep(0.02)

    left = list(tmp_path.iterdir())
    assert sum(path.stat().st_size for path in left) <= 2500
    with GroundStore(tmp_path, client=client, most_bytes=2500) as store:
        store.read("https://example.test/3", bytes)
        assert store.fetched_bytes == 0


def test_an_answer_larger_than_asked_for_is_refused(tmp_path):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(206, content=bytes(5000)))
    )
    with GroundStore(tmp_path, client=client) as store, pytest.raises(NoGround):
        store.read("https://example.test/a", bytes, 0, 100)


def test_tiles_are_laid_as_they_come_and_never_all_held(tmp_path):
    started = []
    with _store(tmp_path, World()) as store:
        tiles = store.all(started.append, range(200))
        next(tiles)
        assert len(started) <= 13
        assert len([1 for _ in tiles]) == 199
    assert set(started) == set(range(200))
