"""Selection decides the shared slots once and the render shows them as given (#2468).

Selection used to count a slot the render then refused (a face its crop would cut, read
only at the render), so a month holding a certified Live clip came out over its budget
and failed. Selection now reads the facts the render reads (faces, the canvas the film
will have) and records its slots on the cut; the render keeps them. What the render still
shows differently is taken up by the shots around a certified Live interval.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.analysis.corpus.trace import Trace
from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.api.models import AssetFace, AssetType, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_canvas import resolve_generation_canvas
from immich_memories.generate_shot_layout import shot_layout
from immich_memories.generate_timeline import (
    _screen_seconds,
    apply_final_content_budget,
    validate_certified_content,
    with_departed_sources,
)
from immich_memories.operations.storyboard import TRACE_FILE
from immich_memories.processing import shot_layout as shot_layout_module
from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
from immich_memories.processing.shot_faces import ShotFaces
from immich_memories.processing.shot_layout import FilmScreen, ShotLayout
from immich_memories.shot_lengths import MIN_MOTION_SECONDS
from tests.conftest import make_asset, make_clip
from tests.immich_fakes import fake_immich_client

LANDSCAPE = (1920, 1080)
PORTRAIT = (1080, 1920)
NOON = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
# A face high in a 9:16 frame: a pair's cell crops the top and bottom fifth and cuts it.
EDGE_FACE = (0.40, 0.05, 0.60, 0.15)


@pytest.fixture(autouse=True)
def _every_slot_allowed(monkeypatch):
    """The pairing rules on their own: the share of shared pages has tests of its own."""
    monkeypatch.setattr(shot_layout_module, "SHARED_PAGE_SHARE", 1.0)


def _face(box: tuple[float, float, float, float]) -> AssetFace:
    width, height = 1080, 1920
    return AssetFace(
        id=f"face-{round(box[1] * height)}",
        imageWidth=width,
        imageHeight=height,
        boundingBoxX1=int(box[0] * width),
        boundingBoxY1=int(box[1] * height),
        boundingBoxX2=int(box[2] * width),
        boundingBoxY2=int(box[3] * height),
    )


def _video(asset_id: str, minutes: float, size=(1080, 1920), seconds: float = 3.0):
    clip = make_clip(
        asset_id,
        width=size[0],
        height=size[1],
        duration=seconds,
        file_created_at=NOON + timedelta(minutes=minutes),
    )
    clip.asset.width, clip.asset.height = size
    return clip


def _carrier(clip: VideoClipInfo, seconds: float) -> dict:
    return {
        "asset_id": clip.asset.id,
        "seconds": seconds,
        "kind": "video",
        "taken": clip.asset.local_taken_at.isoformat(),
    }


def _params(tmp_path: Path, clips, **values) -> GenerationParams:
    return GenerationParams(
        clips=clips,
        output_path=tmp_path / "film.mp4",
        config=Config(),
        output_resolution="1080p",
        **{"output_orientation": "landscape", **values},
    )


def _client(faces: dict[str, tuple]):
    # WHY: Immich's face endpoint, the one network read deciding a slot needs.
    client = fake_immich_client()
    client.get_asset_faces.side_effect = lambda asset_id: [
        _face(b) for b in faces.get(asset_id, ())
    ]
    return client


def _selected(clips, layout: ShotLayout) -> tuple[EditorialSelection, ...]:
    """The cut's selections as the planner records them: each shot's slot on it."""
    selections = []
    for clip in clips:
        slot = layout.slot_of(clip.asset.id)
        selections.append(
            EditorialSelection(
                clip.asset.id,
                0.0,
                clip.duration_seconds,
                slot=slot.asset_ids if slot else (clip.asset.id,),
            )
        )
    return tuple(selections)


def test_selection_leaves_out_the_pair_whose_crop_would_cut_a_face(tmp_path):
    # Two moments half an hour apart, two portrait videos each.
    clips = [_video("a", 0), _video("b", 1), _video("c", 30), _video("d", 31)]
    client = _client({"a": (EDGE_FACE,)})
    faces = ShotFaces(client)
    screen = ScreenTime(
        FilmScreen(LANDSCAPE, "blur"), {c.asset.id: c.asset for c in clips}, faces=faces
    )
    carriers = [_carrier(c, 3.0) for c in clips]

    layout = screen.layout(carriers)
    screen.layout(carriers)

    assert [slot.asset_ids for slot in layout.slots] == [("c", "d")]
    # Each shot's faces are asked once per run, however often the cut is counted.
    assert client.get_asset_faces.call_count == 4 == screen.face_requests


def test_faces_are_read_only_for_shots_that_could_pair(tmp_path):
    # A landscape video on a landscape film, and a portrait one with no neighbour of its
    # shape: neither can share a slot, so no face is asked about.
    clips = [_video("wide", 0, size=(1920, 1080)), _video("tall", 1)]
    client = _client({})
    screen = ScreenTime(
        FilmScreen(LANDSCAPE, "blur"),
        {c.asset.id: c.asset for c in clips},
        faces=ShotFaces(client),
    )

    assert screen.layout([_carrier(c, 3.0) for c in clips]).slots == ()
    assert client.get_asset_faces.call_count == 0


def test_the_render_shows_the_slots_selection_decided(tmp_path):
    clips = [_video("a", 0), _video("b", 1), _video("c", 30), _video("d", 31)]
    client = _client({"a": (EDGE_FACE,)})
    screen = ScreenTime(
        FilmScreen(LANDSCAPE, "blur"),
        {c.asset.id: c.asset for c in clips},
        faces=ShotFaces(client),
    )
    decided = screen.layout([_carrier(c, 3.0) for c in clips])
    params = _params(tmp_path, clips, client=client)

    # Left to decide, the render reads the same faces and lands on the same slots...
    assert shot_layout(params).slots == decided.slots
    # ... and given the cut's slots, it shows them without asking for a face.
    client.get_asset_faces.reset_mock()
    params = _params(tmp_path, clips, client=client)
    params.editorial_selections = _selected(clips, decided)
    assert shot_layout(params).slots == decided.slots
    assert client.get_asset_faces.call_count == 0


def test_a_slot_whose_shot_left_the_cut_or_turned_leaves_its_partners_alone(tmp_path):
    clips = [_video("a", 0), _video("b", 1), _video("c", 5), _video("d", 6)]
    decided = ShotLayout(
        LANDSCAPE,
        (
            shot_layout_module.SharedSlot(("a", "b"), 3.0),
            shot_layout_module.SharedSlot(("c", "d"), 3.0),
        ),
    )
    selections = _selected(clips, decided)
    # "b" left the cut; "d" was turned by hand to play landscape.
    params = _params(tmp_path, [clips[0], clips[2], clips[3]], clip_rotations={"d": 90})
    params.editorial_selections = (selections[0], selections[2], selections[3])

    assert shot_layout(params).slots == ()


def test_selection_lays_the_slots_on_the_canvas_the_cut_turns_the_film_to(tmp_path):
    # The pool was mostly landscape, so the film was planned landscape; the cut is mostly
    # portrait, so an automatic orientation turns the film portrait once the cut is chosen.
    wide = [_video("w1", 0, size=(1920, 1080)), _video("w2", 1, size=(1920, 1080))]
    tall = [_video(f"t{i}", 60 + 90 * i) for i in range(3)]
    clips = [*wide, *tall]
    screen = ScreenTime(
        FilmScreen(LANDSCAPE, "blur", turns="landscape"), {c.asset.id: c.asset for c in clips}
    )

    decided = screen.layout([_carrier(c, 3.0) for c in clips])

    assert decided.canvas == PORTRAIT
    assert [slot.asset_ids for slot in decided.slots] == [("w1", "w2")]
    # The run resolves the same canvas from the cut, and shows the same slots on it.
    params = _params(tmp_path, clips, output_orientation=None)
    params.editorial_selections = _selected(clips, decided)
    shown = shot_layout(params)
    assert shown.canvas == PORTRAIT
    assert shown.slots == decided.slots


def test_a_fixed_canvas_never_turns_with_the_cut():
    tall = [_video(f"t{i}", 90 * i) for i in range(3)]
    screen = ScreenTime(FilmScreen(LANDSCAPE, "blur"), {c.asset.id: c.asset for c in tall})

    assert screen.layout([_carrier(c, 3.0) for c in tall]).canvas == LANDSCAPE


# --- the render's budget around certified Live intervals ------------------------------


def _certified(asset_id: str, minutes: float) -> tuple[VideoClipInfo, AssemblyClip]:
    """A Live Photo whose certified interval plays 1.5 s, and its prepared clip."""
    material = LiveRenderMaterial(
        (
            LiveSourceEntry(f"0-{asset_id}", "video", 0.0, 1.5, 1.5),
            LiveSourceEntry(asset_id, "video", 0.0, 1.5, 4.0),
        )
    )
    asset = make_asset(asset_id, duration=None, file_created_at=NOON + timedelta(minutes=minutes))
    asset.type = AssetType.IMAGE
    asset.live_photo_video_id = "video"
    asset.width, asset.height = 1080, 1920
    source = VideoClipInfo(
        asset=asset,
        width=1080,
        height=1920,
        duration_seconds=material.duration_seconds,
        live_burst_still_ids=list(material.still_ids),
        live_burst_video_ids=list(material.video_ids),
        live_burst_trim_points=list(material.trim_points),
        live_burst_shutter_timestamps=list(material.shutter_timestamps),
        live_burst_material=material.as_dict(),
        editorial_live_manifest={
            "version": "editorial-live-render-v1",
            "material": material.as_dict(),
            "selected_interval": [0.25, 1.75],
        },
    )
    # The prepared clip is the merged material, played from the certified start (#3094).
    return source, AssemblyClip(Path(f"{asset_id}.mp4"), 1.5, asset_id=asset_id, input_seek=0.25)


def _budgeted(tmp_path, sources, budget: float, layout: ShotLayout) -> GenerationParams:
    params = _params(tmp_path, sources, target_duration_seconds=60.0, shot_layout=layout)
    params.timeline_plan = SimpleNamespace(content_budget=budget)
    return params


def test_a_live_month_fits_when_the_render_shows_a_slot_selection_counted_alone(
    tmp_path, monkeypatch
):
    """The cluster's failure: selection counted a pair, the render showed both alone."""
    # A fade: the entrance whose motion selection counts least time for.
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")
    live, live_clip = _certified("live", 0)
    partner = _video("partner", 1, seconds=2.0)
    other = _video("other", 180, size=(1920, 1080), seconds=4.0)
    sources = [live, partner, other]
    carriers = [
        {**_carrier(live, 1.5), "kind": "live-motion"},
        _carrier(partner, 2.0),
        _carrier(other, 4.0),
    ]
    planned = ScreenTime(
        FilmScreen(LANDSCAPE, "blur"), {c.asset.id: c.asset for c in sources}
    ).seconds(carriers)
    shown_alone = ShotLayout(LANDSCAPE)
    params = _budgeted(tmp_path, sources, planned, shown_alone)
    clips = [
        live_clip,
        AssemblyClip(Path("partner.mp4"), 2.0, asset_id="partner"),
        AssemblyClip(Path("other.mp4"), 4.0, asset_id="other"),
    ]
    assert _screen_seconds(params, clips) > planned

    fitted = apply_final_content_budget(params, clips)

    assert fitted[0] == live_clip
    assert _screen_seconds(params, fitted) <= planned + 1e-6
    assert _screen_seconds(params, fitted) == pytest.approx(planned, abs=1e-3)
    assert all(clip.duration >= MIN_MOTION_SECONDS for clip in fitted[1:])


