"""Synthetic HEIC photos with an auxiliary gain map or depth image.

A phone's own photos aren't ours to ship. This has what one is read by: the auxiliary picture that
Apple calls `hdrgainmap`, and the two numbers in the maker note that say how bright it may get.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image

from tests.ultra_hdr_photo import _p3_profile

_GAIN_MAP = b"urn:com:apple:photo:2020:aux:hdrgainmap"
# HDRHeadroom 1.01 and HDRGain 0.00608: by Apple's formula nearly six times the light of white.
# https://developer.apple.com/documentation/appkit/applying-apple-hdr-effect-to-your-photos
HEADROOM = 2 ** (3 - 70 * 0.00608)


def iphone_photo(path: Path, picture: Image.Image, gain_map: Image.Image) -> Path:
    """Save the picture, whose values are Display P3, with its gain map of one channel."""
    # WHY: the app only decodes; the dev-only pillow-heif encodes the test pictures.
    pillow_heif = pytest.importorskip("pillow_heif")
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif.get_ifd(0x8769)[0x927C] = _maker_note()
    file = pillow_heif.from_pillow(picture)
    file.info["icc_profile"], file.info["icc_profile_type"] = _p3_profile(), "prof"
    file.add_from_pillow(gain_map.convert("L"))
    file.save(path, quality=95, chroma=444, exif=exif.tobytes())
    path.write_bytes(_with_an_auxiliary_picture(path.read_bytes(), _GAIN_MAP))
    return path


def depth_photo(
    path: Path,
    picture: Image.Image,
    depth: Image.Image,
    *,
    representation: int | None = 0,
    orientation: int = 1,
    orient_depth: bool = False,
) -> Path:
    """Save a HEIC with a depth image, by default inverse Z (near is white)."""
    pillow_heif = pytest.importorskip("pillow_heif")
    exif = Image.Exif()
    exif[274] = orientation
    file = pillow_heif.from_pillow(picture)
    item = file.add_from_pillow(depth)
    if orient_depth:
        item.info["exif"] = exif.tobytes()
    file.save(path, quality=-1, chroma=444, exif=exif.tobytes() if orientation != 1 else None)

    subtype = b""
    if representation is not None:
        # HEVC depth_representation_info: no range fields, then the Exp-Golomb
        # code for inverse Z, disparity or Z, followed by the alignment bit.
        payload = {0: 0b1100, 1: 0b0101, 2: 0b0111}[representation]
        nal = bytes([0x4E, 1, 177, 1, payload, 0x80])  # prefix SEI, one payload byte
        subtype = struct.pack(">II", 4 + len(nal), len(nal)) + nal
    path.write_bytes(
        _with_an_auxiliary_picture(path.read_bytes(), b"urn:mpeg:hevc:2015:auxid:2", subtype)
    )
    return path


def _maker_note() -> bytes:
    header = b"Apple iOS\x00\x00\x01MM" + struct.pack(">H", 2)
    entries = struct.pack(">HHII", 0x0021, 10, 1, 44) + struct.pack(">HHII", 0x0030, 10, 1, 52)
    # No further list of entries, then the two values.
    return header + entries + bytes(4) + struct.pack(">iiii", 101, 100, 608, 100000)


def _boxes(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    """The name and content of each box in a row of them."""
    at = 0
    while at < len(data):
        size, name = struct.unpack_from(">I4s", data, at)
        yield name, data[at + 8 : at + size]
        at += size


def _box(name: bytes, content: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(content), name) + content


def _with_an_auxiliary_picture(file: bytes, auxiliary_type: bytes, subtype: bytes = b"") -> bytes:
    """Make the second picture of a HEIF file an auxiliary of the first.

    pillow-heif has no way to say so: it takes a property that names the kind of picture (`auxC`)
    and a reference from the one to the other (`auxl`), as ISO 23008-12 has them.
    """
    parts = dict(_boxes(file))
    head, meta = parts[b"meta"][:4], dict(_boxes(parts[b"meta"][4:]))
    [first] = struct.unpack(">H", meta[b"pitm"][4:])
    items = [struct.unpack_from(">H2x4s", item, 4) for _name, item in _boxes(meta[b"iinf"][6:])]
    [second] = [number for number, kind in items if kind == b"hvc1" and number != first]

    properties = dict(_boxes(meta[b"iprp"]))
    kinds = properties[b"ipco"] + _box(b"auxC", bytes(4) + auxiliary_type + b"\0" + subtype)
    names = _naming(properties[b"ipma"], second, len(list(_boxes(kinds))))
    meta[b"iprp"] = _box(b"ipco", kinds) + _box(b"ipma", names)
    references = meta.get(b"iref", bytes(4))
    meta[b"iref"] = references + _box(b"auxl", struct.pack(">HHH", second, 1, first))

    longer = 4 + sum(8 + len(content) for content in meta.values()) - len(parts[b"meta"])
    meta[b"iloc"] = _moved(meta[b"iloc"], longer)
    parts[b"meta"] = head + b"".join(_box(name, content) for name, content in meta.items())
    return b"".join(_box(name, content) for name, content in parts.items())


def _naming(ipma: bytes, item: int, number: int) -> bytes:
    """The list of which item has which properties, with one more for this item."""
    at, named = 8, ipma[:8]
    while at < len(ipma):
        found, count = struct.unpack_from(">HB", ipma, at)
        own = ipma[at + 3 : at + 3 + count]
        at += 3 + count
        own += bytes([0x80 | number]) if found == item else b""
        named += struct.pack(">HB", found, len(own)) + own
    return named


def _moved(iloc: bytes, by: int) -> bytes:
    """The list of where each item's bytes are, all of them this much further on."""
    # As libheif writes it: an item's places are counted from a base of its own.
    assert iloc[:6] == b"\0\0\0\0\x44\x40", iloc[:8]
    moved, at = bytearray(iloc), 8
    for _item in range(struct.unpack_from(">H", iloc, 6)[0]):
        base, extents = struct.unpack_from(">IH", iloc, at + 4)
        struct.pack_into(">I", moved, at + 4, base + by)
        at += 10 + 8 * extents
    return bytes(moved)
