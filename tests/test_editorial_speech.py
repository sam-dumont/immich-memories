"""Duration fitting must keep speech boundaries and the selected interval together."""

import logging
import signal
from contextlib import contextmanager

import pytest

from immich_memories.analysis.structure.record import shave_content_duration
from tests.annotation_rows import annotation_store


@contextmanager
def _must_finish(seconds: float):
    """Fail the test rather than hang the suite when the code under test never returns."""

    def _ran_out(_signum, _frame):
        raise AssertionError(f"shave_content_duration did not return within {seconds}s")

    previous = signal.signal(signal.SIGALRM, _ran_out)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def test_budget_trim_moves_to_a_pause_and_keeps_the_interval_consistent():
    video = {
        "kind": "video",
        "asset_id": "talk",
        "seconds": 8.0,
        "start_time": 0.0,
        "end_time": 8.0,
        "raw_seconds": 10.0,
        "speech_regions": [[5.0, 7.5]],
    }
    shave_content_duration([video], 6.0)
    assert 3.5 <= video["seconds"] <= 5.0
    assert video["end_time"] - video["start_time"] == video["seconds"]


def test_shaving_terminates_when_speech_holds_every_cut_point():
    """One utterance that holds every cut point must retire, not spin the shave forever."""
    # The measured utterance runs from before the minimum hold to a hair inside the end:
    # closer than the timeline's microsecond, so every speech-safe shave it allows rounds
    # straight back to the duration the carrier already has.
    spoken = {
        "asset_id": "toast",
        "kind": "video",
        "seconds": 12.0,
        "start_time": 0.0,
        "end_time": 12.0,
        "raw_seconds": 12.0,
        "speech_regions": [[1.0, 12.0 - 3e-7]],
    }
    stills = [
        {"asset_id": "left", "kind": "image", "seconds": 6.0, "start_time": 0.0, "end_time": 6.0},
        {"asset_id": "right", "kind": "image", "seconds": 6.0, "start_time": 0.0, "end_time": 6.0},
    ]

    with _must_finish(20.0):
        shaved = shave_content_duration([spoken, *stills], 15.0)

    assert spoken["seconds"] == 12.0, "no cut point in the utterance may be moved"
    assert [c["seconds"] for c in stills] == [3.5, 3.5], "the shavable holds still go to minimum"
    assert shaved == 10, "only real reductions count; the held carrier never shaved"


def test_speech_spanning_a_live_stitch_join_uses_the_stitched_clock():
    from immich_memories.analysis.clips.speech import resolve_speech_cuts
    from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry

    material = LiveRenderMaterial(
        (
            LiveSourceEntry("a", "va", 0, 0, 3),
            LiveSourceEntry("b", "vb", 2, 1, 4),
        )
    )
    carrier = {
        "asset_id": "a",
        "kind": "live-motion",
        "seconds": 4.0,
        "raw_seconds": 6.0,
        "live_material": material.as_dict(),
    }
    speech = {"va": [(2.0, 3.0)], "vb": [(1.0, 3.0)]}
    resolved = resolve_speech_cuts([carrier], speech.__getitem__, buffer=0.08)[0]
    assert resolved["seconds"] == 5.08  # vb's 3s maps to 5s in the stitched movie.
    assert resolved["speech_regions"] == [[1.92, 5.08]]
    assert resolved["end_time"] == resolved["seconds"]
    assert carrier["seconds"] == 4.0


def test_fitting_drops_an_indivisible_utterance_instead_of_cutting_it():
    from immich_memories.analysis.selection.trim import trim_to_timing_budget

    carriers = [
        {"asset_id": "speech", "seconds": 8, "speech_regions": [[0, 8]], "story_weight": "minor"},
        {"asset_id": "photo", "seconds": 4, "story_weight": "dominant"},
    ]
    kept, dropped = trim_to_timing_budget(carriers, lambda _: 10, 3.5)
    assert [c["asset_id"] for c in kept] == ["photo"]
    assert [c["asset_id"] for c in dropped] == ["speech"]


def test_short_video_contributes_its_actual_duration_to_minimum_fit():
    from immich_memories.analysis.selection.trim import trim_to_timing_budget

    carriers = [{"asset_id": str(i), "seconds": 2.0} for i in range(3)]
    kept, dropped = trim_to_timing_budget(carriers, lambda _: 6, 3.5)
    assert kept == carriers
    assert dropped == []


