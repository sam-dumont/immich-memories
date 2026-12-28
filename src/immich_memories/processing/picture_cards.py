"""Month, year and place cards over the blur of the shots on either side of them.

The divider planner asks for its cards before the film's order is settled, and a card's
background is the two shots it stands between, which play on behind it. So the cards are put down as
blanks holding their words (`PictureCards`), the planner places them, and each one is drawn where
it stands.

A card over a satellite map isn't one of these: the map is what it shows.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.processing.card_joins import card_frames, change_of_pictures, seen_behind
from immich_memories.processing.drawn_joins import INTO_CARD, OUT_OF_CARD, DrawnJoin
from immich_memories.processing.film_light import darker
from immich_memories.processing.frame_planes import frame_planes
from immich_memories.processing.join_spares import Spare
from immich_memories.processing.soft_focus import DARKER, blurred, small_size
from immich_memories.processing.title_background_renderer import decoding_in_software_on_failure
from immich_memories.processing.title_divider_planner import CardProgress
from immich_memories.progress_text import Stage
from immich_memories.titles.generator import CardWords, GeneratedScreen

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.assembly_engine import AssemblyContext
    from immich_memories.processing.streaming_frame_decoder import FrameDecoder
    from immich_memories.processing.title_background_renderer import TitleBackgroundRenderer
    from immich_memories.titles.generator import TitleScreenGenerator

__all__ = ["Backdrops", "PictureCards"]

logger = logging.getLogger(__name__)

_STAGES = {
    "month_divider": Stage.RENDER_MONTH_CARD,
    "year_divider": Stage.RENDER_YEAR_CARD,
    "location_card": Stage.RENDER_LOCATION_CARD,
}
# Their names are all about as long. One long village name would shrink every other place's.
_ONE_SIZE = frozenset({"month_divider", "year_divider"})
# Read back this far for a shot's last picture.
_LAST_PICTURE_SECONDS = 0.5
# A picture's white in the copies a card keeps of the shots beside it.
_WHOLE = 65535


class Backdrops:
    """What a card lies over: the shots beside it, out of focus and playing on.

    They are read from the files the film plays and on its clock, so a photo's move goes on
    through the card at the speed it has on either side of it.
    """

    def __init__(
        self,
        renderer: TitleBackgroundRenderer,
        canvas: tuple[int, int, int, str | None],
    ) -> None:
        self._renderer = renderer
        self._canvas = canvas

    def behind(
        self, before: AssemblyClip | None, after: AssemblyClip | None, seconds: float
    ) -> Iterator[np.ndarray] | None:
        """The backdrop of a card of this length, frame by frame: float RGB in the film's
        transfer, at the size it is blurred at. None when neither shot can be read."""
        fps = self._canvas[2]
        frames = card_frames(seconds, fps)
        leaving, coming = seen_behind(seconds, fps)
        first = self._read(before, frames if after is None else leaving, past_its_end=True)
        second = self._read(after, coming if first else frames, past_its_end=False)
        if not first and not second:
            return None
        return self._mixed(first, second, frames)

    def _mixed(
        self, first: list[np.ndarray], second: list[np.ndarray], frames: int
    ) -> Iterator[np.ndarray]:
        for frame in range(frames):
            share = change_of_pictures(frame, frames) if first and second else float(not first)
            picture = np.zeros((), np.float32)
            if share < 1:
                picture = picture + (1 - share) * first[min(frame, len(first) - 1)]
            if share > 0:
                picture = picture + share * second[frame - frames + len(second)]
            soft = blurred(picture.astype(np.float32) / _WHOLE)
            yield np.clip(darker(soft, 1.0 - DARKER, self._canvas[3]), 0.0, 1.0)

    def _read(
        self, clip: AssemblyClip | None, wanted: int, *, past_its_end: bool
    ) -> list[np.ndarray]:
        """Small 16-bit copies of the `wanted` pictures after the clip's end, or before its start.

        No pictures when they can't be read."""
        from immich_memories.processing.assembly_engine import create_assembly_context

        if clip is None:
            return []
        settings, prober = self._renderer.settings, self._renderer.prober
        width, height, _, _ = self._canvas
        read = self._after if past_its_end else self._before
        try:
            context = create_assembly_context(
                settings, prober, [clip], width, height, announce_mixed_hdr=False
            )
            pictures = decoding_in_software_on_failure(
                context, lambda attempt: read(clip, wanted, attempt)
            )
            return pictures or []
        except Exception:  # WHY: a card is drawn over the other shot, or plainly
            logger.debug("A shot beside a card could not be read", exc_info=True)
            return []

    def _before(self, clip: AssemblyClip, wanted: int, context: AssemblyContext) -> list:
        return [
            self._copied(frame)
            for frame in islice(self._played(clip, context, 0.0, Spare(before=wanted)), wanted)
        ]

    def _after(self, clip: AssemblyClip, wanted: int, context: AssemblyContext) -> list:
        fps = self._canvas[2]
        # A file can end before its nominal length: its last picture stands then.
        latest = self._renderer.decoded_seconds(clip) - _LAST_PICTURE_SECONDS
        end = int(clip.duration * fps)
        start = max(0, min(end - 1, int(latest * fps)))
        kept: list[np.ndarray] = []
        frames = self._played(clip, context, start / fps, Spare(after=wanted))
        for index, frame in enumerate(islice(frames, end - start + wanted)):
            if index <= end - start:
                kept.clear()
            kept.append(self._copied(frame))
        return kept + kept[-1:] * (wanted - len(kept))

    def _played(
        self, clip: AssemblyClip, context: AssemblyContext, start: float, spare: Spare
    ) -> FrameDecoder:
        from immich_memories.processing.streaming_frame_decoder import make_decoder

        settings = self._renderer.settings
        width, height, fps, hdr_type = self._canvas
        return make_decoder(
            clip,
            0,
            width,
            height,
            fps,
            context,
            privacy_mode=settings.privacy_mode,
            scale_mode=settings.scale_mode or "blur",
            hdr_type=hdr_type,
            from_seconds=start,
            spare=spare,
        )

    def _copied(self, frame: np.ndarray) -> np.ndarray:
        width, height, _, _ = self._canvas
        return np.rint(_small_rgb(frame, width, height) * _WHOLE).astype(np.uint16)


