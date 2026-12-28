"""Trip maps in a finished HDR film: as bright as in a standard film, and the shots beside them
in the colours they have without a map.

An HDR film is read back the way the app turns its own drawings into HDR, the other way round:
white is the picture's white again, and the colours are those of a standard film. The still map
and the flight open a film, the first without a home; the move to the next place, far or near,
stands between its shots.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import (
    _SCRIPTED_SELECTION,
    RUN_ID,
    OutboundTrap,
    UserHome,
    basic_config,
    films_under,
)
from tests.integration.features.cuts import Shot, story_of
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    colour_of,
    flat_hlg_video,
    frame_at,
    hdr_library,
)
from tests.integration.features.real_editor import SERVED, library_with_held, run
from tests.integration.features.trip_maps import TILES_FROM_HERE, tile_server

# Where white has to land in the 1024 codes of each HDR: the white of the pictures.
_GRAPHICS_WHITE = {PQ: 573, HLG: 721}
_FROM_HDR = {
    PQ: "zscale=tin=smpte2084:t=linear:npl=203:pin=bt2020:p=bt709:min=bt2020nc:m=gbr:rin=tv:r=pc",
    HLG: "zscale=tin=arib-std-b67:t=linear:npl=203:pin=bt2020:p=bt709:min=bt2020nc:m=gbr:rin=tv"
    ":r=pc:agamma=false",
}
_TO_SCREEN = "format=gbrpf32le,zscale=tin=linear:t=bt709:m=gbr:min=gbr"
_WIDE, _HIGH = 320, 180
# A map moves: a frame read one later differs along its lines. Of 255, and of 1024 codes.
_SAME_MAP, _SAME_SHOT = 6, 12
# Between two shots there is a map when the film shows neither for this long: a card is shorter.
_A_MAP = 4.0
# A minute still has several maps, and each second of one costs as much as in a long film.
_SHORT = ("--duration", "60")
_LAND = (96, 112, 78)
# What such land becomes on the app's paper, and how far a map may be from it as it comes closer.
# No picture of these films is near it, so a place card in a map's place fails.
_ON_PAPER, _NEAR_IT = (220, 224, 203), 18
# WHY: `generate` refuses a trip film without a home. A film made another way may have none, and
# opens on the still map.
_NO_HOME = """
from immich_memories.cli import _trip_generation

