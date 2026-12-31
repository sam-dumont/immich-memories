"""A drawn join takes no time: the film's length, its sound and its cuts stay where they were."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.api.models import AssetType
from immich_memories.config import unsupported
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_beat_redraws import BeatStills
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.clip_caption import (
    ClipCaption,
    caption_filters,
    caption_font_path,
    caption_frame_windows,
)
from immich_memories.processing.drawn_joins import (
    COLOUR,
    DRAWN_JOINS,
    INSET,
    PUNCH,
    WHIP,
    DrawnJoin,
)
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.join_policy import film_mode
from immich_memories.processing.join_spares import (
    Spare,
    joins_on_cuts,
    spare_frames,
    with_photos_moving,
    with_spare_pictures,
)
from immich_memories.processing.slot_timing import SlotTiming
from immich_memories.processing.streaming_frame_decoder import FrameDecoder
from immich_memories.processing.unit_moments import UnitMoments
from immich_memories.processing.video_assembler import VideoAssembler
from tests.conftest import make_clip
from tests.render_workers import with_worker

SIZE = (320, 180)
OPTIONS = {"seed": 7, "side": 1, "lean": 0.3, "faces": [], "picture": 16 / 9, "following": 16 / 9}


def _clips(*seconds, effect=WHIP, **changes):
    return [
        AssemblyClip(
            Path(f"/c/{n}.mp4"),
            length,
            asset_id=f"shot-{n}",
            is_photo=True,
            drawn_join=DrawnJoin(effect, f"shot-{n + 1}", OPTIONS),
            **changes,
        )
        for n, length in enumerate(seconds)
    ]


def _kinds(clips, transitions):
    return [join and join.effect for join in joins_on_cuts(clips, transitions, 30, 15)]


# --- which cuts get their join -------------------------------------------------------------


def test_a_join_stands_on_a_straight_cut_only():
    clips = _clips(4, 4, 4, 4)

    assert _kinds(clips, ["cut", "fade", "dip"]) == [WHIP, None, None]


def test_a_join_goes_into_the_shot_it_was_made_for():
    clips = _clips(4, 4)
    clips[1] = replace(clips[1], asset_id="a card came between")

    assert _kinds(clips, ["cut"]) == [None]


def test_a_shot_too_short_for_the_joins_on_both_sides_keeps_the_first():
    # 36 frames: 28 under the shape that opened it, and no 45 left for a small picture.
    clips = _clips(4, 1.2, 4, effect=COLOUR)
    clips[1] = replace(clips[1], drawn_join=DrawnJoin(INSET, "shot-2", OPTIONS))

    assert _kinds(clips, ["cut", "cut"]) == [COLOUR, None]
    assert _kinds(_clips(4, 0.5, effect=COLOUR), ["cut"]) == [None]


def test_each_shot_shows_on_under_the_join_beside_it():
    # The first shot plays on after its cut, the second starts before its own.
    assert spare_frames([(6, 7), (0, 0), (45, 0)]) == [
        Spare(0, 7),
        Spare(6, 0),
        Spare(0, 0),
        Spare(45, 0),
    ]


class _Stills:
    """Draws any photo at the length it is asked for."""

    def __init__(self, fails=()):
        self.asked, self.fails = {}, fails

    def can(self, clip):
        return True

    def __call__(self, clip):
        self.asked[clip.asset_id] = clip.duration
        if clip.asset_id in self.fails:
            return None
        return replace(clip, path=Path(f"/longer/{clip.asset_id}.mp4"))


def test_photos_around_a_join_are_drawn_longer_and_last_as_long_as_before():
    clips = [*_clips(4, 4, 4, effect=PUNCH), AssemblyClip(Path("/end.mp4"), 2, asset_id="end")]
    clips[3].is_title_screen = True
    stills = _Stills()

    longer = with_spare_pictures(clips, ["cut", "cut", "fade"], 30, 15, stills)

    assert [clip.duration for clip in longer] == [clip.duration for clip in clips]
    # Seven frames before a dive and ten after it. The ending plays the last shot's file already.
    assert stills.asked == {
        "shot-0": pytest.approx(4 + 10 / 30),
        "shot-1": pytest.approx(4 + 17 / 30),
    }
    assert longer[1].input_seek == longer[1].head_reach == pytest.approx(7 / 30)
    assert longer[1].tail_reach == pytest.approx(10 / 30)
    assert longer[2] == clips[2]


def test_without_an_ending_the_last_photo_moves_under_its_join_as_well():
    stills = _Stills()

    longer = with_spare_pictures(_clips(4, 4, effect=PUNCH), ["cut"], 30, 15, stills)

    assert longer[1].input_seek == pytest.approx(7 / 30)
    assert stills.asked["shot-1"] == pytest.approx(4 + 7 / 30)


def _card(name):
    return AssemblyClip(Path(f"/{name}.mp4"), 2, asset_id=name, is_title_screen=True)


def test_every_photo_is_drawn_once_as_long_as_anything_shows_of_it():
    """The cards and the ending are made from these files: a second drawing would move otherwise."""
    first, second, third, fourth = _clips(4, 4, 4, 4, effect=PUNCH)
    film, stills = [first, second, _card("march"), third, fourth], _Stills()

    drawn = with_photos_moving(film, 30, stills, behind={2: 2.0}, opening=3.0, plays_on=1.5)

    assert stills.asked == {
        "shot-0": pytest.approx(3 + 4 + 10 / 30),  # under the title, and under the dive out of it
        "shot-1": pytest.approx(7 / 30 + 4 + 41 / 30),  # out of the dive, and behind the card
        "shot-2": pytest.approx(42 / 30 + 4 + 10 / 30),
        "shot-3": pytest.approx(7 / 30 + 4 + 1.5),
    }
    assert [clip.duration for clip in drawn] == [clip.duration for clip in film]
    assert drawn[3].input_seek == drawn[3].head_reach == pytest.approx(42 / 30)
    again = _Stills()
    cuts = with_spare_pictures([*drawn, _card("end")], ["cut"] * 5, 30, 15, again)
    assert again.asked == {} and cuts[:-1] == drawn


@pytest.mark.parametrize(
    ("there", "photos", "drawn"), [(True, True, True), (False, True, False), (True, False, False)]
)
def test_photos_that_share_a_screen_are_drawn_on_together(there, photos, drawn):
    """A video beside them has its own clock, and photos that come in have theirs."""
    alone, shared = _clips(4, 4)
    timing = SlotTiming(4.0, there=there)
    shared = replace(shared, cells=(alone, shared), slot_timing=timing, is_photo=photos)
    stills, screens = _Stills(), _Stills()

    film = with_photos_moving(
        [shared, _card("march")], 30, stills, behind={1: 2.0}, screens=screens
    )

    assert stills.asked == {}
    assert screens.asked == ({"shot-1": pytest.approx(4 + 41 / 30)} if drawn else {})
    assert film[0].tail_reach == (pytest.approx(41 / 30) if drawn else 0)
    assert film[0].duration == 4 and film[0].cells == shared.cells


def test_a_photo_with_nothing_beside_its_own_time_is_not_drawn_again():
    clips, stills = _clips(4, 4), _Stills()
    plain = [replace(clips[0], drawn_join=None), clips[1]]
    elsewhere = [clips[0], replace(clips[1], asset_id="another")]

    for film in (plain, elsewhere, clips[:1]):
        assert with_photos_moving(film, 30, stills) == film
    assert with_photos_moving(clips, 30, None, plays_on=1.5) == clips
    assert stills.asked == {}


def test_a_photo_that_cannot_be_drawn_again_stays_as_it_is():
    clips = _clips(4, 4, 4)

    assert with_spare_pictures(clips, ["cut", "cut"], 30, 15, None) == clips
    assert with_spare_pictures(clips, ["cut", "cut"], 30, 15, _Stills({"shot-0"}))[0] == clips[0]


# --- straight cuts are the default with effects on -------------------------------------------


@pytest.mark.parametrize(
    ("asked", "written", "effects", "worker", "mode"),
    [
        (None, None, True, False, "cut"),
        (None, None, False, False, "smart"),
        (None, None, True, True, "smart"),
        # Somebody wrote it down: it keeps the meaning it had.
        (None, "smart", True, False, "smart"),
        ("smart", None, True, False, "smart"),
        (None, "crossfade", True, False, "crossfade"),
        ("dip", "crossfade", True, False, "dip"),
        ("smart", "cut", True, False, "smart"),
    ],
)
def test_a_film_with_effects_cuts_straight_unless_someone_chose(
    asked, written, effects, worker, mode
):
    config = Config(
        defaults={"transition": written} if written else {},
        effects={"level": "auto" if effects else "off"},
    )
    if worker:
        with_worker(config)

    assert film_mode(asked, config) == mode


@pytest.mark.usefixtures("effects_on")
@pytest.mark.parametrize("where", ["nowhere", "beside it", "file", "environment", "settings"])
def test_a_written_smart_is_told_from_the_default(tmp_path, monkeypatch, caplog, where):
    monkeypatch.setattr(unsupported, "_said", set())
    path, stored = tmp_path / "config.yaml", {}
    path.write_text("defaults:\n  add_date: false\n" if where == "beside it" else "")
    if where == "file":
        path.write_text("defaults:\n  transition: smart\n")
    elif where == "environment":
        monkeypatch.setenv("IMMICH_MEMORIES_DEFAULTS__TRANSITION", "smart")
    elif where == "settings":
        stored = {"defaults.transition": "smart"}
    config = Config.from_yaml(path, stored=stored)

    with caplog.at_level("INFO"):
        modes = {film_mode(None, config) for _ in range(3)}

    chosen = where in {"file", "environment", "settings"}
    assert modes == {"smart" if chosen else "cut"}
    assert sum("no drawn joins" in record.message for record in caplog.records) == chosen


# --- what plays ------------------------------------------------------------------------------


def _counting(path: Path, seconds: float, chroma: int = 128) -> Path:
    """A film whose every frame is a little brighter than the one before, over a rising tone."""
    count = round(seconds * 30)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"nullsrc=s={SIZE[0]}x{SIZE[1]}:r=30:d={seconds},geq=lum='30+N':cb={chroma}:cr=128",
         "-f", "lavfi", "-i", f"aevalsrc=0.3*sin(400*t*(1+t)):s=48000:d={seconds}",
         "-frames:v", str(count), "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
         "-c:a", "pcm_s16le", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _lights(decoder) -> list[int]:
    count = SIZE[0] * SIZE[1]
    return [round(float(np.mean(frame.ravel()[:count]))) - 30 for frame in decoder]


@pytest.mark.parametrize(
    ("spare", "head", "tail", "expected"),
    [
        (Spare(), 0.0, 0.0, [*range(30, 60)]),
        (Spare(5, 6), 5 / 30, 6 / 30, [*range(25, 66)]),
        (Spare(5, 6), 0.0, 2 / 30, [30] * 5 + [*range(30, 62)] + [61] * 4),
    ],
    ids=["no join", "the file has more", "the file has less"],
)
def test_a_shot_plays_on_past_its_window_or_holds_its_edge(tmp_path, spare, head, tail, expected):
    film = _counting(tmp_path / "film.mov", 3)

    decoder = FrameDecoder(
        film, *SIZE, 30, input_seek=1.0, input_duration=1.0, frame_limit=30,
        pix_fmt="yuv420p", spare=spare, head_reach=head, tail_reach=tail,
    )  # fmt: skip

    lights = _lights(decoder)
    assert len(lights) == len(expected)
    assert np.abs(np.subtract(lights, expected)).max() <= 1


def _film(tmp_path, name, effect):
    sources = [_counting(tmp_path / f"{n}.mov", 3, chroma) for n, chroma in enumerate((90, 170))]
    clips = [
        AssemblyClip(source, 2.0, asset_id=f"shot-{n}", input_seek=0.4, head_reach=0.4)
        for n, source in enumerate(sources)
    ]
    if effect:
        clips[0].drawn_join = DrawnJoin(effect, "shot-1", OPTIONS)
    settings = AssemblySettings(
        encoding_plan=replace(
            standalone_assembly_encoding_plan(crf=10), target_transfer=HdrTransfer.NONE
        ),
        auto_resolution=False,
        target_resolution=SIZE,
        transition=TransitionType.CUT,
    )
    return VideoAssembler(settings).assemble(clips, tmp_path / name / "film.mp4")


def _decoded(film, *args):
    command = ["ffmpeg", "-v", "error", "-i", str(film), *args, "-"]
    return subprocess.run(command, check=True, capture_output=True).stdout


def test_a_join_changes_only_the_frames_it_plays_over(tmp_path):
    films = [_film(tmp_path, name, effect) for name, effect in (("cut", None), ("whip", WHIP))]

    plain, joined = (
        np.frombuffer(_decoded(f, "-f", "rawvideo", "-pix_fmt", "yuv420p"), np.uint8).reshape(
            -1, SIZE[0] * SIZE[1] * 3 // 2
        )
        for f in films
    )
    sounds = [np.frombuffer(_decoded(f, "-f", "s16le", "-ac", "1"), np.int16) for f in films]
    assert len(plain) == len(joined) == 120
    changed = [n for n in range(120) if np.abs(plain[n].astype(int) - joined[n]).mean() > 0.3]
    # The swing starts six frames before the cut and has landed seven after it.
    assert changed and min(changed) >= 54 and max(changed) < 67
    assert len(changed) >= 6
    assert np.array_equal(*sounds)


def test_a_photo_redrawn_in_hlg_for_a_join_is_not_converted_to_hlg_twice(tmp_path):
    from immich_memories.processing.encoding_plan import (
        EncodingRequest,
        HdrMode,
        OutputCodec,
        resolve_encoding_plan,
    )
    from immich_memories.processing.hardware import HWAccelCapabilities
    from tests.integration.features.hdr_films import frame_at, record_hdr

    sdr = _counting(tmp_path / "short.mov", 2)
    hlg = tmp_path / "long.mp4"
    record_hdr(hlg, "color=green:size=320x180:rate=30:duration=3")

    # WHY: the extra frames for a join are drawn once the film's transfer is known.
    # Give the photo the same HLG drawing as the next shot, so the two must match.
    class InFilm(_Stills):
        def __call__(self, clip):
            return replace(clip, path=hlg)

    first = replace(_clips(2, 2)[0], path=sdr)
    second = AssemblyClip(hlg, 2.0, asset_id="shot-1")
    plan = resolve_encoding_plan(
        EncodingRequest(OutputCodec.H265, HdrMode.HDR, False, "fast", 10, "mp4"),
        HWAccelCapabilities(),
        input_transfer=HdrTransfer.HLG,
    )
    settings = AssemblySettings(
        encoding_plan=plan,
        auto_resolution=False,
        target_resolution=SIZE,
        transition=TransitionType.CUT,
        still_lengths=InFilm(),
    )
    film = VideoAssembler(settings).assemble([first, second], tmp_path / "film.mp4")

    assert np.abs(frame_at(film, 1) - frame_at(film, 3)).max() <= 2


# --- captions --------------------------------------------------------------------------------


def test_a_caption_leaves_before_a_join_and_comes_back_after_it():
    clips = _clips(4, 4)

    windows = caption_frame_windows(clips, ["cut"], 30, 15, [(0, 45), (7, 0)])

    assert windows == [(0, 75), (7, 120)]


@pytest.mark.parametrize("drawtext", [True, False], ids=["as text", "as an image"])
def test_a_caption_fades_in_and_out_beside_its_joins(tmp_path, drawtext):
    source = tmp_path / "grey.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=640x360:r=30:d=2",
         "-pix_fmt", "yuv420p", str(source)],
        check=True,
    )  # fmt: skip
    filters = ",".join(
        caption_filters(
            ClipCaption(place="Nice"), 640, 360, font_path=caption_font_path(),
            frame_window=(10, 50), fades=(8, 8), drawtext=drawtext, fps=30,
        )
    )  # fmt: skip

    raw = _decoded(source, "-vf", filters, "-f", "rawvideo", "-pix_fmt", "gray")

    frames = np.frombuffer(raw, np.uint8).reshape(-1, 360, 640)[:, :80].astype(int)
    assert len(frames) == 60
    seen = np.abs(frames - frames[0]).max(axis=(1, 2))
    whole = seen[30]
    assert whole > 40
    assert seen[:10].max() <= 2 and seen[50:].max() <= 2
    # It comes up and goes over eight frames, a step at a time, and stands still between them.
    assert 0.3 * whole < seen[14] < 0.7 * whole
    assert 0.3 * whole < seen[46] < 0.75 * whole
    assert (np.diff(seen[10:19]) >= 0).all() and (np.diff(seen[42:50]) <= 0).all()
    assert np.ptp(seen[19:41]) <= 2


# --- what stands beside a join isn't always one photo ------------------------------------------


def _beside(effect, before):
    """A film of three shots, the join between the first two; and which of them is `photo`."""
    join = DrawnJoin(effect, "next", OPTIONS)
    photo = AssemblyClip(Path("/c/several.mp4"), 6.0, asset_id="photo", is_photo=True)
    other = AssemblyClip(Path("/c/other.mp4"), 6.0, asset_id="other")
    end = AssemblyClip(Path("/c/end.mp4"), 4.0, asset_id="end")
    if before:
        return [replace(photo, drawn_join=join), replace(other, asset_id="next"), end], 0
    return [replace(other, drawn_join=replace(join, into="photo")), photo, end], 1


@pytest.fixture
def one_photo(monkeypatch):
    """What redraws the run's photos: here it names the file it would have drawn."""
    info = make_clip("photo")
    info.asset.type = AssetType.IMAGE
    monkeypatch.setattr(
        BeatStills, "__call__", lambda _self, clip: replace(clip, path=Path("/c/one_photo.mp4"))
    )
    return BeatStills(
        GenerationParams(clips=[info], output_path=Path("/c/film.mp4"), config=Config()),
        [],
        Path("/c"),
        AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(28)),
    )


@pytest.mark.parametrize("before", [True, False], ids=["leaves", "enters"])
@pytest.mark.parametrize("effect", sorted(DRAWN_JOINS))
@pytest.mark.parametrize(
    "what",
    [
        {"moments": UnitMoments(6.0, (1.0,))},
        {"cells": (AssemblyClip(Path("/c/a.mp4"), 6.0), AssemblyClip(Path("/c/b.mp4"), 6.0))},
    ],
    ids=["a drawn unit", "a shared screen"],
)
def test_several_pictures_beside_a_join_are_not_drawn_as_one(one_photo, effect, before, what):
    """They carry the id of their first photo, which must not play in their place."""
    clips, place = _beside(effect, before)
    clips[place] = replace(clips[place], **what)

    film = with_spare_pictures(clips, ["cut", "cut"], 30, 15, one_photo)

    assert film[place].path.name == "several.mp4"
    assert film[place].duration == 6.0


def test_a_plain_photo_beside_a_join_is_drawn_longer(one_photo):
    clips, place = _beside(COLOUR, True)

    film = with_spare_pictures(clips, ["cut", "cut"], 30, 15, one_photo)

    assert film[place].path.name == "one_photo.mp4"
