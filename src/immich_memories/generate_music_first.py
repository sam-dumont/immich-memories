"""The film's music, made before the film is drawn, so its cuts can land on the beat (#2473).

A film used to get its music after it was rendered, from the finished film's length.
Now the cut is laid out first, without reading any media (the same layout a render
worker is checked against), the music is made or chosen for that film, and its beats
are measured. Assembly then moves each join onto a beat it can reach
(`processing.beat_cuts`), locally or on a worker, and the same music is mixed into the
film once it is drawn. This replaces the head start a remote render used to give its
music (#2723): the music now comes first on every path.

A film whose layout cannot be read gets its music after the render, as before, with
its cuts where selection put them. So does a film whose music has no clear beat.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.processing.song_cues import SongCues

if TYPE_CHECKING:
    from collections.abc import Callable

    from immich_memories.generate import GenerationParams
    from immich_memories.generate_music import MusicSelection
    from immich_memories.generate_recorded_music import RecordedMusic
    from immich_memories.processing.film_timeline import ShotTimes
    from immich_memories.processing.timeline_preview import PlannedLayout

logger = logging.getLogger(__name__)

# The beat pass may lengthen the film by up to a beat: the music runs on past the
# longest film the layout allows, and the mixer fades it out with the film.
_BEAT_ROOM_SECONDS = 2.0
# Both renderers use the same stretches, up to the worker's limit for each kind.
_MAX_STRETCHES = 100
MUSIC_WORK_DIR = ".music-first"


@dataclass(frozen=True)
class FilmMusic:
    """The track a film will be mixed with, and the beats its cuts are moved onto.

    A film that plays on its own ``recorded`` music has no track yet: that is cut to the
    ``shot_times`` of the drawn film.
    """

    selection: MusicSelection
    beats: tuple[float, ...] = ()
    period: float = 0.0
    cues: SongCues = SongCues()
    recorded: RecordedMusic | None = None
    shot_times: ShotTimes = field(default_factory=dict)


def planned_film(params: GenerationParams, directory: Path):
    """The clips, longest length, frame rate, planned length and layout of the cut, before
    drawing it."""
    from immich_memories.generate_dynamic import planned_units
    from immich_memories.processing.remote_render import expected_film, planned_layout
    from immich_memories.processing.remote_render_plan import planned_cut

    params, cut = planned_cut(params)
    cut = planned_units(params, cut, directory)
    clips, longest, fps, planned = expected_film(params, cut, directory)
    return clips, longest, fps, planned, planned_layout(params, cut, clips)


def make_film_music(
    params: GenerationParams,
    run_output_dir: Path,
    report_fn: Callable[[str, float, str], None] | None = None,
) -> FilmMusic | None:
    """Make or choose the music for the film the cut will render to; None leaves it for later."""
    from immich_memories.audio.beat_grid import music_beats
    from immich_memories.audio.film_shape import biggest_moment
    from immich_memories.audio.song_map import (
        choruses,
        confirmed_bar_lines,
        mapped_beats,
        quiet_stretches,
        song_peak,
    )
    from immich_memories.generate_music import resolve_music, transition_overlap_seconds

    try:
        clips, longest, fps, planned, layout = planned_film(params, run_output_dir)
    except Exception:  # WHY: a layout that cannot be read costs the cuts their beat, not the film
        logger.warning("The film could not be laid out before drawing it; music comes after")
        logger.debug("Planned film unreadable", exc_info=True)
        return None
    work_dir = run_output_dir / MUSIC_WORK_DIR
    work_dir.mkdir(parents=True, exist_ok=True)
    if params.music_path is None and (own := _recorded(params, clips, layout, work_dir)):
        return own
    selection = resolve_music(
        config=params.config,
        music_path=params.music_path,
        no_music=params.no_music,
        assembly_clips=list(clips),
        run_output_dir=run_output_dir,
        work_dir=work_dir,
        memory_type=params.memory_type,
        report_fn=report_fn,
        transition_overlap=transition_overlap_seconds(
            params.transition, params.transition_duration
        ),
        editorial_attempt_dir=params.editorial_attempt_dir,
        video_duration=longest + _BEAT_ROOM_SECONDS,
        planned_seconds=planned,
        fps=fps,
        layout=layout,
    )
    if selection.path is None or not selection.cuts_follow:
        return FilmMusic(selection)
    if mapped := mapped_beats(selection.path):
        beats, period = mapped
    elif (song := selection.looped) and song.beats:
        beats, period = song.beats, song.period
    else:
        beats, period = music_beats(selection.path)
    if beats:
        logger.info("Music beat: %.0f BPM, %d beats to cut on", 60 / period, len(beats))
    # Classic still cuts on the beat. Both renderers take their pacing cues here.
    if not params.config.effects.enabled:
        return FilmMusic(selection, beats, period)
    # The mix starts the song with the film, so the map's seconds are the film's.
    cues = SongCues(
        bars=confirmed_bar_lines(selection.path),
        quiet=quiet_stretches(selection.path)[:_MAX_STRETCHES],
        chorus=choruses(selection.path)[:_MAX_STRETCHES],
    )
    if layout and (moment := biggest_moment(clips, params.editorial_attempt_dir)):
        peak = song_peak(selection.path, layout.joins[moment])
        if peak is not None:
            cues = replace(cues, peak=peak, moment=moment)
    return FilmMusic(selection, beats, period, _with_chapters(selection.path, layout, cues))


def _with_chapters(audio: Path, layout: PlannedLayout | None, cues: SongCues) -> SongCues:
    from immich_memories.audio.song_map import nearest_section, section_starts

    if not layout or not layout.cards:
        return cues
    starts = section_starts(audio)
    used = {cues.peak}
    chapters = []
    for asset_id, second in layout.cards.items():
        if asset_id == cues.moment:
            continue
        start = nearest_section((at for at in starts if at not in used), second)
        if start is not None:
            chapters.append((asset_id, start))
            used.add(start)
    return replace(cues, chapters=tuple(chapters))


def _recorded(params: GenerationParams, clips, layout, work_dir: Path) -> FilmMusic | None:
    """The film's own recordings when requested or chosen for a performance."""
    from immich_memories.generate_music import MusicSelection
    from immich_memories.generate_recorded_music import recorded_beats, recorded_music

    if layout is None:
        return None
    held = {clip.asset_id: clip.duration for clip in clips}
    planned = {name: (at, held[name]) for name, at in layout.joins.items() if name in held}
    try:
        recorded = recorded_music(params, planned, layout.seconds, work_dir)
        if recorded is None:
            return None
        beats, period = recorded_beats(recorded, planned, layout.seconds)
    except Exception:  # WHY: recordings that can't be read cost the film its own sound, not a song
        logger.warning("The recordings of this film could not be used: it gets a song")
        logger.debug("Recorded music failed", exc_info=True)
        return None
    return FilmMusic(MusicSelection(None), beats, period, recorded=recorded)
