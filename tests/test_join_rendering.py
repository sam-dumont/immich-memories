"""Each join kind renders to frames, sound and caption room the same way everywhere.

A fade shares its length between two clips; a long fade shares twice that; a dip
takes the outgoing clip down to the film's fade colour and the next one up from it,
one after the other, so it shares nothing and the film keeps its length.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.mixer import music_mute_windows
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.clip_caption import caption_frame_windows
from immich_memories.processing.split_edits import sound_joins
from immich_memories.processing.streaming_assembler import _sequence_frame_counts
from immich_memories.processing.streaming_audio import (
    _build_merge_graph,
    _dip_seconds,
    _edge_fades,
    _Segment,
)
from immich_memories.processing.streaming_frame_blender import FrameBlender, solid_frame


class _Sink:
    def __init__(self) -> None:
        self.frames: list[np.ndarray] = []

    def write_frame(self, frame: np.ndarray) -> None:
        self.frames.append(frame.copy())


def _segments(count: int) -> list[_Segment]:
    return [_Segment(Path(f"/w/segment_{i}.wav")) for i in range(count)]


def _clips(*seconds: float, music: bool = False) -> list[AssemblyClip]:
    return [AssemblyClip(Path(f"/c/{i}.mp4"), s, has_music=music) for i, s in enumerate(seconds)]


def test_a_dip_falls_to_the_colour_and_rises_out_of_it() -> None:
    sink = _Sink()
    blender = FrameBlender(sink, 4, 4, dip_color="white")
    grey = np.full((4, 4, 3), 100, dtype=np.uint8)

    blender.emit_dip(iter([grey] * 4), 4, rising=False)
    blender.emit_dip(iter([grey] * 4), 4, rising=True)

    levels = [int(frame[0, 0, 0]) for frame in sink.frames]
    assert levels == sorted(levels[:4]) + sorted(levels[4:], reverse=True)
    assert levels[3] == 255  # the bottom of the dip is the colour itself
    assert levels[-1] == 100  # and the clip comes back whole


@pytest.mark.parametrize(
    "transfer, luma",
    [(None, 940), ("hlg", 721), ("pq", 573)],
)
def test_white_lands_where_a_title_cards_white_lands_in_each_transfer(transfer, luma) -> None:
    ref = np.zeros(6 * 4 * 3 // 2, dtype=np.uint16)
    white = solid_frame(ref, "white", transfer)
    assert white[0] == luma and white[-1] == 512
    # P010 keeps its 10 bits at the top of each sample.
    assert solid_frame(ref, "white", transfer, semi_planar=True)[0] == luma << 6
    assert solid_frame(ref, "black", transfer)[0] == 64


def test_planar_sdr_colours_stay_in_tv_range() -> None:
    ref = np.zeros(6 * 4 * 3 // 2, dtype=np.uint8)
    assert (solid_frame(ref, "white", None)[:24] == 235).all()
    assert (solid_frame(ref, "black", None)[:24] == 16).all()
    assert (solid_frame(ref, "black", None)[24:] == 128).all()


def test_each_join_shortens_the_film_by_its_overlap_only() -> None:
    clips = _clips(2.0, 2.0, 2.0, 2.0)
    _, total = _sequence_frame_counts(clips, ["fade", "long_fade", "dip"], 30, 0.5, None)
    assert total == 4 * 60 - 15 - 30


def _joins(transitions: list[str], offsets: list[float] | None = None):
    return sound_joins(transitions, offsets or [0.0] * len(transitions), 0.5)


def test_the_sound_crossfades_over_the_same_overlap_and_dips_on_its_own() -> None:
    graph = _build_merge_graph(_segments(4), _joins(["fade", "long_fade", "dip"]))
    assert "acrossfade=ns=24000" in graph
    assert "acrossfade=ns=48000" in graph
    assert graph.count("concat") == 1
    assert _dip_seconds(["fade", "dip"], 3, 0.5) == [(0, 0), (0, 0.5), (0.5, 0)]


def test_a_j_and_an_l_blend_where_the_split_puts_them_and_a_photo_join_stays_matched() -> None:
    """#2474: a split cut blends its two sounds off the picture's join; a matched cut butts
    them with a ramp either side, so the splice does not click."""
    joins = _joins(["cut", "cut", "fade", "cut"], [-0.5, 0.0, 0.4, 0.0])
    graph = _build_merge_graph(_segments(5), joins)
    assert "[a0][a1]acrossfade=ns=4800:c1=qsin:c2=qsin" in graph
    assert "[mix0][a2]concat" in graph
    assert "[mix1][a3]acrossfade=ns=24000:c1=tri:c2=tri" in graph
    fades = _edge_fades(["cut", "cut", "fade", "cut"], joins, 0.5)
    assert fades == [(0.0, 0.0), (0.0, 0.01), (0.01, 0.0), (0.0, 0.01), (0.01, 0.0)]


def test_every_join_reads_its_clips_from_inside_the_graph() -> None:
    """#3114: FFmpeg 7 reads each `-i` file on its own thread, so a short clip
    reached end of file before the long one before it was drained, and
    `acrossfade` ended the film's sound there. A source in the graph only reads
    when the join asks it to."""
    segments = _segments(3)
    graph = _build_merge_graph(segments, _joins(["fade", "dip"]))
    assert [s.split(",")[0] for s in graph.split(";")[:3]] == [
        f"amovie={segment.path}" for segment in segments
    ]
    assert not re.search(r"\[\d+:a\]", graph), "a join must not read a command-line input"


def test_captions_and_music_windows_keep_out_of_each_join() -> None:
    clips = _clips(3.0, 3.0, 3.0, music=True)
    windows = caption_frame_windows(clips, ["long_fade", "dip"], 30, 15)
    assert windows == [(0, 60), (30, 75), (15, 90)]
    # A long fade pulls the next clip 1 s earlier; a dip moves nothing.
    assert music_mute_windows(clips, ["long_fade", "dip"], 0.5) == [(0.0, 8.0)]
