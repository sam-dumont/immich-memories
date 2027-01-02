"""A film plays on the music recorded in its own videos.

The film's videos are heard at their own moment and play on under the photos after them. Where
they don't reach, the other videos of those days fill in, a few at a time. The film is planned
on these recordings before it is drawn, so its cuts can land on their beats, and the soundtrack
is cut to the drawn film afterwards. It needs no music model and no GPU.

`audio.recorded_soundtrack` decides what plays when and `audio.recorded_mix` makes the sound.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.audio.recorded_soundtrack import (
    REPEATED_SHARE,
    FilmShot,
    Piece,
    Recording,
    far_from_music,
    film_shots,
    lay_out_recordings,
)
from immich_memories.music_choice import plays_recordings

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.film_timeline import ShotTimes

logger = logging.getLogger(__name__)

# How many videos are listened to for one film, those it shows included.
_MOST_RECORDINGS = 24


@dataclass
class RecordedMusic:
    """The recordings a film plays on, and where each of its videos is shown from."""

    shots: dict[str, float]  # shot -> when it was taken, in seconds
    videos: dict[str, float]  # video -> the second it is shown from
    recordings: list[Recording] = field(default_factory=list)
    files: dict[str, Path] = field(default_factory=dict)

    def pieces(
        self, shown: Mapping[str, tuple[float, float]], seconds: float
    ) -> list[Piece] | None:
        """What plays when, for shots at these times."""
        shots = film_shots(shown, self.shots, self.videos, seconds)
        return self._laid(shots, 0.0) or self._laid(shots, REPEATED_SHARE)

    def covers(self, shots: Sequence[FilmShot]) -> bool:
        """Whether nothing has to be heard twice."""
        return self._laid(shots, 0.0) is not None

    def _laid(self, shots: Sequence[FilmShot], repeated: float) -> list[Piece] | None:
        return lay_out_recordings(shots, self.recordings, repeated)


def _performance(params: GenerationParams, shown: ShotTimes, seconds: float) -> bool:
    """A performance has to fill most of the film. Music alone could be a radio at a party."""
    from immich_memories.cache.embedding_cache import HeadFactStore
    from immich_memories.db import opened_store
    from immich_memories.triage.activity import ACTIVITY_HEAD

    version = params.config.editorial.active_head_versions.get(ACTIVITY_HEAD)
    store = opened_store(params.config)
    if store is None or not version:
        return False
    bank = HeadFactStore(store)
    facts = bank.facts_for(list(shown), head=ACTIVITY_HEAD, version=version)
    # A shared screen divides its time between its pictures. A fade belongs to the next
    # shot from the middle of the join, where the layout says that shot cuts in.
    sharing = Counter(start for start, _ in shown.values())
    starts = sorted(sharing)
    ends = dict(zip(starts, [*starts[1:], seconds], strict=True))
    performing = 0.0
    for name, fact in facts.items():
        if fact.label == "performing":
            start, held = shown[name]
            performing += min(held, ends[start] - start) / sharing[start]
    return performing > seconds / 2


def _distinct_music(recordings: Sequence[Recording], pieces: Sequence[Piece]) -> float:
    """A video always keeps its own sound, even during applause. Count only music, once."""
    spans = {recording.name: recording.music for recording in recordings}
    played: dict[str, float] = {}
    seconds = 0.0
    for piece in sorted(pieces, key=lambda part: part.source):
        start = max(piece.source, played.get(piece.recording, 0.0))
        end = piece.source + piece.seconds
        for left, right in spans[piece.recording]:
            seconds += max(0.0, min(end, right) - max(start, left))
        played[piece.recording] = max(start, end)
    return seconds


def recorded_music(
    params: GenerationParams, planned: ShotTimes, seconds: float, directory: Path
) -> RecordedMusic | None:
    """The recordings that can carry this film; None where a song should."""
    asked = params.recorded_music
    if asked is None:
        asked = plays_recordings(None, params.config.audio.soundtrack)
    if asked is False or not params.original_audio or params.client is None:
        return None
    assets = {clip.asset.id: clip.asset for clip in params.clips}
    shown = {name: times for name, times in planned.items() if name in assets}
    if not shown or (asked is None and not _performance(params, shown, seconds)):
        return None
    music = _collect_recordings(params, assets, shown, seconds, directory)
    pieces = music.pieces(shown, seconds)
    if (
        asked is None
        and pieces
        and _distinct_music(music.recordings, pieces) < seconds * (1 - REPEATED_SHARE)
    ):
        pieces = None
    heard = sum(recording.seconds for recording in music.recordings)
    logger.info(
        "%.0f s of music recorded there in %d videos, %d of them not in the film, for %.0f s of film: %s",
        heard,
        len(music.recordings),
        len(music.recordings) - len(music.videos),
        seconds,
        "it plays on them" if pieces else "too little, so it gets a song",
    )
    return music if pieces else None


def _collect_recordings(
    params: GenerationParams,
    assets: Mapping[str, Asset],
    shown: ShotTimes,
    seconds: float,
    directory: Path,
) -> RecordedMusic:
    music = RecordedMusic(
        {name: assets[name].local_taken_at.timestamp() for name in shown},
        {name: params.clip_segments.get(name, (0.0, 0.0))[0] for name in _videos(params, shown)},
    )
    listener = _Listener(params, directory)
    for name in list(music.videos):
        if not listener.adds(assets[name], music):
            # No sound, or no copy to be had: another recording plays under it, as under a photo.
            del music.videos[name]
    shots = film_shots(shown, music.shots, music.videos, seconds)
    others = _others(params, music, assets, shown)
    _near_lonely_photos(music, shots, others, listener)
    while others and len(music.recordings) < _MOST_RECORDINGS and not music.covers(shots):
        listener.adds(others.pop(0), music)
    return music


def _near_lonely_photos(
    music: RecordedMusic, shots: Sequence[FilmShot], others: list[Asset], listener: _Listener
) -> None:
    """For photos of a band the film has no video of: the recording closest to them, if any."""
    while len(music.recordings) < _MOST_RECORDINGS:
        nearer = [
            (abs(asset.local_taken_at.timestamp() - taken), at)
            for taken, nearest in far_from_music(shots, music.recordings)
            for at, asset in enumerate(others)
            if abs(asset.local_taken_at.timestamp() - taken) < nearest
        ]
        if not nearer:
            return
        listener.adds(others.pop(min(nearer)[1]), music)


def _videos(params: GenerationParams, shown: Mapping[str, object]) -> list[str]:
    """The film's shots that play as video with the sound of the place."""
    from immich_memories.api.models import AssetType

    drawn = {each.asset_id: each for each in params.editorial_selections}
    videos = []
    for clip in params.clips:
        chosen = drawn.get(clip.asset.id)
        moving = chosen is None or (chosen.render_mode != "still" and not chosen.sound_off)
        if clip.asset.id in shown and clip.asset.type == AssetType.VIDEO and moving:
            videos.append(clip.asset.id)
    return videos


