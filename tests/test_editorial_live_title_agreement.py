"""Title composition must preserve the complete certified content interval."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_settings import build_assembly_settings
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
from immich_memories.processing.title_inserter import TitleInserter
from tests.conftest import make_asset


@pytest.fixture(autouse=True)
def no_external_work(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("title agreement tests must not run media tools or services")

    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    monkeypatch.setattr("subprocess.Popen", forbidden)


@pytest.fixture
def title_path(tmp_path, monkeypatch):
    """Run the real inserter and divider paths with only media generation faked."""
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        title_screens=TitleScreenSettings(divider_mode="none"),
    )
    generator = MagicMock()
    generator.generate_title_screen.return_value = SimpleNamespace(
        path=tmp_path / "title.mp4", duration=3.5, words=None
    )
    generator.generate_ending_screen.return_value = SimpleNamespace(
        path=tmp_path / "ending.mp4", duration=7.0
    )
    monkeypatch.setattr("immich_memories.titles.TitleScreenGenerator", lambda **_kw: generator)

    def build(certified, clips, mutate=None, still_lengths=None):
        settings.certified_content_intervals = certified
        settings.still_lengths = still_lengths
        inserter = TitleInserter(settings, MagicMock())
        monkeypatch.setattr(
            inserter, "_resolve_assembly_params", lambda _clips: (320, 180, 30, "sdr")
        )
        monkeypatch.setattr(
            inserter.background_renderer,
            "render_first_clip",
            lambda *_a, **_kw: tmp_path / "head.mp4",
        )
        monkeypatch.setattr(
            inserter.background_renderer,
            "render_last_clip",
            lambda *_a, **_kw: tmp_path / "tail.mp4",
        )
        if mutate is not None:

            def transitions(final):
                mutate(final)
                return ["cut"] * (len(final) - 1)

            monkeypatch.setattr(inserter, "_decide_transitions_for_final_clips", transitions)
        delivered = []

        def assemble(final, output_path, _progress):
            delivered.extend(final)
            return output_path

        return inserter, clips, assemble, delivered

    return settings, build, generator


def content(name, start=0.0):
    # A certified clip plays its merged material from the certified start (#3094).
    return AssemblyClip(path=Path(f"/{name}.mp4"), asset_id=name, duration=4.0, input_seek=start)


@pytest.mark.parametrize("over_pictures", [True, False])
def test_a_title_over_the_first_picture_clears_into_it(title_path, tmp_path, over_pictures):
    _, build, generator = title_path
    words = object() if over_pictures else None
    generator.generate_title_screen.return_value.words = words
    inserter, clips, assemble, delivered = build({}, [content("first"), content("last")])
    inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)

    title, first = delivered[:2]
    assert title.outgoing_transition == "cut"
    joins = title.drawn_join and (title.drawn_join.effect, title.drawn_join.into)
    assert joins == (("out_of_title", "first") if over_pictures else None)
    # The half second the title takes plays under that join; without it the title has shown it.
    assert (first.input_seek, first.head_reach) == (0.5, 0.5 if over_pictures else 0.0)


@pytest.mark.parametrize("certified_ids", [(), ("first",), ("last",), ("first", "last")])
def test_titles_borrow_the_same_seconds_from_certified_clips(title_path, tmp_path, certified_ids):
    _, build, generator = title_path
    certified = dict.fromkeys(certified_ids, (0.25, 4.25))
    start = {name: certified[name][0] if name in certified else 0.0 for name in ("first", "last")}
    inserter, clips, assemble, delivered = build(
        certified, [content("first", start["first"]), content("last", start["last"])]
    )
    assert (
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble) == tmp_path / "out.mp4"
    )
    by_id = {clip.asset_id: clip for clip in delivered}
    # WHY the same either way: the title plays the first clip's opening
    # half-second in slow motion and the ending its last second, so the clip
    # gives those frames up. Certified or not, every second is shown exactly once;
    # keeping them in the clip too replayed them and the picture jumped back.
    assert (by_id["first"].duration, by_id["first"].input_seek) == (3.5, start["first"] + 0.5)
    assert (by_id["last"].duration, by_id["last"].input_seek) == (3.0, start["last"])
    # Its sound is not cut with it: that second runs on under the ending.
    assert by_id["last"].sound_tail == 1.0
    assert [clip.asset_id for clip in delivered] == [
        "title_screen",
        "first",
        "last",
        "ending_screen",
    ]
    assert (
        generator.generate_title_screen.call_args.kwargs["content_clip_path"]
        == tmp_path / "head.mp4"
    )
    assert (
        generator.generate_ending_screen.call_args.kwargs["content_clip_path"]
        == tmp_path / "tail.mp4"
    )


def test_a_join_into_the_last_photo_keeps_its_certificate(title_path, tmp_path):
    """The photo is drawn again with the pictures under the join before its own time."""
    from immich_memories.processing.drawn_joins import PUNCH, DrawnJoin

    options = {
        "seed": 7,
        "side": 1,
        "tilt": 3.0,
        "faces": [],
        "picture": 16 / 9,
        "following": 16 / 9,
    }
    first = AssemblyClip(tmp_path / "a.mp4", 4.0, asset_id="a", is_photo=True)
    first.drawn_join = DrawnJoin(PUNCH, "b", options)
    last = AssemblyClip(tmp_path / "b.mp4", 4.0, asset_id="b", is_photo=True)
    stills = MagicMock(side_effect=lambda clip: replace(clip, path=tmp_path / "longer.mp4"))

    _, build, _ = title_path
    inserter, clips, assemble, delivered = build(
        {"a": (0.0, 4.0), "b": (0.0, 4.0)}, [first, last], still_lengths=stills
    )
    inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)

    shown = next(clip for clip in delivered if clip.asset_id == "b")
    assert shown.path == tmp_path / "longer.mp4"
    assert shown.input_seek == pytest.approx(7 / 30)


def test_single_certified_clip_survives_both_title_consumption_paths(title_path, tmp_path):
    _, build, _ = title_path
    inserter, clips, assemble, delivered = build({"only": (1.0, 5.0)}, [content("only", 1.0)])
    inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)
    selected = [clip for clip in delivered if clip.asset_id == "only"]
    # The title shows 1-1.5 s of the material, the clip 1.5-4 s, the ending 4-5 s.
    assert len(selected) == 1 and selected[0].duration == 2.5 and selected[0].input_seek == 1.5


@pytest.mark.parametrize(
    "mutation", ["missing", "duplicate", "identity", "short", "long", "seek", "title"]
)
def test_final_title_handoff_rejects_changed_certified_content(title_path, tmp_path, mutation):
    _, build, _ = title_path

    def mutate(final):
        position = next(i for i, clip in enumerate(final) if clip.asset_id == "certified")
        clip = final[position]
        if mutation == "missing":
            final.pop(position)
        elif mutation == "duplicate":
            final.insert(position, clip)
        else:
            # Relative to what the titles legitimately borrowed from the clip.
            changes = {
                "identity": {"asset_id": "other"},
                "short": {"duration": clip.duration - 0.5},
                "long": {"duration": clip.duration + 0.5},
                "seek": {"input_seek": clip.input_seek + 0.25},
                "title": {"is_title_screen": True},
            }
            final[position] = replace(clip, **changes[mutation])

    inserter, clips, assemble, delivered = build(
        {"certified": (0.0, 4.0)}, [content("certified")], mutate
    )
    with pytest.raises(ValueError, match="Certified editorial Live"):
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)
    assert delivered == []


def test_disabling_titles_cannot_bypass_certificate_validation(title_path, tmp_path):
    settings, build, _ = title_path
    settings.title_screens = None
    inserter, clips, assemble, delivered = build({"certified": (0.0, 4.0)}, [content("other")])
    with pytest.raises(ValueError, match="Certified editorial Live source"):
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)
    assert delivered == []


def test_settings_mutation_during_titles_cannot_remove_protection(title_path, tmp_path):
    settings, build, _ = title_path

    def mutate(final):
        settings.certified_content_intervals.clear()
        final[1] = replace(final[1], duration=final[1].duration - 0.5)

    inserter, clips, assemble, delivered = build(
        {"certified": (0.0, 4.0)}, [content("certified")], mutate
    )
    with pytest.raises(ValueError, match="Certified editorial Live interval changed"):
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)
    assert delivered == []


def test_generation_settings_bind_actual_source_certificate(tmp_path, monkeypatch):
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 1.0, 0.0, 5.0),))
    asset = make_asset("still", duration=None)
    asset.type = AssetType.IMAGE
    asset.live_photo_video_id = "video"
    source = VideoClipInfo(
        asset=asset,
        duration_seconds=5.0,
        live_burst_still_ids=list(material.still_ids),
        live_burst_video_ids=list(material.video_ids),
        live_burst_trim_points=list(material.trim_points),
        live_burst_shutter_timestamps=list(material.shutter_timestamps),
        live_burst_material=material.as_dict(),
        editorial_live_manifest={
            "version": "editorial-live-render-v1",
            "material": material.as_dict(),
            "selected_interval": [0.25, 4.25],
        },
    )
    params = GenerationParams(
        clips=[source], output_path=tmp_path / "out.mp4", config=Config(hardware={"enabled": False})
    )
    monkeypatch.setattr(
        "immich_memories.generate_settings.detect_dominant_hdr_transfer",
        lambda *_a, **_kw: HdrTransfer.NONE,
    )
    rendered = content("still", 0.25)
    settings = build_assembly_settings(params, [rendered])
    assert settings.certified_content_intervals == {"still": (0.25, 4.25)}
    with pytest.raises(ValueError, match="Certified editorial Live interval changed"):
        build_assembly_settings(params, [replace(rendered, duration=3.5)])
    source.editorial_live_manifest = None
    assert build_assembly_settings(params, [rendered]).certified_content_intervals == {}
    from immich_memories.processing.editorial_timing import (
        bind_editorial_timeline,
        timing_policy_for_params,
    )

    params.target_duration_seconds = 60
    policy = timing_policy_for_params(params)
    timeline = policy.resolve([{"asset_id": "still", "seconds": 4}], {"still": source.asset})
    params.editorial_render_timing = bind_editorial_timeline(policy, timeline, ["still"])
    # A segment may hold footage before the window it plays: what is held to is the window.
    assert build_assembly_settings(params, [rendered]).certified_content_intervals == {
        "still": (0.25, 4.25)
    }


def test_the_assembly_timing_line_names_what_each_figure_measures(title_path, tmp_path, caplog):
    _, build, _ = title_path
    inserter, clips, assemble, _ = build({}, [content("first"), content("last")])

    with caplog.at_level("INFO"):
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)

    line = next(r.getMessage() for r in caplog.records if "Assembly timing" in r.getMessage())
    for part in ("opening card", "dividers", "ending card", "encode"):
        assert part in line
    assert "ending=" not in line
    assert "title=" not in line


def test_final_timeline_explains_source_time_borrowed_by_titles(title_path, tmp_path, caplog):
    _, build, _ = title_path
    inserter, clips, assemble, _ = build({}, [content("first"), content("last")])
    with caplog.at_level("INFO"):
        inserter.assemble_with_titles(clips, tmp_path / "out.mp4", assemble)
    lines = [r.getMessage() for r in caplog.records if "Final timeline:" in r.getMessage()]
    assert len(lines) == 1
    assert "6.5s content" in lines[0]
    assert "1.5s of selected content used in title backgrounds" in lines[0]
