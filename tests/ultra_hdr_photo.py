"""An Ultra HDR JPEG as a phone writes it, and the light its gain map asks for."""

from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms

from immich_memories.photos.ultrahdr import extract_gain_map

# White, a light grey and a mid grey, side by side.
TONES = (255, 225, 128)

# Red, green, blue and white of Display P3 as an ICC profile has them, in XYZ under D50.
_P3 = {
    "rXYZ": (0.51512, 0.2412, -0.00105),
    "gXYZ": (0.29198, 0.69225, 0.04189),
    "bXYZ": (0.1571, 0.06657, 0.78407),
    "wtpt": (0.96419, 1.0, 0.82489),
}
# sRGB's curve, which Display P3 shares: gamma, a, b, c and d.
_CURVE = (2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045)

Fields = dict[str, tuple[float | str, ...]]
_XMP = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0"'
    "{one}>{three}</rdf:Description></rdf:RDF></x:xmpmeta>"
)


def ultra_hdr(
    path: Path,
    gains: tuple[float, ...],
    *,
    tones: tuple[int, ...] = TONES,
    size: tuple[int, int] = (240, 80),
    **fields: tuple[float | str, ...],
) -> Path:
    """Save the tones side by side, all with the same gain from 0 to 1, one for each colour or
    one for all. The photo's XMP says that there is a gain map, and the gain map's holds
    `fields`: one value as an attribute, several as a list."""
    photo = Image.new("RGB", size)
    for number, tone in enumerate(tones):
        left = number * size[0] // len(tones)
        photo.paste((tone,) * 3, (left, 0, size[0], size[1]))
    codes = tuple(round(gain * 255) for gain in gains)
    gain_map = Image.new("RGB" if len(codes) == 3 else "L", (size[0] // 4, size[1] // 4), codes)
    path.write_bytes(_jpeg(photo, {}) + _jpeg(gain_map, fields))
    return path


def _jpeg(picture: Image.Image, fields: Fields) -> bytes:
    one = "".join(f' hdrgm:{name}="{v[0]}"' for name, v in fields.items() if len(v) == 1)
    three = "".join(
        f"<hdrgm:{name}><rdf:Seq>{''.join(f'<rdf:li>{x}</rdf:li>' for x in v)}</rdf:Seq></hdrgm:{name}>"
        for name, v in fields.items()
        if len(v) > 1
    )
    saved = io.BytesIO()
    xmp = _XMP.format(one=one, three=three).encode()
    picture.save(saved, "JPEG", quality=95, subsampling=0, xmp=xmp)
    return saved.getvalue()


def asked_light(
    gains: tuple[float, ...], fields: Fields, tones: tuple[int, ...] = TONES
) -> np.ndarray:
    """The light of each tone in each colour, white being 1, by the format's formula
    (developer.android.com/media/platform/hdr-image-format), where the screen can show it all."""

    def of(name: str, default: float) -> np.ndarray:
        return np.array([float(value) for value in fields.get(name, (default,))])

    recovery = (np.round(np.array(gains) * 255) / 255) ** (1 / of("Gamma", 1))
    boost = of("GainMapMin", 0) * (1 - recovery) + of("GainMapMax", 1) * recovery
    code = np.array(tones)[:, None] / 255
    light = np.where(code <= 0.04045, code / 12.92, ((code + 0.055) / 1.055) ** 2.4)
    hdr = (light + of("OffsetSDR", 1 / 64)) * 2**boost - of("OffsetHDR", 1 / 64)
    return np.broadcast_to(hdr, (len(tones), 3))


def with_one_gain(photo: Path, path: Path, *, p3: bool = False) -> Path:
    """The same Ultra HDR photo with one gain for all three colours, and with `p3` its colours
    written in Display P3, as many phones do. Both are the same picture: only gains of their
    own for red, green and blue would mean another one in other primaries."""
    picture, gain_map = extract_gain_map(photo)
    picture, icc = picture.convert("RGB"), None
    if p3:
        icc = _p3_profile()
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        picture = ImageCms.profileToProfile(picture, ImageCms.createProfile("sRGB"), profile)
    saved, gain = io.BytesIO(), io.BytesIO()
    named = _XMP.format(one="", three="").encode()
    picture.save(saved, "JPEG", quality=98, subsampling=0, icc_profile=icc, xmp=named)
    gain_map.convert("L").save(gain, "JPEG", quality=95, xmp=gain_map.info["xmp"])
    path.write_bytes(saved.getvalue() + gain.getvalue())
    return path


def with_an_index(photo: Path, path: Path, *, short_by: int) -> Path:
    """The same photo with an index of its pictures (MPF), as phones write one. It gives the first
    picture `short_by` bytes too few, as a Pixel's does."""
    data = photo.read_bytes()
    second = data.rindex(b"\xff\xd8\xff")
    # An index of one field, the list of pictures, which starts right after it.
    index = b"MM\x00\x2a" + struct.pack(">IHHHIII", 8, 1, 0xB002, 7, 32, 26, 0)
    length = 2 + 4 + len(index) + 32
    first = second + 2 + length - short_by
    # The second picture's place is counted from the index.
    index += struct.pack(">4I", 0x030000, first, 0, 0)
    index += struct.pack(">4I", 0, len(data) - second, second + 2 + length - 10, 0)
    marker = b"\xff\xe2" + struct.pack(">H", length) + b"MPF\x00" + index
    path.write_bytes(data[:2] + marker + data[2:])
    return path


def _p3_profile() -> bytes:
    """A small Display P3 profile. Pillow can't make one, and a phone's own isn't ours to ship."""

    def fixed(*values: float) -> bytes:
        return struct.pack(f">{len(values)}i", *(round(value * 65536) for value in values))

    text = b"Display P3\x00"
    tags = {name: b"XYZ \0\0\0\0" + fixed(*xyz) for name, xyz in _P3.items()}
    tags["desc"] = b"desc\0\0\0\0" + struct.pack(">I", len(text)) + text + bytes(78)
    tags["cprt"] = b"text\0\0\0\0none\0"
    curve = b"para\0\0\0\0" + struct.pack(">HH", 3, 0) + fixed(*_CURVE)
    tags |= dict.fromkeys(("rTRC", "gTRC", "bTRC"), curve)
    start, table, body = 128 + 4 + 12 * len(tags), b"", b""
    for name, tag in tags.items():
        table += name.encode() + struct.pack(">II", start + len(body), len(tag))
        body += tag + bytes(-len(tag) % 4)
    head = struct.pack(">I4x4s4s4s4s", start + len(body), b"\x04\0\0\0", b"mntr", b"RGB ", b"XYZ ")
    head += bytes(12) + b"acsp" + bytes(28) + fixed(*_P3["wtpt"])
    return head.ljust(128, b"\0") + struct.pack(">I", len(tags)) + table + body
