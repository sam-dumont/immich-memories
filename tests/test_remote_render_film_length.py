"""A worker's film a few percent off its planned length is the same film (#2780).

A ten-minute film of 150 clips came back at 589.1 s against the 604.0 s the preview
planned, and the whole run failed after its render. Frame rounding of every clip, card
and fade adds up on a long cut. A shorter film only warns: a lost shot fails the cut
check on its own (#3212). Only a film well past its plan fails here.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from immich_memories.generate import GenerationError
from immich_memories.generate_shot_layout import shot_layout
from immich_memories.generate_timeline import _slot_room, validate_final_duration
from immich_memories.operational_warnings import render_warning
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.remote_render import check_film_length, film_length_bounds
from tests.test_shared_slots_decided_once import (  # noqa: F401
    _client,
    _every_slot_allowed,
    _params,
    _video,
)


def _clips(count: int) -> list[AssemblyClip]:
    return [AssemblyClip(Path(), 4.0, asset_id=f"clip-{index}") for index in range(count)]


def test_a_film_within_frame_rounding_of_the_plan_passes_quietly():
    assert check_film_length(603.0, 604.0, _clips(150)) is None


def test_a_film_a_few_percent_short_passes_with_a_warning_naming_both_lengths():
    warning = check_film_length(589.133, 603.984, _clips(150))

    assert warning is not None
    assert "589.1" in warning
    assert "604.0" in warning


def test_a_film_a_few_percent_long_passes_with_a_warning():
    warning = check_film_length(618.0, 603.984, _clips(150))

    assert warning is not None
    assert "618.0" in warning


def test_a_film_far_longer_than_its_plan_fails_and_says_both_lengths():
    with pytest.raises(GenerationError, match=r"670\.0.*604\.0"):
        check_film_length(670.0, 603.984, _clips(150))


def test_a_film_far_shorter_than_its_plan_is_kept_with_a_warning():
    """Its shots were checked one by one; a short film is the same film (#3212)."""
    warning = check_film_length(540.0, 603.984, _clips(150))

    assert warning is not None
    assert "540.0" in warning and "604.0" in warning


def test_a_short_film_keeps_its_frame_rounding_floor():
    """A 3% margin on a 10 s film is a third of a second: rounding still gets its frame each."""
    assert check_film_length(9.7, 10.0, _clips(12)) is None
    assert check_film_length(8.0, 10.0, _clips(12)) is not None
    with pytest.raises(GenerationError):
        check_film_length(12.0, 10.0, _clips(12))


def test_music_made_for_the_longest_film_covers_every_film_accepted():
    """The early music take is made for the longest film the check lets through."""
    shortest, longest = film_length_bounds(603.984, _clips(150))

    assert check_film_length(longest, 603.984, _clips(150)) is not None
    assert check_film_length(shortest, 603.984, _clips(150)) is not None
    with pytest.raises(GenerationError):
        check_film_length(longest + 0.1, 603.984, _clips(150))


def _received(seconds: float, monkeypatch, *, params=None, planned: float = 603.984):
    """Check a returned 150-clip film whose preview planned 603.984 s."""
    from types import SimpleNamespace

    from immich_memories.processing import remote_render
    from immich_memories.processing.encoding_plan import OutputCodec
    from immich_memories.processing.output_canvas import resolve_output_canvas

    clips = _clips(150)
    # WHY: the preview needs a whole frozen run; the plan's length is the input here.
    monkeypatch.setattr(remote_render, "_expected_duration", lambda *_: planned)
    monkeypatch.setattr(remote_render, "_map_extra", lambda *_: 0.0)
    output = {"resolution": "1080p", "orientation": "portrait", "codec": "h265", "hdr_mode": "auto"}
    canvas = resolve_output_canvas(
        resolution="1080p", orientation="portrait", configured_resolution=(1920, 1080), clips=[]
    )
    request = {
        "plan": {"clips": [{"asset_id": c.asset_id, "start": 0.0, "end": 4.0} for c in clips]},
        "output": output | {"codec_policy": "strict"},
    }
    probe = SimpleNamespace(width=canvas.width, height=canvas.height, duration_seconds=seconds)
    plan = SimpleNamespace(container="mp4", codec=OutputCodec.H265, codec_substituted_from=None)
    params = params or SimpleNamespace(target_duration_seconds=None, timeline_plan=None)
    status = {"music_mute_windows": [(10.0, 12.0)]}
    warning, film = remote_render._validate_result(params, request, status, clips, probe, plan)
    assert film.clips == clips
    return warning


def test_the_received_film_a_few_percent_short_is_kept_with_its_warning(monkeypatch, caplog):
    warning = _received(589.133, monkeypatch)

    assert warning is not None
    shown = render_warning(warning)
    assert "589.1" in shown and "604.0" in shown
    assert shown in caplog.text


def test_the_received_film_far_shorter_than_its_plan_is_kept_with_its_warning(monkeypatch):
    warning = _received(500.0, monkeypatch)

    assert warning is not None
    assert "500.0" in render_warning(warning)


def test_the_received_film_far_longer_than_its_plan_is_refused(monkeypatch):
    with pytest.raises(GenerationError, match=r"700\.0.*604\.0"):
        _received(700.0, monkeypatch)


def test_a_film_with_shared_screens_may_run_as_long_as_one_rendered_here(tmp_path, monkeypatch):
    """Two shots on one screen play past the longer one. A film rendered here has room for
    that in its budget; the same film from a worker was refused as too long."""
    clips = [_video("a", 0), _video("b", 1), _video("c", 30), _video("d", 31)]
    params = _params(tmp_path, clips, target_duration_seconds=60.0, client=_client({}))
    here = replace(params, shot_layout=shot_layout(params))
    room = _slot_room(here)
    assert len(here.shot_layout.slots) == 2 and room > 1.0

    longest = 60.0 + room + 2.9
    validate_final_duration(here, longest)
    _received(longest, monkeypatch, params=params, planned=longest)

    with pytest.raises(GenerationError, match="exceeds duration budget"):
        _received(longest + 0.5, monkeypatch, params=params, planned=longest)
