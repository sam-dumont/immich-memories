"""Finished HDR films, and what is measured in one: its format, and the colour of a picture.

Everything that measures takes any film file, and reads it in the film's own codes on a scale of
10 bits, before a player or a conversion has touched them. `film_format` says what the file calls
itself. `colour_of` is the colour a frame has in its middle, `share_of` how much of a frame has a
colour, and `frames_of` the frames of a stretch.

`hdr_library` serves each still as one flat colour, every other one saved with an HDR gain map, so
that two neighbours are one of each. There are few colours: a film shows each kind of picture
somewhere on a screen of its own, and `plain_colours` reads there what it has to look like in a
wall, a join or anything else that draws it. `with_video` makes all its videos HLG ones.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tests.e2e.fake_immich import _LIVE_ENCODE, FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import HELD_PICTURES, Picture
from tests.integration.features.film_slice import _STILLS, FilmSlice
from tests.integration.features.real_editor import SERVED, library_with_held

# A film of these is H.265 and keeps the HDR of what it is made of.
HDR_OUTPUT = {
    "IMMICH_MEMORIES_OUTPUT__CODEC": "h265",
    "IMMICH_MEMORIES_OUTPUT__HDR_MODE": "auto",
}
PQ, HLG, STANDARD = "smpte2084", "arib-std-b67", "bt709"

# Far enough apart to be told from each other in every kind of film, with a gain map or without.
# The last two are a dark photo and a bright one.
_COLOURS = [(150, 60, 50), (60, 130, 70), (60, 80, 160), (170, 150, 60), (120, 120, 120)]
_COLOURS += [(34, 26, 40), (226, 220, 200)]
# What a still is: its colour, and whether it has a gain map. Seven and two have no common factor,
# so all kinds occur.
KIND = {picture.asset_id: (n % len(_COLOURS), n % 2 == 1) for n, picture in enumerate(_STILLS)}
BRIGHT = len(_COLOURS) - 1
# The still behind the first colour shape is the dark one, and the bands round it are made of it.
KIND["cast-0707-pat-in-his-reading-glasses"] = (5, False)
# The group of large and small ones stands in the last week. No film without effects shows a red
# still, so one of the group's is blue instead, with a gain map in both kinds of film.
KIND["north-0727-0677"] = (2, True)

# A film takes the HDR most of its shots have, and a photo with a gain map counts for PQ. So for an
# HLG film only the blue ones have one: fewer in the cut than it has videos.
HLG_KIND = {asset_id: (n, gain_map and n == 2) for asset_id, (n, gain_map) in KIND.items()}
# One picture an upright carousel shows, and one a wide one does; no shot of the cut has them.
HLG_KIND["forest-0706-tervuren-02"] = (2, True)
HLG_KIND["cast-0707-pat-with-a-grandchild-on-his"] = (2, True)
# And one each of an upright cloud and of the quick stills.
HLG_KIND["home-0709-atomium-01"] = (2, True)
HLG_KIND["north-0728-0824"] = (2, True)
# The two pictures of the park stand in for one that fits in no place. So one of them is green and
# one grey, and nothing else in their group is: the one below was grey too.
HLG_KIND["home-0707-park-4"] = (1, False)
HLG_KIND["cast-0707-kit-and-the-neighbours-rabbi"] = (5, False)
# And one of the group in a film that fades.
HLG_KIND["north-0716-0148"] = (2, True)

Colour = tuple[int, int, int]
_SMALL = 96
# The upright films of these tests, width and height.
_WHOLE = (720, 1280)


@contextmanager
def hdr_library(
    root: Path,
    library: FakeImmichServer,
    *,
    with_video: bool = False,
    flat_video: bool = False,
    sunny: Colour | None = None,
    clip: Path | None = None,
    more: tuple[Picture, ...] = (),
) -> Iterator[FakeImmichServer]:
    """A fake Immich of the test's own with the stills described above. With `clip` every one is a
    Live Photo that has this one. `sunny` replaces the bright sample with a sunlit
    photo with a gain map. `more` are pictures it has besides."""
    folder = root / "originals"
    folder.mkdir(parents=True)
    originals = {}
    for picture in _STILLS:
        path = originals[picture.asset_id] = folder / f"{picture.asset_id}.jpg"
        size = (900, 1200) if picture.height > picture.width else (1200, 900)
        kind, gain_map = (HLG_KIND if with_video else KIND)[picture.asset_id]
        colour = _COLOURS[kind]
        if sunny and kind == BRIGHT:
            colour, gain_map = sunny, True
        Image.new("RGB", size, colour).save(path, quality=95)
        if gain_map:
            _add_gain_map(path)
    if with_video:
        video = folder / "hlg.mp4"
        if flat_video:
            # The ending can borrow a frame from near the end of a clip. Its colour
            # must match the midpoint that the fade test takes as the reference.
            flat_hlg_video(video, 500, 500)
        else:
            hlg_video(video)
        originals |= {key: video for key, picture in SERVED.items() if picture.is_video}
    plays = {p.asset_id: clip for p in _STILLS if clip and not p.live_video_id}
    held = (*HELD_PICTURES, *more)
    with (
        library_with_held(root / "immich", library, held, plays=plays) as server,
        server.serving(originals),
    ):
        yield server


def hlg_video(path: Path, transfer: str = HLG) -> None:
    """Twenty seconds as a phone records them in HLG, or in PQ: 10 bits, BT.2020, and something moving."""
    record_hdr(path, "testsrc2=size=640x360:rate=30:duration=20", transfer)


def live_clip(path: Path, transfer: str) -> None:
    """The three seconds of a Live Photo in this kind of colour. It is grey, which no still of these
    films is, and its halves move apart, which no camera does."""
    apart = "120*T*(2*lt(Y,H/2)-1)"
    grey = f"128+90*sin((X+{apart})/14)*sin(Y/11)"
    source = f"nullsrc=size=640x360:rate=30:duration=3,geq=lum='{grey}':cb=128:cr=128"
    if transfer != STANDARD:
        record_hdr(path, source, transfer)
        return
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    command += ["-f", "lavfi", "-i", "anoisesrc=color=pink:seed=7:amplitude=0.05"]
    subprocess.run([*command, *_LIVE_ENCODE, "-shortest", str(path)], check=True)


def flat_hlg_video(path: Path, left: int, right: int) -> None:
    """Twenty seconds of an HLG video that is two greys, each half one luma code of 1024."""
    grey = f"geq=lum='if(lt(X,W/2),{left},{right})':cb=512:cr=512"
    source = "color=black:size=1280x720:rate=30:duration=20,format=yuv420p10le"
    record_hdr(path, f"{source},trim=end_frame=1,{grey},loop=-1:1,trim=duration=20")


def flat_pq_video(path: Path, patches: tuple[Colour, Colour, Colour, Colour]) -> None:
    """Twenty seconds of HDR10 that are four colours, in codes of 1024: two above, two below."""

    def plane(channel: int) -> str:
        above, below = (
            f"if(lt(X,W/2),{left[channel]},{right[channel]})"
            for left, right in (patches[:2], patches[2:])
        )
        return f"'if(lt(Y,H/2),{above},{below})'"

    source = "color=black:size=1280x720:rate=30:duration=20,format=yuv420p10le,trim=end_frame=1"
    source += f",geq=lum={plane(0)}:cb={plane(1)}:cr={plane(2)},loop=-1:1,trim=duration=20"
    record_hdr(path, source, PQ)


def record_hdr(path: Path, source: str, transfer: str = HLG) -> None:
    """Record an FFmpeg source as a phone does in this HDR format, with a tone for its sound."""
    marks = f"colorprim=bt2020:transfer={transfer}:colormatrix=bt2020nc:log-level=error"
    if transfer == PQ:
        # What makes PQ HDR10: a P3 mastering screen of 1000 nits, and the brightest pixel.
        marks += ":hdr10=1:max-cll=1000,400:master-display="
        marks += "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
    # A film looks at many frames of its videos: with a key frame twice a second each is near.
    marks += ":keyint=15"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    command += ["-f", "lavfi", "-i", "sine=frequency=300:duration=20", "-vf"]
    command += [f"setparams=color_primaries=bt2020:color_trc={transfer}:colorspace=bt2020nc"]
    command += ["-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-preset", "ultrafast"]
    command += ["-x265-params", marks, "-tag:v", "hvc1", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(command, check=True, capture_output=True)


def film_format(film: Path) -> dict[str, str]:
    """The pixel format and colour marks of a film file."""
    wanted = ("pix_fmt", "color_transfer", "color_primaries", "color_space")
    command = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json"]
    command += ["-show_entries", f"stream={','.join(wanted)}", str(film)]
    found = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    stream = json.loads(found)["streams"][0]
    return {name: str(stream.get(name, "")) for name in wanted}


class WrongKindOfFilm(Exception):
    """A film of another kind than the case is about: what is measured in it says nothing.

    It isn't an AssertionError, so a case that is expected to fail doesn't hide it.
    """


def assert_hdr(film: Path, transfer: str) -> None:
    """The film is 10-bit and says which HDR it is, in every mark a player reads."""
    primaries, matrix = "bt2020", "bt2020nc"
    _assert_format(film, ("yuv420p10le", transfer, primaries, matrix))


def assert_standard(film: Path) -> None:
    _assert_format(film, ("yuv420p", STANDARD, STANDARD, STANDARD))


def _assert_format(film: Path, wanted: tuple[str, ...]) -> None:
    found = tuple(film_format(film).values())
    if found != wanted:
        raise WrongKindOfFilm(f"{film.name} is {found}, not {wanted}")


def frames_of(
    film: Path,
    start: float = 0.0,
    seconds: float | None = None,
    rate: int | None = None,
    size: tuple[int, int] = (_SMALL, _SMALL),
) -> np.ndarray:
    """The frames of a stretch of a film, every one or `rate` a second: frames, rows, columns, and
    the codes of Y, Cb and Cr.

    Pixels are picked, not averaged: between two pictures an average is a third colour.
    """
    command = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(film)]
    command += ["-t", f"{seconds:.3f}"] if seconds is not None else []
    width, height = size
    picked = f"scale={width}:{height}:flags=neighbor" + (f",fps={rate}" if rate else "")
    command += ["-vf", picked, "-fps_mode", "passthrough"]
    command += ["-pix_fmt", "yuv444p10le", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    planes = np.frombuffer(raw, "<u2").reshape(-1, 3, height, width)
    return planes.transpose(0, 2, 3, 1).astype(np.int32)


def frame_at(film: Path, second: float) -> np.ndarray:
    """The frame of a film at one of its seconds."""
    return frames_of(film, second, 0.2)[0]


def whole_frame_at(film: Path, second: float) -> np.ndarray:
    """The same, of an upright film, in its own size."""
    return frames_of(film, second, 0.2, size=_WHOLE)[0]


def colour_of(frame: np.ndarray) -> Colour:
    """The colour in the middle of a frame."""
    third = _SMALL // 3
    middle = frame[third:-third, third:-third].reshape(-1, 3)
    y, cb, cr = (round(float(code)) for code in np.median(middle, axis=0))
    return y, cb, cr


def share_of(frame: np.ndarray, colour: Colour, within: int) -> float:
    """How much of a frame has this colour, to this many of the 1024 codes in each channel."""
    return float((np.abs(frame - np.array(colour)).max(axis=-1) <= within).mean())


def light_of(codes: np.ndarray, transfer: str) -> np.ndarray:
    """The light a screen shows for these codes, 1 being the white of titles and paper: 203 nits
    in an HDR film (ITU-R BT.2408). A standard one goes through a gamma of 2.4 (BT.1886)."""
    luma = (codes[..., 0] - 64) / 876
    blue, red = ((codes[..., n] - 512) / 896 for n in (1, 2))
    red_share, blue_share = (0.2126, 0.0722) if transfer == STANDARD else (0.2627, 0.0593)
    r, b = luma + 2 * (1 - red_share) * red, luma + 2 * (1 - blue_share) * blue
    g = (luma - red_share * r - blue_share * b) / (1 - red_share - blue_share)
    shares = np.array([red_share, 1 - red_share - blue_share, blue_share])
    rgb = np.clip(np.stack([r, g, b], axis=-1), 0, 1)
    if transfer == STANDARD:
        return (rgb**2.4) @ shares
    if transfer == HLG:
        a, c = 0.17883277, 0.55991073
        scene = np.where(rgb <= 0.5, rgb**2 / 3, (np.exp((rgb - c) / a) + 0.28466892) / 12)
        return 1000 / 203 * (scene @ shares) ** 1.2
    power = rgb ** (32 / 2523)
    lifted = np.maximum(power - 3424 / 4096, 0) / (2413 / 128 - 2392 / 128 * power)
    return 10_000 / 203 * (lifted ** (16384 / 2610)) @ shares


def lightness(light: float) -> float:
    """How light it looks beside that white, from 0 to 100: the L of CIELAB."""
    return 116 * light ** (1 / 3) - 16 if light > 0.0089 else 903.3 * light


def behind_an_inset(film: Path, second: float, transfer: str) -> float:
    """How much of its light the picture behind an inset keeps while the small one stands on it.

    `second` is its cut. The small one comes in at most 1.5 seconds before it, so the first frame
    here is without it.
    """
    frames = frames_of(film, second - 1.6, 2.6)
    # The shadow of the small picture reaches some corners, so the lightest of them counts.
    edge = _SMALL // 12
    rows, columns = (slice(0, edge), slice(-edge, None)), (slice(0, edge), slice(-edge, None))
    corners = np.stack(
        [np.median(frames[:, row, column], axis=(1, 2)) for row in rows for column in columns]
    )
    light = light_of(corners, transfer)
    left = (light / light[:, :1]).max(axis=0)
    # Dimmed it keeps its hue, a little paler. After the cut it is another picture.
    hues = corners[..., 1:] - 512
    strength = np.maximum((hues[:, :1] ** 2).sum(-1), 1)
    paler = np.clip((hues * hues[:, :1]).sum(-1) / strength, 0.7, 1)
    same = np.abs(hues - paler[..., None] * hues[:, :1]).max(axis=(0, 2)) <= 8
    return float(left[same].min())


def hue_of(colour: np.ndarray | Colour) -> float:
    """The direction a colour leans in, in degrees round grey."""
    _y, cb, cr = colour
    return float(np.degrees(np.arctan2(cr - 512, cb - 512)))


def round_a_shape(film: Path, second: float, transfer: str) -> float | None:
    """The lightness of the bands round a colour shape that cuts here, or None where they look like
    a picture. It is over within the second after its cut; the next join may begin soon after."""
    beside = [frame_at(film, second - 0.6), frame_at(film, second + 1.1)]
    bands = []
    for frame in frames_of(film, second - 0.3, 1.4):
        neither = np.min([np.abs(frame - one).max(axis=-1) for one in beside], axis=0) > 16
        if neither.mean() >= 0.1:
            bands.append(light_of(np.median(frame[neither], axis=0), transfer))
    return lightness(float(np.median(bands))) if bands else None


def ground_of(frame: np.ndarray) -> np.ndarray:
    """The colour of what a group stands on, in a frame of the film's own size.

    It goes by shape, so it needs to know none of the pictures: each of those is a whole area with
    straight edges, however many have its colour. The ground lies between them, full of holes.
    """
    seen = frame[::4, ::4]
    colours, counts = np.unique(seen.reshape(-1, 3), axis=0, return_counts=True)
    for colour in colours[np.argsort(-counts)]:
        if _wholeness(np.abs(seen - colour).max(axis=-1) <= 8) < _WHOLE_AREA:
            return colour
    raise AssertionError("this frame shows nothing between its pictures")


# How much of the outline round it a picture fills at least. A tilted one with round corners fills
# 0.98 of it, one that others lie on 0.92; the ground of a group at most half.
_WHOLE_AREA = 0.75


def _wholeness(colour: np.ndarray) -> float:
    """How much of the outlines round its areas a colour fills, small specks left out."""
    # Two pictures side by side stay two.
    apart = cv2.morphologyEx(colour.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, areas = cv2.connectedComponents(apart, connectivity=4)
    filled = outlined = 0
    for number in range(1, count):
        area = (areas == number).astype(np.uint8)
        if area.sum() >= area.size / 500:
            outline = cv2.convexHull(cv2.findNonZero(area))
            filled += int(area.sum())
            outlined += int(cv2.fillConvexPoly(np.zeros_like(area), outline, 1).sum())
    return filled / outlined if outlined else 1.0


def ground_and_shadow(
    film: Path, still_open: float, settled: float, transfer: str
) -> tuple[float, float]:
    """The lightness of what a group stands on, and what the shadows on it leave of that light
    where they are deep: a few steps from a picture, out of reach of its soft edge.

    The ground is read while the last pictures are still to come: between settled ones only narrow
    gaps may be left, all in the shadow. It looks at the whole frame: in a small one a shadow is as
    narrow as the edge beside it.
    """
    ground = ground_of(whole_frame_at(film, still_open))
    frame = whole_frame_at(film, settled)
    # A shadow has the colour of the ground, with less light; the edge of a picture hasn't.
    shaded = np.abs(frame - ground)[..., 1:].max(axis=-1) <= 24
    shaded &= frame[..., 0] <= ground[0] + 3
    for picture in _pictures_in(frame[::4, ::4]):
        if np.abs(picture - ground).max() > 12:
            shown = (np.abs(frame - picture).max(axis=-1) <= 8).astype(np.uint8)
            # Only as a whole area: a shadow has a few of these codes too.
            shown = cv2.morphologyEx(shown, cv2.MORPH_OPEN, np.ones((25, 25), np.uint8))
            shaded &= cv2.dilate(shown, np.ones((13, 13), np.uint8)) == 0
    light = light_of(ground, transfer)
    left = light_of(frame[shaded], transfer) / light
    return lightness(float(light)), float(np.percentile(left, 2))


def _pictures_in(frame: np.ndarray) -> Iterator[np.ndarray]:
    """The colours that each cover a fiftieth of a frame or more: its plain pictures."""
    rows = frame.reshape(-1, 3)
    steps, counts = np.unique(rows // 4, axis=0, return_counts=True)
    left = np.ones(len(rows), bool)
    for step in steps[np.argsort(-counts)][:400]:
        colour = step * 4 + 2
        near = left & (np.abs(rows - colour).max(axis=-1) <= 5)
        if near.mean() >= 0.02:
            left &= ~near
            yield colour


def soft_ground(picture: Colour, transfer: str) -> float:
    """How light the soft background made of a picture is in a standard film: a dark picture is
    lifted and a bright one calmed (`_lifted` in `group_frames` and `join_canvas`)."""
    return min(76.0, max(57.0, lightness(float(light_of(np.array(picture), transfer)))))


def plain_colours(
    made: FilmSlice, kind_of: Mapping[str, tuple[int, bool]] = KIND
) -> dict[tuple[int, bool], Colour]:
    """What each kind of still looks like in a film without effects.

    The render puts two photos on one screen where that suits them, so a shot's place in the cut
    doesn't say where its colour is on screen. The order does: a kind the cut has for the first
    time is the next colour the film has not shown yet.
    """
    stills = [row["asset_id"] for row in made.cut["carriers"] if row["asset_id"] in kind_of]
    kinds = list(dict.fromkeys(kind_of[asset_id] for asset_id in stills))
    colours = _flat_colours(made.film)
    assert len(colours) == len(kinds), (kinds, colours)
    return dict(zip(kinds, colours, strict=True))


def _flat_colours(film: Path) -> list[Colour]:
    """The colours that stand still over a third of the screen, in the order they come in."""
    found: list[Colour] = []
    # Three frames a second, without what lies under the title and the fade at the end.
    frames = frames_of(film, rate=3)[10:-6]
    for frame, soon in pairwise(frames):
        for colour in _large(frame):
            known = any(np.abs(np.subtract(colour, one)).max() <= 12 for one in found)
            if not known and share_of(soon, colour, 4) >= 0.3:
                found.append(colour)
    return found


def _large(frame: np.ndarray) -> list[Colour]:
    """The colours of the one or two pictures that each cover a third of the screen or nearly, from
    the top left. A wide photo on its own has a soft background above and below it, which is none."""
    left, found = frame.reshape(-1, 3), []
    enough = 0.3 * len(left)
    for _picture in range(2):
        values, counts = np.unique(left, axis=0, return_counts=True)
        y, cb, cr = (int(code) for code in values[counts.argmax()])
        near = np.abs(left - (y, cb, cr)).max(axis=1) <= 4
        if near.sum() < enough:
            break
        found.append((y, cb, cr))
        left = left[~near]
        if len(left) < enough:
            break
    if len(found) == 2:
        found = [colour for colour in found if not _is_around(frame, colour)]
    return sorted(found, key=lambda colour: _from_the_top_left(frame, colour))


def _is_around(frame: np.ndarray, colour: Colour) -> bool:
    edge = len(frame) // 20
    return min(share_of(part, colour, 4) for part in (frame[:edge], frame[-edge:])) >= 0.5


def _from_the_top_left(frame: np.ndarray, colour: Colour) -> float:
    rows, columns = np.nonzero(np.abs(frame - np.array(colour)).max(axis=-1) <= 4)
    return float(rows.mean() + columns.mean())
