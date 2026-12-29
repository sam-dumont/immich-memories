"""The title, a card and the ending, each over the film's pictures and as they were before: what
the effects bench measures of them.

A sample takes the bench's own record of a drawing (its pictures, canvas, colour and folder) and
returns the clip it made. The pictures' blur is part of what a card takes, so it is made here.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Protocol

import numpy as np


class Drawing(Protocol):
    pictures: Mapping[str, Path]
    canvas: tuple[int, int]
    hdr: bool
    hardware: bool
    folder: Path


# What the generator draws, by the sample that measures it. A map isn't changed by the look.
MEASURES = {
    "generate_title_screen": "title",
    "generate_picture_card": "card",
    "generate_month_divider": "card",
    "generate_year_divider": "card",
    "generate_location_card_screen": "card",
    "generate_ending_screen": "ending",
    "generate_trip_map_screen": None,
    "generate_location_move_screen": None,
}


def _generator(bench: Drawing, over_pictures: bool) -> Any:
    from immich_memories.processing.encoding_plan import HdrTransfer
    from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator
    from immich_memories.titles.styles import PRESET_STYLES

    width, height = bench.canvas
    config = TitleScreenConfig(
        resolution_width=width,
        resolution_height=height,
        fade_color="blur" if over_pictures else "white",
        use_gpu_rendering=bench.hardware,
        title_override="A year",
    )
    if bench.hdr:
        config.encoding_plan = replace(config.encoding_plan, target_transfer=HdrTransfer.HLG)
    # One style for every run: the app draws one by lot.
    return TitleScreenGenerator(config, PRESET_STYLES["soft_romantic"], output_dir=bench.folder)


def _blurred(bench: Drawing, count: int) -> list[np.ndarray]:
    import cv2

    from immich_memories.processing.soft_focus import blurred

    made = []
    for path in list(bench.pictures.values())[:count]:
        picture = cv2.resize(cv2.imread(str(path)), bench.canvas, interpolation=cv2.INTER_AREA)
        made.append(blurred(picture[:, :, ::-1].astype(np.float32) / 255))
    return made


def _behind(pictures: list[np.ndarray], seconds: float, fps: float) -> Iterator[np.ndarray]:
    """What lies behind the words, frame by frame: the first picture, then the last."""
    from immich_memories.processing.card_joins import card_frames, change_of_pictures

    frames = card_frames(seconds, fps)
    for frame in range(frames):
        share = change_of_pictures(frame, frames)
        yield (1 - share) * pictures[0] + share * pictures[-1]


def _shot(bench: Drawing) -> Path:
    """The picture the film opens and ends on, as a clip of it."""
    width, height = bench.canvas
    clip = bench.folder / "shot.mp4"
    look = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    source = next(iter(bench.pictures.values()))
    subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-loop", "1", "-framerate", "30", "-t", "4", "-i", source]
        + ["-vf", f"{look},format=yuv420p", "-preset", "ultrafast", clip],
        check=True,
    )
    return clip


def _title(over_pictures: bool) -> Callable[[Drawing], Path]:
    def draw(bench: Drawing) -> Path:
        generator = _generator(bench, over_pictures)
        look = generator.config
        backdrop = None
        if over_pictures:
            backdrop = partial(_behind, _blurred(bench, 1), look.title_duration, look.fps)
        return generator.generate_title_screen(
            year=2024, content_clip_path=_shot(bench), backdrop=backdrop
        ).path

    return draw


def _card(over_pictures: bool) -> Callable[[Drawing], Path]:
    def draw(bench: Drawing) -> Path:
        generator = _generator(bench, over_pictures)
        if not over_pictures:
            return generator.generate_month_divider(3).path
        look = generator.config
        backdrop = partial(_behind, _blurred(bench, 2), look.month_divider_duration, look.fps)
        return generator.generate_picture_card(generator.month_words(3), backdrop).path

    return draw


def _ending(over_pictures: bool) -> Callable[[Drawing], Path]:
    def draw(bench: Drawing) -> Path:
        return (
            _generator(bench, over_pictures)
            .generate_ending_screen(content_clip_path=_shot(bench))
            .path
        )

    return draw


# By name: over the pictures, and the one it is compared with.
SAMPLES: dict[str, tuple[Callable[[Drawing], Path], Callable[[Drawing], Path]]] = {
    "title": (_title(True), _title(False)),
    "card": (_card(True), _card(False)),
    "ending": (_ending(True), _ending(False)),
}