def test_the_shots_around_a_certified_interval_shorten_by_one_share_down_to_the_floor(
    tmp_path,
):
    live, live_clip = _certified("live", 0)
    stills = [_video(name, 60 * i, size=(1920, 1080)) for i, name in enumerate("abc", 1)]
    params = _budgeted(tmp_path, [live, *stills], 6.5, ShotLayout(LANDSCAPE))
    clips = [
        live_clip,
        AssemblyClip(Path("a.mp4"), 4.0, asset_id="a"),
        AssemblyClip(Path("b.mp4"), 2.0, asset_id="b"),
        AssemblyClip(Path("c.mp4"), 1.0, asset_id="c"),
    ]

    fitted = apply_final_content_budget(params, clips)

    # The live interval is exact; "c" is already below the floor and keeps its length;
    # "a" and "b" take the same share, "b" stopping at the floor.
    assert fitted[0].duration == 1.5
    assert fitted[3].duration == 1.0
    assert fitted[2].duration == pytest.approx(MIN_MOTION_SECONDS)
    assert fitted[1].duration == pytest.approx(6.5 - 1.5 - 1.0 - MIN_MOTION_SECONDS, abs=1e-3)
    assert fitted[1].duration / 4.0 < MIN_MOTION_SECONDS / 2.0
    assert sum(clip.duration for clip in fitted) <= 6.5


