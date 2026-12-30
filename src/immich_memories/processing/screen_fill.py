"""How much of the screen a cut's pictures fill, and the orientation in which they fill more.

A film whose orientation is automatic takes the one in which its pictures fill the larger
share of the screen over its length: each shot counts for its seconds, by the area it takes
once it meets the canvas under the film's look (`defaults.scale_mode`). A portrait photo on
a landscape canvas is a strip between two bands for as long as it stays there, so counting
shots would let eight short photos turn six long videos into strips.

* a video, and any still under ``blur`` or ``fit``, is shown whole between its bands;
* a still that ``crop`` or ``auto`` crops fills the canvas, by the renderer's own rule
  (`photos.photo_looks.still_framing`): one whose crop would cut a face, or would be left
  with too few pixels, keeps its bands.

Where both orientations fill the screen about as well, the one that cuts less of the
pictures away wins, and where that is as close too, the configured orientation stands.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.config.unsupported import say_once
from immich_memories.processing.render_worker_abilities import draws_effects

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.processing.output_canvas import Orientation

__all__ = [
    "FILLED",
    "NEAR_EQUAL",
    "FilmLook",
    "ScreenShot",
    "ScreenUse",
    "film_scale_mode",
    "filling_orientation",
    "screen_use",
]

# Two orientations this close, as a share of the screen over the whole film, are a tie. Two
# points is under a second of one 16:9 shot in a minute's film: too little to see, and too
# little for the last half second a fit trims from a shot to turn the film.
NEAR_EQUAL = 0.02
# Photos fill the screen around their faces (`photos.filled_look`): the look of a film with effects
# when nobody chose one, and of any film somebody chose it for.
FILLED = "faces"


def film_scale_mode(asked: str | None, config: Config) -> str:
    """How a new film shows its photos: as asked, or as the settings say.

    With effects on and no look chosen, photos fill the screen around their faces. A look
    somebody wrote down keeps its meaning, the default's own name included, like a written
    transition (`join_policy.film_mode`).
    """
    defaults = config.defaults
    if asked is not None:
        return asked
    if not draws_effects(config):
        return str(defaults.scale_mode)
    if "scale_mode" not in defaults.model_fields_set:
        return FILLED
    if defaults.scale_mode == "blur":
        say_once(
            "Your settings say `defaults.scale_mode: blur`, so this film shows every photo whole. "
            "Remove that setting to let photos fill the screen around their faces.",
            level=logging.INFO,
        )
    return str(defaults.scale_mode)


@dataclass(frozen=True, slots=True)
class FilmLook:
    """The film's ``scale_mode``, and the people it is about, whose faces a crop keeps."""

    mode: str = "blur"
    subjects: tuple[str, ...] = ()

    @property
    def crops(self) -> bool:
        """Whether a still may be cropped, so where its faces sit matters."""
        return self.mode in {"crop", "auto", FILLED}


@dataclass(frozen=True, slots=True)
class ScreenShot:
    """One shot of the cut, as it is displayed: its size, its seconds, and a still's faces."""

    width: int
    height: int
    seconds: float = 1.0
    still: bool = False
    asset_id: str = ""
    faces: PictureFaces = PictureFaces()


class ScreenUse(NamedTuple):
    """The share of the screen a picture fills, and the share of the picture a crop drops."""

    filled: float
    cut: float


def screen_use(shot: ScreenShot, canvas: tuple[int, int], look: FilmLook) -> ScreenUse:
    """What ``shot`` alone on ``canvas`` fills of it under ``look``."""
    if shot.still and look.crops:
        kept = _kept_by_crop(
            shot.asset_id, (shot.width, shot.height), shot.faces, canvas, look.mode, look.subjects
        )
        if kept is not None:
            shape = shot.width * kept[0] / (shot.height * kept[1])
            return ScreenUse(_filled(shape, canvas), 1.0 - kept[0] * kept[1])
    return ScreenUse(_filled(shot.width / shot.height, canvas), 0.0)


def _filled(shape: float, canvas: tuple[int, int]) -> float:
    screen = canvas[0] / canvas[1]
    return min(shape, screen) / max(shape, screen)


# Selection asks this of the same shots at every trim of the cut.
@lru_cache(maxsize=4096)
def _kept_by_crop(
    asset_id: str,
    picture: tuple[int, int],
    faces: PictureFaces,
    canvas: tuple[int, int],
    mode: str,
    subjects: tuple[str, ...],
) -> tuple[float, float] | None:
    """The shares of a still's width and height its crop keeps, or None when it is shown whole."""
    from immich_memories.photos.ken_burns_moves import film_subject
    from immich_memories.photos.photo_looks import prepared_size, still_framing

    size = prepared_size(picture, mode, canvas, has_faces=bool(faces.faces))
    # Which way and how long the still moves changes nothing of what its crop keeps. The shape of
    # the film goes by the faces: a few crowns more or less in the picture don't turn it.
    framing = still_framing(
        asset_id,
        faces,
        film_subject(subjects),
        size,
        canvas,
        mode,
        fps=30,
        duration=1.0,
        crowns=False,
    )
    window = framing.window
    return None if window is None else (window.width, window.height)


def filling_orientation(
    shots: Sequence[ScreenShot],
    size: tuple[int, int],
    look: FilmLook,
    fallback: Orientation,
) -> Orientation:
    """The orientation of a ``size`` canvas in which ``shots`` fill more of the screen."""
    known = [shot for shot in shots if shot.width > 0 and shot.height > 0 and shot.seconds > 0]
    if not known:
        return fallback
    long_edge, short_edge = max(size), min(size)
    landscape = [screen_use(shot, (long_edge, short_edge), look) for shot in known]
    portrait = [screen_use(shot, (short_edge, long_edge), look) for shot in known]
    total = sum(shot.seconds for shot in known)

    def lead(measure: Callable[[ScreenUse], float]) -> float:
        """By how much landscape is ahead of portrait, over the film's length."""
        return (
            sum(
                shot.seconds * (measure(wide) - measure(tall))
                for shot, wide, tall in zip(known, landscape, portrait, strict=True)
            )
            / total
        )

    for ahead in (lead(lambda use: use.filled), lead(lambda use: -use.cut)):
        if abs(ahead) > NEAR_EQUAL:
            return "landscape" if ahead > 0 else "portrait"
    return fallback