def _others(
    params: GenerationParams,
    music: RecordedMusic,
    assets: Mapping[str, Asset],
    shown: Mapping[str, object],
) -> list[Asset]:
    """Videos of the film's days that it doesn't show, nearest to one of its shots first."""
    from datetime import datetime, time

    from immich_memories.analysis.corpus.name_filter import (
        edited_export_suspect,
        not_on_the_timeline,
    )
    from immich_memories.timeperiod import DateRange

    assert params.client is not None
    excluded = _excluded(params.editorial_attempt_dir)
    days = {assets[name].local_taken_at.date() for name in shown}
    window = DateRange(datetime.combine(min(days), time.min), datetime.combine(max(days), time.max))
    found = params.client.get_videos_for_date_range(window)
    usable = [
        asset
        for asset in found
        if asset.local_taken_at.date() in days
        and asset.id not in music.videos
        and asset.id not in excluded
        and not edited_export_suspect(asset)
        and not not_on_the_timeline(asset)
    ]
    usable.sort(
        key=lambda asset: min(
            abs(asset.local_taken_at.timestamp() - at) for at in music.shots.values()
        )
    )
    return usable


def _excluded(attempt: Path | None) -> set[str]:
    """What the owner kept out of this film (``--exclude``): it isn't heard in it either."""
    from immich_memories.analysis.sources.snapshot import SNAPSHOT_NAME

    if attempt is None or not (path := attempt / SNAPSHOT_NAME).exists():
        return set()
    return set(json.loads(path.read_text()).get("owner_excluded_asset_ids") or ())


