"""What the tests of cards over the film's pictures share: their library, and how a film is read.

They are in two files, since a file runs on one worker and each film takes minutes to make.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES, LIBRARY, Picture, _utc
from tests.features.cli_harness import OutboundTrap, UserHome, film_facts, films_under
from tests.integration.features.real_editor import home_on, run

YEAR = LIBRARY[0].taken_at[:4]
RENDER = ("--include-photos", "--no-music", "--quiet")

# What the months before the library's own hold: a clip right after a month card, two tall photos
# of one hour (a shared screen) right before the next one, a face after a face, and places.
MONTHS = {
    2: ("forest-0706-sonian-2", "home-0702-kit-stuffie"),
    3: ("north-clip-0723-4", "birthday-cupcakes-1", "home-0703-duden-07", "home-0703-duden-00"),
    4: ("trip-0712-bike-harbour", "home-0710-sofa"),
    5: ("north-0728-0825", "north-0725-0556"),
}  # fmt: skip
_ONE_HOUR = {"home-0703-duden-07": "18:05", "home-0703-duden-00": "18:25"}


def _in_month(stem: str, month: int, number: int) -> Picture:
    base = next(p for p in ALL_PICTURES if p.asset_id == stem)
    name = f"month-{month}-{number}"
    day, clock = (20, _ONE_HOUR[stem]) if stem in _ONE_HOUR else (10 + number, "11:20")
    return replace(
        base,
        asset_id=name,
        filename=f"{name}{Path(base.filename).suffix}",
        taken_at=_utc(f"{YEAR}-{month:02d}-{day}T{clock}:00"),
        scene=f"{month}-{day}",
        source_id=stem,
        is_favorite=True,
        story_key=None,
        drop_reason=None,
    )


EARLIER = tuple(
    _in_month(stem, month, number)
    for month, stems in MONTHS.items()
    for number, stem in enumerate(stems)
)


@dataclass(frozen=True)
class Seen:
    """A film's frames, small and in grey."""

    frames: np.ndarray
    fps: float

    @classmethod
    def of(cls, film: Path, width: int = 160) -> Seen:
        facts = film_facts(film)
        width, height = width, width * 9 // 16
        if facts.width < facts.height:
            width, height = height, width
        raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
            [
                "ffmpeg", "-v", "error", "-i", str(film), "-map", "0:v",
                "-vf", f"scale={width}:{height}:flags=area,format=gray",
                "-f", "rawvideo", "-",
            ],
            capture_output=True, check=True,
        ).stdout  # fmt: skip
        return cls(np.frombuffer(raw, np.uint8).reshape(-1, height, width), facts.fps)

    def empty(self) -> list[tuple[int, int]]:
        """The stretches of frames that are all white or all black, as [first, last].

        A shared screen opens on a wash of its photos' colours, which is neither.
        """
        light = self.frames.mean((1, 2))
        flat = np.flatnonzero((self.frames.std((1, 2)) < 6) & ((light > 225) | (light < 25)))
        runs = np.split(flat, np.flatnonzero(np.diff(flat) > 1) + 1)
        return [(int(run[0]), int(run[-1])) for run in runs if len(run)]

    def detail(self, frame: int) -> float:
        """How sharp a frame is: the mean step between neighbouring pixels."""
        return float(np.abs(np.diff(self.frames[frame].astype(int), axis=1)).mean())

    def detail_around_words(self, frame: int) -> float:
        """The same above and below a card's words, whose own edges would count as sharpness."""
        picture = self.frames[frame].astype(int)
        third = len(picture) // 3
        around = np.concatenate([picture[:third], picture[-third:]])
        return float(np.abs(np.diff(around, axis=1)).mean())

    def is_a_picture(self, frame: int) -> bool:
        """Colours of a scene, not a white, black or washed-out frame."""
        return bool(self.frames[frame].std() > 8 and 25 < self.frames[frame].mean() < 230)


def softened(frame: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(frame.astype(np.float32), (0, 0), 8)


def alike(first: np.ndarray, second: np.ndarray) -> float:
    """How far two frames show the same scene once both are out of focus (1 is the same)."""
    return float(np.corrcoef(softened(first).ravel(), softened(second).ravel())[0, 1])


def rendered_again(
    home: UserHome, run_id: str, *args: str, child: str | None = None, **env: str
) -> Path:
    before = set(films_under(home.videos))
    again = ("runs", "render", run_id, "--no-music", *args)
    result = home.run(*again, env=env) if child is None else run(home, *again, child=child, env=env)
    assert result.returncode == 0, result.explain()
    [film] = [film for film in films_under(home.videos) if film not in before]
    return film


@contextmanager
def home_with_months(
    root: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
) -> Iterator[UserHome]:
    """A home beside a fake Immich that also holds the months before the library's own."""
    server = FakeImmichServer.start(root / "immich", media_of=fake_immich, held=EARLIER)
    chosen = {
        "IMMICH_MEMORIES_EFFECTS__ENABLED": "true",
        # WHY: with nothing chosen, a film with effects cuts between its shots and fills the
        # screen with its photos. Written down, both films join and frame their shots alike.
        "IMMICH_MEMORIES_DEFAULTS__TRANSITION": "smart",
        "IMMICH_MEMORIES_DEFAULTS__SCALE_MODE": "blur",
        # WHY a named style: "auto" draws one of five by lot for every render, so a film and its
        # re-render would differ in the letters of their title.
        "IMMICH_MEMORIES_TITLE_SCREENS__STYLE_MODE": "modern_warm",
    }
    yield home_on(root / "home", server, outbound_trap.env() | chosen)
    server.close()


def cards_of(plain: Seen) -> list[tuple[int, int]]:
    """Each card, from the white before it to the white after it."""
    inside = [run for run in plain.empty() if run[0] > 0 and run[1] < len(plain.frames) - 25]
    assert len(inside) % 2 == 0, inside
    return [(a[1], b[0]) for a, b in zip(inside[::2], inside[1::2], strict=True)]


def assert_over_their_pictures(film: Seen, cards: list[tuple[int, int]]) -> None:
    second = round(film.fps)
    for first, last in cards:
        assert all(film.is_a_picture(i) for i in range(first - second, last + second)), first
        # It opens on the shot before it and leaves on the shot after it, both out of focus. The
        # frame before is the one the join starts on: a shared screen's photos have left by then.
        before, after = film.frames[first - round(0.55 * second)], film.frames[last + second]
        opens, closes = film.frames[first + 2], film.frames[last - 2]
        assert alike(opens, before) > 0.85 and alike(closes, after) > 0.85, first
        assert alike(opens, closes) < max(alike(opens, before), alike(closes, after)), first
        sharp, soft = (film.detail_around_words(at) for at in (first - 2 * second, first + 2))
        assert soft < 0.7 * sharp, first
        # Its words are there: the middle holds something brighter than its own blur.
        read = film.frames[first + int((last - first) * 0.45)].astype(np.float32)
        height, width = read.shape
        words = (read - softened(read))[height // 3 : 2 * height // 3, width // 5 : 4 * width // 5]
        assert words.max() > 40, first
