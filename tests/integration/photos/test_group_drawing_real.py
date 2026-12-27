"""Walls and mosaics drawn from real pictures, in every colour a film can have.

Run: make test-integration-photos
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageOps

from immich_memories.analysis.dynamic.many_pictures import CLOSES, OPENS, SHOWN, SPARE
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.api.models import AssetFace, AssetType
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw
from immich_memories.generate_extra_pictures import PictureFile
from immich_memories.generate_groups import draw_group
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.group_grids import MOSAIC, WALL
from tests.conftest import HDR_SAMPLES, lfs_fixture, make_clip
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

LIBRARY = Path(__file__).resolve().parents[2] / "e2e/fixtures/library"
CANVAS = (360, 640)
SECONDS, FPS = 7.8, 20
NAMES = sorted(path.stem for path in LIBRARY.glob("*.jpg"))[4:58:6]
EXTRA = sorted(path.stem for path in LIBRARY.glob("*.jpg"))[58]


class Scene:
    """A group of the fixture library's pictures, ready to be drawn."""

    def __init__(self, tmp_path: Path, *, canvas=CANVAS, hdr=False, names=NAMES):
        self.names = list(names)
        self.photos = tmp_path / "photos"
        self.photos.mkdir(parents=True)
        self.assets = {}
        clips = []
        for name in names:
            source = LIBRARY / f"{name}.jpg"
            if not source.exists():
                source = lfs_fixture(HDR_SAMPLES / f"{name}.jpg")
            self.path(name).write_bytes(source.read_bytes())
            clip = make_clip(name, file_created_at=datetime(2024, 5, 1, tzinfo=UTC))
            clip.asset.type = AssetType.IMAGE
            clip.asset.original_file_name = "picture.jpg"
            self.assets[name] = clip.asset
            clips.append(clip)
        params = GenerationParams(
            clips=[clips[0]],
            output_path=tmp_path / "film.mp4",
            config=Config(hardware={"enabled": False}, output={"codec": "h265"}),
            photo_fps=FPS,
        )
        plan = standalone_assembly_encoding_plan()
        if hdr:
            plan = replace(plan, target_transfer=HdrTransfer.HLG)
        drawings = tmp_path / ".dynamic"
        drawings.mkdir()
        self.studio = Studio(
            params,
            AssemblySettings(encoding_plan=plan, target_resolution=canvas),
            drawings,
            {n: PictureFile(self.assets[n], self.path(n)) for n in names[1:]},
        )

    def path(self, name: str) -> Path:
        """Where the run keeps a source: under the picture's id and its own suffix."""
        return self.photos / f"{name}.jpg"

    def draw(self, kind=WALL, seed=7, tilt=7.0, spares=0) -> AssemblyClip:
        """The first picture is the film's own; the last `spares` only stand in for others."""
        count, wall = len(self.names), kind == WALL
        come = (1.2, 1.8, 2.4, 3.0) if wall else (0.6, 1.2, 1.8)
        enters = (0.0, *(come[n * len(come) // (count - 1)] for n in range(count - 1)))
        pictures = (
            Picture(self.names[0], options={SHOWN: OPENS if wall else CLOSES}),
            *(
                Picture(
                    name,
                    "extra",
                    taken_at=f"2024-05-01T12:00:{n:02}",
                    options={SPARE: True} if n >= count - spares else {},
                )
                for n, name in enumerate(self.names[1:], 1)
            ),
        )
        look = {"seed": seed, "way": 1} | ({} if wall else {"tilt": tilt})
        unit = Unit(GROUP, pictures, kind, needs=(Need(count, 11, 13),), options=look)
        clips = [AssemblyClip(self.path(self.names[0]), 4.0, asset_id=self.names[0], is_photo=True)]
        leaves = None if wall else 6.0
        return draw_group(UnitToDraw(unit, SECONDS, enters, leaves), clips, self.studio)


def _frames(clip: AssemblyClip) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip.path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(-1, CANVAS[1], CANVAS[0], 3)


def _stream(path: Path) -> tuple[str, str]:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    stream = json.loads(probe.stdout)["streams"][0]
    return stream["color_transfer"], stream["pix_fmt"]


def _filling(name: str) -> np.ndarray:
    """The picture filling the screen from its middle: the fixtures have no faces."""
    picture = ImageOps.exif_transpose(Image.open(LIBRARY / f"{name}.jpg")).convert("RGB")
    return np.asarray(ImageOps.fit(picture, CANVAS, Image.Resampling.LANCZOS)).astype(int)


@pytest.mark.feature("photos.groups")
def test_a_wall_opens_on_the_films_own_photo_and_a_mosaic_ends_on_it(tmp_path):
    for kind, at in ((WALL, 2), (MOSAIC, round(6.05 * FPS))):
        scene = Scene(tmp_path / kind)
        clip = scene.draw(kind)
        frames = _frames(clip)

        assert clip.duration == SECONDS
        assert len(frames) == SECONDS * FPS
        # The caption names that photo: it only shows while the photo is alone.
        starts, ends = clip.caption_shows or (0.0, 0.0)
        assert (starts, ends < 2) == (0, True) if kind == WALL else (starts, ends) == (6, SECONDS)
        shown = [_alike(frames[at], name) for name in scene.names]
        assert shown.index(max(shown)) == 0, kind


def _alike(frame: np.ndarray, name: str) -> float:
    """How much this frame looks like the picture filling the screen, by its shapes: a photo on its
    slow move is not quite where it is on a plain screen."""

    def shapes(pixels: np.ndarray) -> np.ndarray:
        grey = cv2.cvtColor(pixels.astype(np.uint8), cv2.COLOR_RGB2GRAY)
        return cv2.resize(grey, (18, 32), interpolation=cv2.INTER_AREA).astype(float).ravel()

    return float(np.corrcoef(shapes(frame), shapes(_filling(name)))[0, 1])


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_the_photo_moves_all_the_time_it_is_alone_and_is_handed_over_without_a_jump(tmp_path, kind):
    clip = Scene(tmp_path).draw(kind)
    frames = _frames(clip).astype(int)
    first, last = (round(at * FPS) for at in clip.caption_shows or (0.0, 0.0))
    last = min(last, len(frames) - 1)

    tenths = np.linspace(first, last, 11).round().astype(int)
    for a, b in pairwise(tenths):
        assert np.abs(frames[b] - frames[a]).mean() > 0.2
    # The frame of the handover changes no more than the busiest one around it.
    changes = [np.abs(b - a).mean() for a, b in pairwise(frames)]
    at = last if kind == WALL else first
    around = [*changes[at - 5 : at - 1], *changes[at + 2 : at + 6]]
    assert max(changes[at - 1 : at + 2]) <= 1.5 * max(around)


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_the_group_stands_still_to_be_looked_at(tmp_path, kind):
    frames = _frames(Scene(tmp_path).draw(kind)).astype(int)
    moving = [np.abs(b - a).mean() > 0.6 for a, b in zip(frames, frames[1:], strict=False)]
    assert not any(moving[round(3.4 * FPS) : round(5.2 * FPS)])
    assert any(moving[round(1.2 * FPS) : round(3.0 * FPS)])


def test_pictures_of_every_colour_share_an_hdr_group(tmp_path):
    names = ["gain_mapped-photo-tokyo", *NAMES[1:-1], "gain_mapped-photo-phi_falls"]
    clip = Scene(tmp_path, hdr=True, names=names).draw()
    assert _stream(clip.path) == ("arib-std-b67", "yuv420p10le")


def test_an_hdr_picture_joins_an_sdr_group(tmp_path):
    names = ["gain_mapped-photo-tokyo", *NAMES[1:]]
    assert _stream(Scene(tmp_path, names=names).draw().path) == ("bt709", "yuv420p")


def test_an_extra_picture_that_cannot_be_read_is_named(tmp_path):
    scene = Scene(tmp_path)
    scene.path(scene.names[3]).write_bytes(b"not a picture")
    with pytest.raises(SourceMissing) as missing:
        scene.draw()
    assert missing.value.asset_ids == {scene.names[3]}


def test_a_picture_far_too_small_for_its_place_is_named(tmp_path):
    scene = Scene(tmp_path)
    Image.new("RGB", (40, 30), (90, 90, 90)).save(scene.path(scene.names[2]))
    with pytest.raises(SourceMissing) as missing:
        scene.draw()
    assert missing.value.asset_ids == {scene.names[2]}


def test_a_picture_with_faces_too_far_apart_for_any_place_is_named(tmp_path):
    scene = Scene(tmp_path)
    Image.new("RGB", (3000, 700), (90, 90, 90)).save(scene.path(scene.names[2]))
    scene.assets[scene.names[2]].faces = [
        AssetFace(
            id=f"face-{x}",
            boundingBoxX1=x,
            boundingBoxY1=200,
            boundingBoxX2=x + 200,
            boundingBoxY2=450,
            imageWidth=3000,
            imageHeight=700,
        )
        for x in (100, 2700)
    ]
    with pytest.raises(SourceMissing) as missing:
        scene.draw()
    assert missing.value.asset_ids == {scene.names[2]}


def test_a_group_without_its_photo_is_not_drawn(tmp_path):
    scene = Scene(tmp_path)
    scene.path(scene.names[0]).unlink()
    with pytest.raises(ValueError, match="not at hand"):
        scene.draw()


def test_a_spare_picture_takes_the_place_of_a_lost_one(tmp_path):
    """Ten pictures, one of them spare: without the fourth, nine still fill the mosaic."""
    whole = Scene(tmp_path / "whole", names=[*NAMES[:3], *NAMES[4:], NAMES[3]])
    lost = Scene(tmp_path / "lost", names=[*NAMES[:3], *NAMES[4:], NAMES[3], EXTRA])
    assert (_frames(whole.draw(MOSAIC)) == _frames(lost.draw(MOSAIC, spares=1))).all()


def test_a_film_that_is_not_upright_has_no_layout_yet(tmp_path):
    with pytest.raises(ValueError, match="upright"):
        Scene(tmp_path, canvas=(640, 360)).draw()


def test_the_same_seed_draws_the_same_film_and_another_one_not(tmp_path):
    first, second, other = (
        _frames(Scene(tmp_path / name).draw(MOSAIC, seed))
        for name, seed in (("a", 7), ("b", 7), ("c", 8))
    )
    assert (first == second).all()
    assert np.abs(first[20].astype(int) - other[20]).mean() > 5