class _Listener:
    """Fetches a video's playback copy and hears where it has music."""

    def __init__(self, params: GenerationParams, directory: Path) -> None:
        from immich_memories.speech.fireredvad import FireRedSpeechDetector

        assert params.client is not None
        self.client, self.directory = params.client, directory
        self.detector = FireRedSpeechDetector()

    def adds(self, asset: Asset, music: RecordedMusic) -> bool:
        """Add this video's sound to ``music``; False when it can't be fetched or has none."""
        from immich_memories.speech.vad import VAD_SAMPLE_RATE, extract_audio_16k

        path = self.directory / f"{asset.id}.mp4"
        try:
            self.client.download_playback(asset.id, path)
        except Exception as error:  # WHY: a recording that can't be had costs the film no more
            logger.debug("A recording could not be fetched: %s", type(error).__name__)
            return False
        audio = extract_audio_16k(path)
        if audio is None:
            return False
        stretches = self.detector.music_stretches(audio, VAD_SAMPLE_RATE)
        spans = tuple((each.start, each.end) for each in stretches)
        music.recordings.append(Recording(asset.id, asset.local_taken_at.timestamp(), spans))
        music.files[asset.id] = path
        return True


def recorded_beats(
    music: RecordedMusic, planned: ShotTimes, seconds: float
) -> tuple[tuple[float, ...], float]:
    """The beats of the recordings as the film plays them, and the usual beat's length.

    A recording starts where its video does, so that cut goes on a beat of the one before, if
    it has any, and its own beats count from there.
    """
    from statistics import median

    from immich_memories.audio.beat_grid import music_beats

    grids = {name: music_beats(path) for name, path in music.files.items()}
    beats: list[float] = []
    at = 0.0
    for piece in music.pieces(planned, seconds) or ():
        own, _ = grids[piece.recording]
        start = min(
            (beat for beat in beats[-8:] if abs(beat - at) < 0.5),
            key=lambda beat: abs(beat - at),
            default=at,
        )
        beats = [beat for beat in beats if beat < start - 0.05]
        beats.append(start)
        # One more beat than it needs, for the next cut to choose from.
        until = piece.source + piece.seconds + 0.5
        beats += [start + beat - piece.source for beat in own if piece.source + 0.05 < beat < until]
        at += piece.seconds
    periods = [period for _, period in grids.values() if period > 0]
    if not periods:
        return (), 0.0
    return tuple(beat for beat in beats if 0 < beat < seconds), median(periods)


def cut_to_film(
    music: RecordedMusic, film: Path, shown: ShotTimes, seconds: float, ending: float, output: Path
) -> Path:
    """The soundtrack of the drawn film: every video in step with its own sound."""
    from immich_memories.audio.recorded_mix import heard_from, mix_recordings

    played = replace(music, videos=music.videos.copy())
    kept = {name: times for name, times in shown.items() if name in music.shots}
    for name, started in music.videos.items():
        if name in kept:
            at = heard_from(music.files[name], film, *kept[name])
            played.videos[name] = started if at is None else at
    pieces = played.pieces(kept, seconds)
    if pieces is None:
        raise ValueError("The recordings no longer cover the film as it was drawn")
    order = {name: index + 1 for index, name in enumerate(music.files)}
    at = 0.0
    for piece in pieces:
        logger.info(
            "Recording %d plays from %.1f to %.1f s of the film, from its second %.1f",
            order[piece.recording],
            at,
            at + piece.seconds,
            piece.source,
        )
        at += piece.seconds
    return mix_recordings(pieces, music.files, output, ending)