def test_a_cut_that_cannot_be_shortened_enough_leaves_a_shot_out(tmp_path):
    """It used to end the film with an error (#3507)."""
    live, live_clip = _certified("live", 0)
    stills = [_video(name, 60 * i, size=(1920, 1080)) for i, name in enumerate("abc", 1)]
    stills[1].asset.is_favorite = True
    params = _budgeted(tmp_path, [live, *stills], 5.6, ShotLayout(LANDSCAPE))
    clips = [live_clip, *(AssemblyClip(Path(f"{n}.mp4"), 3.0, asset_id=n) for n in "abc")]

    fitted = apply_final_content_budget(params, clips)

    assert fitted[0] == live_clip
    assert "b" in [clip.asset_id for clip in fitted]  # starred, so the last to go
    assert len(fitted) == 3
    assert all(clip.duration >= MIN_MOTION_SECONDS for clip in fitted[1:])
    assert _screen_seconds(params, fitted) == pytest.approx(5.6, abs=1e-3)
    validate_certified_content(with_departed_sources(params, fitted), fitted)


@pytest.mark.parametrize("asked", [{"copy": "a"}, {"copy": "a", "c": "c"}])
def test_render_gives_the_last_slot_to_an_asked_for_picture(tmp_path, asked):
    sources = [_still(name, i, size=(1920, 1080)) for i, name in enumerate("abc")]
    sources[1].asset.is_favorite = True
    params = _budgeted(tmp_path, sources, 2.0, ShotLayout(LANDSCAPE))
    params.editorial_attempt_dir = tmp_path
    (tmp_path / TRACE_FILE).write_text(json.dumps(Trace(asked_for=asked).as_dict()))
    clips = [AssemblyClip(Path(f"{n}.mp4"), 3.0, asset_id=n) for n in "abc"]

    fitted = apply_final_content_budget(params, clips)

    assert len(fitted) == 1
    assert fitted[0].asset_id in asked.values()
    assert _screen_seconds(params, fitted) <= 2.0
    assert params.asked_left_out_for_duration == set(asked.values()) - {fitted[0].asset_id}