def test_a_source_that_cannot_be_measured_keeps_its_interval_and_does_not_poison_others(
    caplog,
):
    """Speech protection is a refinement: one unmeasurable source degrades alone."""
    from immich_memories.analysis.clips.speech import resolve_speech_cuts
    from immich_memories.speech.facts import SpeechMeasurementUnavailable

    def regions_for(asset_id):
        if asset_id == "broken":
            raise SpeechMeasurementUnavailable("playback unavailable")
        return [(4.0, 8.0)]

    carriers = [
        {"asset_id": "broken", "kind": "video", "seconds": 6.0, "raw_seconds": 10.0},
        {"asset_id": "fine", "kind": "video", "seconds": 6.0, "raw_seconds": 10.0},
    ]
    with caplog.at_level(logging.WARNING, logger="immich_memories.analysis.clips.speech"):
        resolved = resolve_speech_cuts(carriers, regions_for, buffer=0.08)

    assert any("broken" in record.message for record in caplog.records), (
        "the run must say which source could not be speech-measured and why"
    )
    broken = resolved[0]
    assert broken["seconds"] == 6.0, "an unmeasurable source must keep the selected interval"
    assert "speech_regions" not in broken, "no regions were measured; none may be invented"
    fine = resolved[1]
    assert fine["speech_regions"] == [[3.92, 8.08]], (
        "one unavailable carrier must not disable protection for the others"
    )


def test_an_unmeasurable_live_motion_member_keeps_the_carrier_unchanged():
    from immich_memories.analysis.clips.speech import resolve_speech_cuts
    from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
    from immich_memories.speech.facts import SpeechMeasurementUnavailable

    material = LiveRenderMaterial(
        (
            LiveSourceEntry("a", "va", 0, 0, 3),
            LiveSourceEntry("b", "vb", 2, 1, 4),
        )
    )
    carrier = {
        "asset_id": "a",
        "kind": "live-motion",
        "seconds": 4.0,
        "raw_seconds": 6.0,
        "live_material": material.as_dict(),
    }

    def regions_for(video_id):
        if video_id == "vb":
            raise SpeechMeasurementUnavailable("audio extraction failed")
        return [(2.0, 3.0)]

    resolved = resolve_speech_cuts([carrier], regions_for, buffer=0.08)
    assert resolved[0]["seconds"] == 4.0
    assert "speech_regions" not in resolved[0]


def test_speech_facts_transport_and_decode_failures_are_unavailable(tmp_path):
    """Playback transport and audio-extraction failures degrade, not abort."""
    import httpx

    from immich_memories.config.models.analysis import SpeechConfig
    from immich_memories.speech.facts import SpeechFacts, SpeechMeasurementUnavailable
    from tests.conftest import make_asset

    config = SpeechConfig()
    assets = {"v": make_asset("v")}

    def stub_detector():
        return type("Stub", (), {"detect": staticmethod(lambda *_a, **_k: [])})()

    def failing_fetch(asset_id, path):
        raise httpx.ConnectError("server down")

    facts = SpeechFacts(assets=assets, store=annotation_store(), fetch=failing_fetch, config=config)
    facts.detector = stub_detector()
    with pytest.raises(SpeechMeasurementUnavailable):
        facts("v")

    facts = SpeechFacts(
        assets=assets, store=annotation_store(), fetch=lambda _id, _path: None, config=config
    )
    facts.detector = stub_detector()
    with pytest.raises(SpeechMeasurementUnavailable):
        facts("v")


def test_a_changed_source_retires_its_banked_speech_and_is_measured_again(tmp_path):
    """The bank answers for the source it measured, and only for that exact source."""
    import subprocess

    from immich_memories.config.models.analysis import SpeechConfig
    from immich_memories.speech.facts import SpeechFacts
    from tests.conftest import make_asset

    config = SpeechConfig()
    assets = {"v": make_asset("v")}
    silent = tmp_path / "silent.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=0.3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-t",
            "0.3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-y",
            str(silent),
        ],
        check=True,
        capture_output=True,
    )
    fetched = []

    def speech_facts():
        return SpeechFacts(
            assets=assets,
            store=annotation_store(),
            # WHY: Immich playback is the one boundary replaced; the probe, the audio
            # extraction and the detector all run for real on the file below.
            fetch=lambda asset_id, path: (
                fetched.append(asset_id) or path.write_bytes(silent.read_bytes())
            ),
            config=config,
        )

    first_cut = speech_facts()
    assert first_cut("v") == [], "the silent source measures no speech regions"
    assert fetched == ["v"]
    # The cut's speech pass banks what it measured as it ends.
    first_cut.flush()

    # A second run reads the measured answer instead of measuring it again...
    assert speech_facts()("v") == []
    assert fetched == ["v"]

    # ...and "no speech" is an answer, not the absence of one: only a changed source
    # retires the row, exactly as it retires a caption.
    assets["v"] = assets["v"].model_copy(update={"duration_seconds": 9.5})
    assert speech_facts()("v") == []
    assert fetched == ["v", "v"]