_told = _trip_generation.trip_preset_params
_trip_generation.trip_preset_params = lambda *trip: {
    key: value for key, value in _told(*trip).items() if not key.startswith("home_")
}
"""


@dataclass(frozen=True, slots=True)
class Trip:
    film: Path
    shots: tuple[Shot, ...]

    def maps(self) -> list[float]:
        """A second in each map of the film: the one it opens on, then those between shots."""
        between = [
            (before.at + before.seconds + after.at) / 2 + 0.5
            for before, after in self._apart_by_a_map()
        ]
        return [self.shots[0].at / 2, *between]

    def beside_a_map(self) -> set[Shot]:
        """The shots just before and just after a map between two of them."""
        return {shot for pair in self._apart_by_a_map() for shot in pair}

    def _apart_by_a_map(self) -> list[tuple[Shot, Shot]]:
        return [
            (before, after)
            for before, after in pairwise(self.shots)
            if after.at - before.at - before.seconds >= _A_MAP
        ]


Film = Callable[..., Trip]


def trip_films(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Film:
    made: dict[tuple[object, ...], Trip] = {}

    def of(
        transfer: str,
        video: bool,
        *,
        home: bool = True,
        cards: bool = True,
    ) -> Trip:
        key = transfer, video, home, cards
        if key not in made:
            root = tmp_path_factory.mktemp("trip")
            grey = root / "grey.mov"
            flat_hlg_video(grey, 500, 500)
            videos = {key: grey for key, picture in SERVED.items() if picture.is_video}
            # In HLG the stills are standard ones: they say where the trip was, and the videos
            # alone what kind of HDR the film is.
            library = library_with_held(root / "immich", fake_immich) if video else None
            with (
                library or hdr_library(root, fake_immich) as server,
                server.serving(videos),
                tile_server(_LAND) as tiles,
            ):
                user = UserHome(root / "home", extra_env=tuple(outbound_trap.env().items()))
                config = basic_config(server.base_url, server.api_key, user)
                config |= {"title_screens": {"enabled": cards}, "network": {"map_tiles": True}}
                user.write_config(config)
                asked = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", *_SHORT)
                result = run(
                    user, "generate", *asked, "--no-music", "--include-photos",
                    child=TILES_FROM_HERE + ("" if home else _NO_HOME) + _SCRIPTED_SELECTION,
                    env=tiles | ({} if transfer == STANDARD else HDR_OUTPUT),
                )  # fmt: skip
                assert result.returncode == 0, result.explain()
                [film] = films_under(user.videos)
                run_id = RUN_ID.findall(result.output + str(film))[-1]
                made[key] = Trip(film, story_of(user, run_id))
        return made[key]

    return of


def _on_screen(
    film: Path, second: float, transfer: str, size: tuple[int, int] = (_WIDE, _HIGH)
) -> np.ndarray:
    """A frame in the colours of a standard screen."""
    back = [] if transfer == STANDARD else [_FROM_HDR[transfer], _TO_SCREEN]
    asked = ",".join([*back, f"scale={size[0]}:{size[1]}:flags=area", "format=rgb24"])
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film)]
    command += ["-frames:v", "1", "-vf", asked, "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(size[1], size[0], 3).astype(int)


def assert_a_map_is_as_bright_as_in_a_standard_film(
    trip: Film, transfer: str, *, home: bool
) -> None:
    video = transfer == HLG
    made, standard = trip(transfer, video, home=home), trip(STANDARD, video, home=home)

    assert_hdr(made.film, transfer)
    assert_standard(standard.film)
    assert len(made.maps()) == len(standard.maps()) > 1
    for second, there in zip(made.maps(), standard.maps(), strict=True):
        ours = _on_screen(made.film, second, transfer)
        theirs = _on_screen(standard.film, there, STANDARD)
        land = np.median(theirs, axis=(0, 1))
        assert np.abs(land - _ON_PAPER).max() <= _NEAR_IT, f"no map at {there:.1f} s: {land}"
        apart = [float(np.median(ours[..., c]) - np.median(theirs[..., c])) for c in range(3)]
        brightest = float(np.percentile(frame_at(made.film, second)[..., 0], 99.9))
        said = f"{transfer} at {second:.1f} s: {apart} of 255 apart, brightest code {brightest}"
        print(said)
        assert max(map(abs, apart)) <= _SAME_MAP, said
        assert brightest <= _GRAPHICS_WHITE[transfer] + _SAME_SHOT, said


def assert_the_shots_beside_a_map_keep_their_colours(trip: Film, transfer: str) -> None:
    video = transfer == HLG
    made, bare = trip(transfer, video), trip(transfer, video, cards=False)

    assert_hdr(made.film, transfer)
    assert_hdr(bare.film, transfer)
    assert [shot.why for shot in made.shots] == [shot.why for shot in bare.shots]
    kind = "video" if video else "photo"
    alike = [pair for pair in zip(made.shots, bare.shots, strict=True) if pair[0].kind == kind]
    assert made.beside_a_map() & {shot for shot, _ in alike}, "no such shot stands beside a map"
    for shot, alone in alike:
        there = colour_of(frame_at(bare.film, alone.middle))
        here = colour_of(frame_at(made.film, shot.middle))
        said = f"{transfer} at {shot.middle:.1f} s: {here}, without maps {there}"
        print(said)
        assert max(abs(a - b) for a, b in zip(here, there, strict=True)) <= _SAME_SHOT, said