@pytest.mark.parametrize(
    ("request_id", "budget", "omitted"), [("still", 1.5, {"still"}), ("0-live", 2.0, set())]
)
def test_requested_picture_must_fit_the_budget(tmp_path, request_id, budget, omitted):
    live, live_clip = _certified("live", 0)
    still = _still("still", 60)
    still.asset.is_favorite = True
    params = _budgeted(tmp_path, [live, still], budget, ShotLayout(LANDSCAPE))
    params.editorial_attempt_dir = tmp_path
    trace = Trace(asked_for={"copy": request_id})
    (tmp_path / TRACE_FILE).write_text(json.dumps(trace.as_dict()))
    clips = [live_clip, AssemblyClip(Path("still.mp4"), 3.0, asset_id="still")]

    fitted = apply_final_content_budget(with_departed_sources(params, clips), clips)

    assert fitted == [live_clip]
    assert params.asked_left_out_for_duration == omitted


def test_a_film_of_plain_shots_far_too_long_keeps_shots_from_all_of_it(tmp_path):
    names = [f"v{n:02}" for n in range(20)]
    sources = [_video(name, 60 * n, size=(1920, 1080)) for n, name in enumerate(names)]
    params = _budgeted(tmp_path, sources, 20.0, ShotLayout(LANDSCAPE))
    clips = [AssemblyClip(Path(f"{name}.mp4"), 4.0, asset_id=name) for name in names]

    fitted = [clip.asset_id for clip in apply_final_content_budget(params, clips)]

    assert len(fitted) == 10
    assert sum(name < "v10" for name in fitted) == 5