def _small_rgb(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    """A decoded frame as a small float RGB picture, 0 to 1, its transfer untouched."""
    planes = [
        cv2.resize(plane, small_size(width, height), interpolation=cv2.INTER_AREA)
        for plane in frame_planes(frame, width, height)
    ]
    if len(planes) == 1:
        return planes[0].astype(np.float32) / 255.0
    # An HDR film's frames: ten bits, limited range, BT.2020.
    luma = (planes[0].astype(np.float32) - 64) / 876
    blue, red = ((plane.astype(np.float32) - 512) / 896 for plane in planes[1:])
    rgb = (luma + 1.4746 * red, luma - 0.16455 * blue - 0.57135 * red, luma + 1.8814 * blue)
    return np.clip(np.stack(rgb, axis=-1), 0.0, 1.0)


class PictureCards:
    """The planner's card generator for a film whose cards lie over its own pictures."""

    def __init__(self, generator: TitleScreenGenerator, backdrops: Backdrops) -> None:
        self._generator = generator
        self._backdrops = backdrops
        self._blanks: dict[Path, CardWords] = {}
        # What draws a blank plainly, when neither picture beside it can be read.
        self._plainly: dict[Path, Callable[[], GeneratedScreen]] = {}
        # Map moves draw at once, over their map.
        self.generate_location_move_screen = generator.generate_location_move_screen

    def _blank(self, words: CardWords, plainly: Callable[[], GeneratedScreen]) -> GeneratedScreen:
        blank = Path(f"{len(self._blanks)}-{words.stem}.blank")
        self._blanks[blank], self._plainly[blank] = words, plainly
        return GeneratedScreen(
            blank, self._generator.config.month_divider_duration, words.screen_type
        )

    def generate_month_divider(
        self, month: int, year: int | None = None, is_birthday_month: bool = False
    ) -> GeneratedScreen:
        return self._blank(
            self._generator.month_words(month, year, is_birthday_month),
            lambda: self._generator.generate_month_divider(month, year, is_birthday_month),
        )

    def generate_year_divider(self, year: int) -> GeneratedScreen:
        return self._blank(
            self._generator.year_words(year), lambda: self._generator.generate_year_divider(year)
        )

    def generate_location_card_screen(
        self, location_name: str, lat: float | None = None, lon: float | None = None
    ) -> GeneratedScreen:
        def plainly() -> GeneratedScreen:
            return self._generator.generate_location_card_screen(location_name, lat=lat, lon=lon)

        if lat is not None and lon is not None:
            return plainly()
        return self._blank(self._generator.location_words(location_name), plainly)

    def behind(self, sequence: list[AssemblyClip]) -> dict[int, float]:
        """The places of the blanks in a planned sequence, and how long each card shows."""
        return {
            index: clip.duration for index, clip in enumerate(sequence) if clip.path in self._blanks
        }

    def drawn(
        self,
        sequence: list[AssemblyClip],
        progress: Callable[[float, str], None] | None = None,
    ) -> list[AssemblyClip]:
        """The planned sequence with every blank drawn between the shots it stands between, which
        go into it and come out of it through that same blur."""
        drawn = sequence.copy()
        places = list(self.behind(sequence))
        if not places:
            return drawn
        kind = self._blanks[sequence[places[0]].path].screen_type
        if kind in _ONE_SIZE:
            blanks = [sequence[index].path for index in places]
            alike = self._generator.in_one_size([self._blanks[path] for path in blanks])
            self._blanks |= zip(blanks, alike, strict=True)
        steps = CardProgress(progress, _STAGES[kind], len(places))
        for number, index in enumerate(places):
            steps.card(number)
            clip = sequence[index]
            before = _shot_beside(sequence, index, -1)
            after = _shot_beside(sequence, index, 1)
            card = self._draw(clip, index, before, after)
            drawn[index] = replace(clip, path=card.path)
            words = {"words": card.words}
            if card.words is not None and before is not None:
                into = DrawnJoin(INTO_CARD, clip.asset_id, words)
                drawn[index - 1] = replace(drawn[index - 1], drawn_join=into)
            if card.words is not None and after is not None:
                out_of = DrawnJoin(OUT_OF_CARD, after.asset_id, words)
                drawn[index] = replace(drawn[index], drawn_join=out_of)
        return drawn

    def _draw(
        self,
        blank: AssemblyClip,
        index: int,
        before: AssemblyClip | None,
        after: AssemblyClip | None,
    ) -> GeneratedScreen:
        backdrop = self._backdrops.behind(before, after, blank.duration)
        if backdrop is not None:
            words = self._blanks[blank.path]
            try:
                return self._generator.generate_picture_card(
                    replace(words, stem=f"{words.stem}_{index}"), backdrop
                )
            except (OSError, RuntimeError, ValueError):
                logger.debug("A card could not be drawn over its pictures", exc_info=True)
        logger.warning("A card could not be drawn over the pictures beside it; it is drawn plainly")
        return self._plainly[blank.path]()


def _shot_beside(sequence: list[AssemblyClip], index: int, step: int) -> AssemblyClip | None:
    beside = index + step
    if not 0 <= beside < len(sequence) or sequence[beside].is_title_screen:
        return None
    return sequence[beside]