def test_music_fraction_is_measured_beside_speech_and_then_banked(monkeypatch):
    """#1951: the fallback route measures and banks a music/singing share too."""
    from immich_memories.config.models.analysis import SpeechConfig
    from immich_memories.speech.facts import SpeechFacts
    from tests.conftest import make_asset

    config = SpeechConfig()
    assets = {"v": make_asset("v")}
    measured = 0

    def measure(asset_id):
        nonlocal measured
        measured += 1
        return [], 0.8

    def speech_facts(measure_fn=measure):
        return SpeechFacts(
            assets=assets,
            store=annotation_store(),
            fetch=lambda _id, _path: None,
            config=config,
            measure=measure_fn,
        )

    # WHY: an older install saved this song as a sentence as well as music.
    with monkeypatch.context() as old:
        old.setattr("immich_memories.speech.facts.METHOD", "firered-aed-utterances-v2")
        before = speech_facts(measure_fn=lambda _: ([(0.0, 2.0)], 0.8))
        before("v")
        before.flush()

    first_cut = speech_facts()
    assert first_cut("v") == []
    assert first_cut.music_for("v") == 0.8
    first_cut.flush()
    assert measured == 1

    # A second cut reads the banked music fraction instead of measuring again.
    def fails(asset_id):
        raise AssertionError("should not measure a banked clip again")

    second_cut = speech_facts(measure_fn=fails)
    second_cut("v")
    assert second_cut.music_for("v") == 0.8
    assert measured == 1


def test_real_planner_budgets_video_lengths_and_fits_after_speech_detection(tmp_path):
    from dataclasses import replace

    from immich_memories.analysis.clips.speech import resolve_speech_cuts
    from immich_memories.analysis.structure.planner import plan_structure
    from immich_memories.api.models import AssetType
    from immich_memories.processing.editorial_timing import build_editorial_timing_policy
    from tests.test_editorial_duration_planner_integration import source
    from tests.test_editorial_timing import _ports

    captured = source(tmp_path, seconds=60, pictures=50)
    captured = replace(
        captured,
        assets={
            key: asset.model_copy(update={"type": AssetType.VIDEO, "duration_seconds": 12.0})
            for key, asset in captured.assets.items()
        },
    )
    timing = build_editorial_timing_policy(
        config=captured.config,
        target_seconds=60,
        memory_type=captured.case.product,
        transition="cut",
    )
    calls = []

    def speech(carriers):
        calls.append([dict(c) for c in carriers])
        return resolve_speech_cuts(carriers, lambda _: [(4.0, 8.0)], buffer=0.08)

    plan = plan_structure(
        replace(captured, render_timing=timing), replace(_ports(), resolve_speech=speech)
    ).plan
    assert calls and all(c["seconds"] == 6.0 for c in calls[0])
    assert len(calls[0]) == 9  # 54 seconds funds nine six-second videos.
    assert sum(c["seconds"] for c in plan["carriers"]) <= 54.0
    for carrier in plan["carriers"]:
        assert carrier["end_time"] - carrier["start_time"] == carrier["seconds"]
        assert carrier["end_time"] <= 3.92 or carrier["end_time"] >= 8.08


def test_speech_expanding_to_the_end_of_a_measured_live_burst_stays_inside_it():
    """A measured stitch has no round duration; the cut it keeps must still certify."""
    from immich_memories.analysis.clips.speech import resolve_speech_cuts
    from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry

    # Content-aligned joins (#1023) leave a repeating tail: 5.733666666666667s stitched.
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("a", "va", 0.0, 0.0, 3.733666666666667),
            LiveSourceEntry("b", "vb", 2.0, 1.0, 3.0),
        )
    )
    carrier = {
        "asset_id": "a",
        "kind": "live-motion",
        "seconds": round(material.duration_seconds, 2),
        "raw_seconds": round(material.duration_seconds, 2),
        "live_material": material.as_dict(),
    }

    # Speech runs through the whole burst, so the cut expands to the end of the material.
    resolved = resolve_speech_cuts([carrier], lambda _: [(0.0, 9.0)], buffer=0.08)[0]

    assert resolved["end_time"] <= material.duration_seconds, (
        "the timeline grid may not push a hold past the material it was fitted to"
    )
    assert material.selected_interval(
        resolved["seconds"],
        start=resolved["start_time"],
        end=resolved["end_time"],
        raw_seconds=resolved["raw_seconds"],
    ) == (0.0, material.duration_seconds), (
        "the renderer must accept the interval the speech pass kept"
    )