def test_selection_records_each_shot_s_slot_on_its_selection():
    row = EditorialSelection("a", 0.0, 3.0, slot=["a", "b"])

    assert row.slot == ("a", "b")
    assert EditorialSelection("a", 0.0, 3.0).slot is None
    assert replace(row, slot=None).slot is None


# --- which way an automatic orientation turns the film ---------------------------------


def _still(asset_id: str, minutes: float, size=(3024, 4032), seconds: float = 3.0):
    clip = _video(asset_id, minutes, size=size, seconds=seconds)
    clip.asset.type = AssetType.IMAGE
    return clip


def _row(clip: VideoClipInfo, **values) -> dict:
    kind = "still" if clip.asset.type == AssetType.IMAGE else "video"
    return _carrier(clip, clip.duration_seconds) | {"kind": kind} | values


def _turning(clips, look="blur", client=None, subjects=()) -> ScreenTime:
    return ScreenTime(
        FilmScreen(LANDSCAPE, look, turns="landscape", subjects=subjects),
        {c.asset.id: c.asset for c in clips},
        faces=ShotFaces(client) if client else None,
    )


def _month():
    """More portrait photos than landscape videos, the videos holding half of the film."""
    photos = [_still(f"p{i}", 200 * i) for i in range(8)]
    videos = [_video(f"v{i}", 200 * i + 90, (3840, 2160), 5.0) for i in range(6)]
    return [*photos, *videos]


def test_selection_and_render_turn_the_film_the_way_its_pictures_fill_more(tmp_path):
    clips = _month()

    assert _turning(clips).layout([_row(c) for c in clips]).canvas == LANDSCAPE
    # A render handed no canvas (and the worker's plan, read from the same params) agrees.
    segments = {c.asset.id: (0.0, c.duration_seconds) for c in clips}
    params = _params(tmp_path, clips, output_orientation="auto", clip_segments=segments)
    canvas = resolve_generation_canvas(params)
    assert (canvas.width, canvas.height) == LANDSCAPE


def test_a_partner_never_turns_the_film(tmp_path):
    # Alone, the portrait photo outlasts the landscape one; its lead's partner would tip it.
    clips = [
        _still("tall", 0, seconds=4.0),
        _still("lead", 60, (4032, 3024)),
        _still("beside", 61, (4032, 3024)),
    ]
    rows = [_row(clips[0]), _row(clips[1]), _row(clips[2], partner_of="lead")]

    assert _turning(clips).layout(rows).canvas == PORTRAIT
    params = _params(tmp_path, clips, output_orientation=None)
    params.editorial_selections = tuple(
        EditorialSelection(row["asset_id"], 0.0, row["seconds"], partner_of=row.get("partner_of"))
        for row in rows
    )
    params.clip_segments = {row["asset_id"]: (0.0, row["seconds"]) for row in rows}
    assert resolve_generation_canvas(params).orientation == "portrait"


def test_a_cropping_look_reads_each_still_s_faces_once_to_know_what_its_crop_keeps(tmp_path):
    # Faces at the top and the bottom: no landscape crop holds both, so on a landscape
    # canvas the portrait photo keeps its bands, while the landscape one fills either.
    ends = ((0.40, 0.10, 0.60, 0.20), (0.40, 0.80, 0.60, 0.90))
    clips = [_still("tall", 0), _still("wide", 200, (4032, 3024), 3.5)]
    client = _client({"tall": ends})
    screen = _turning(clips, "crop", client)
    rows = [_row(c) for c in clips]

    assert screen.layout(rows).canvas == PORTRAIT
    screen.layout(rows)
    assert client.get_asset_faces.call_count == 2
    # With no faces in the way both photos fill either screen, and the longer one is cut less.
    assert _turning(clips, "crop", _client({})).layout(rows).canvas == LANDSCAPE
    params = _params(
        tmp_path,
        clips,
        output_orientation="auto",
        scale_mode="crop",
        client=_client({"tall": ends}),
    )
    assert resolve_generation_canvas(params).orientation == "portrait"