def test_a_breath_between_two_speakers_is_not_a_cut_point():
    """A conversation runs to its end: the 0.2 s turn between lines is not a pause (#1950)."""
    from immich_memories.analysis.clips.speech import resolve_speech_cuts

    exchange = [(0.83, 2.07), (2.28, 3.7), (3.92, 6.76)]
    talk = {"kind": "video", "asset_id": "talk", "seconds": 6.0, "raw_seconds": 6.76}
    still = {"kind": "image", "asset_id": "view", "seconds": 6.0}

    [talk] = resolve_speech_cuts([talk], lambda _asset: exchange, buffer=0.08)
    shave_content_duration([talk, still], 9.0)

    assert talk["seconds"] == pytest.approx(6.76), "the answer stays with the question"


def test_live_motion_music_fraction_weights_by_segment_duration():
    """#1951: the stitch's own companions carry the music signal, not the kept still."""
    from immich_memories.analysis.runtime.ports import _live_motion_music_fraction
    from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry

    material = LiveRenderMaterial(
        (
            LiveSourceEntry("a", "va", 0, 0, 3),  # 3 s, no music
            LiveSourceEntry("b", "vb", 1, 0, 1),  # 1 s, all music
        )
    )
    carrier = {"live_material": material.as_dict()}
    fractions = {"va": 0.0, "vb": 1.0}

    fraction = _live_motion_music_fraction(carrier, fractions.__getitem__)

    assert fraction == pytest.approx(0.25)  # (3*0 + 1*1) / 4


def test_tag_music_sets_the_flag_by_kind_and_threshold():
    """#1951: only video/live-motion carriers are tagged; everything else passes through."""
    from immich_memories.analysis.runtime.ports import _tag_music
    from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry

    material = LiveRenderMaterial((LiveSourceEntry("a", "va", 0, 0, 1),))
    carriers = [
        {"kind": "video", "asset_id": "loud"},
        {"kind": "video", "asset_id": "quiet"},
        {"kind": "live-motion", "live_material": material.as_dict()},
        {"kind": "image", "asset_id": "still"},
    ]
    music_for = {"loud": 0.9, "quiet": 0.1, "va": 0.9}.get

    _tag_music(carriers, lambda asset_id: music_for(asset_id, 0.0))

    assert [c.get("has_music") for c in carriers] == [True, False, True, None]


def test_a_crowd_heard_all_along_does_not_hold_the_cut_to_its_longest():
    """Measured on a finish-line clip: the PA and the crowd read as speech for 17 s. That is
    not one exchange to keep whole; the window stays where it was and the shave still works."""
    from immich_memories.analysis.clips.speech import resolve_speech_cuts

    crowd = [(0.0, 1.7), (3.5, 3.8), (4.0, 9.4), (9.9, 12.1), (12.4, 17.3)]
    clip = {
        "kind": "video",
        "asset_id": "caravan",
        "seconds": 6.0,
        "raw_seconds": 17.33,
        "start_time": 10.0,
        "end_time": 16.0,
    }

    [clip] = resolve_speech_cuts([clip], lambda _asset: crowd, buffer=0.08)

    assert clip["start_time"] >= 9.8, "the window is not dragged back across the whole crowd"
    assert clip["seconds"] <= 8.0


def test_a_sound_heard_as_one_endless_line_does_not_drag_the_window_back():
    """Measured on a 49 s clip: the detector heard one unbroken 'utterance' from 9 s to 32 s.
    No sentence runs 23 s; the window chosen at 30.5 s stays there."""
    from immich_memories.analysis.clips.speech import resolve_speech_cuts

    clip = {
        "kind": "video",
        "asset_id": "music",
        "seconds": 6.0,
        "raw_seconds": 49.2,
        "start_time": 30.5,
        "end_time": 36.5,
    }

    [clip] = resolve_speech_cuts([clip], lambda _asset: [(9.34, 32.1)], buffer=0.08)

    assert clip["start_time"] == 30.5
