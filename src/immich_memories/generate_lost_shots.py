"""What a render does about an Immich that goes away: wait, then say which shots it cost.

The clients do the waiting (`api/outage.py`). Here the render shares one watch with every
client it opens, and counts the shots that stayed out of reach past the limit. A shot lost to
a bad file is not counted: another try would lose it again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from immich_memories.api.outage import OutageWatch
from immich_memories.api.sync_client import SyncImmichClient
from immich_memories.operational_warnings import EFFECT_LEFT_OUT, JOINER, coded, render_warning
from immich_memories.processing.render_control import check_render_stopped
from immich_memories.progress_text import Stage
from immich_memories.progress_text import coded as coded_stage

if TYPE_CHECKING:
    from immich_memories.api.models import VideoClipInfo
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_progress import OperationalProgress
    from immich_memories.processing.assembly_config import AssemblyClip

_MISSING = "shots_missing"
_LESSENED = "shots_lessened"


@dataclass(frozen=True, slots=True)
class LostShots:
    """The shots an Immich that did not come back cost this film."""

    planned: int = 0
    # Not in the film at all.
    missing: int = 0
    # In the film with less than was chosen: a burst as its still, or without a part.
    lessened: int = 0

    def __bool__(self) -> bool:
        return bool(self.missing or self.lessened)

    def warnings(self) -> list[str]:
        """What the run record, the notice and the run's page say, as coded warnings."""
        counts = ((_MISSING, self.missing), (_LESSENED, self.lessened))
        return [coded(code, count=n, planned=self.planned) for code, n in counts if n]


def lost_shot_warnings(warnings: Iterable[str]) -> list[str]:
    """Those of a run's warnings that say Immich cost it shots."""
    return _of(warnings, _MISSING, _LESSENED)


def what_a_film_lacks(warnings: Iterable[str]) -> list[str]:
    """Those of a run's warnings that say what was planned and isn't in the film."""
    return _of(warnings, _MISSING, _LESSENED, EFFECT_LEFT_OUT)


def _of(warnings: Iterable[str], *codes: str) -> list[str]:
    return [one for one in warnings if one.startswith(tuple(f"warn.{code}?" for code in codes))]


def shots_lost_to_outage(
    clips: Sequence[VideoClipInfo], prepared: Iterable[AssemblyClip], watch: OutageWatch | None
) -> LostShots:
    """Compare the cut with what was prepared, over the files Immich never answered for."""
    unanswered = watch.unanswered if watch is not None else frozenset()
    if not unanswered:
        return LostShots(len(clips))
    kept = {clip.asset_id for clip in prepared}
    hit = [clip for clip in clips if unanswered & _files_of(clip)]
    missing = sum(clip.asset.id not in kept for clip in hit)
    return LostShots(len(clips), missing, len(hit) - missing)


def count_lost_shots(params: GenerationParams, prepared: Sequence[AssemblyClip]) -> LostShots:
    """The shots an outage cost this cut; refuses one with none left, or automation's own."""
    from immich_memories.generate import GenerationError

    lost = shots_lost_to_outage(params.clips, prepared, params.outage_watch)
    refuse_lost_shots(params, lost)
    if lost and not prepared:
        raise GenerationError(render_warning(JOINER.join(lost.warnings())))
    return lost


def _files_of(clip: VideoClipInfo) -> set[str]:
    asset = clip.asset
    named = (asset.id, asset.live_photo_video_id, *(clip.live_burst_video_ids or ()))
    return {file for file in named if file}


def refuse_lost_shots(params: GenerationParams, lost: LostShots) -> None:
    """End a film automation chose when Immich cost it shots: another night can have them all.

    A film somebody asked for is finished and says what is missing.
    """
    from immich_memories.generate import ShotsLostError

    if lost and params.chosen_by_automation:
        raise ShotsLostError(JOINER.join(lost.warnings()), lost)


@contextmanager
def riding_out_outages(params: GenerationParams) -> Iterator[None]:
    """Let everything this render reads and uploads wait for an Immich that is away."""
    watch = OutageWatch(check_stopped=check_render_stopped)
    client = params.client if isinstance(params.client, SyncImmichClient) else None
    before = client.outage_watch if client is not None else None
    params.outage_watch = watch
    if client is not None:
        client.ride_out_outages(watch)
    try:
        yield
    finally:
        if client is not None:
            client.ride_out_outages(before)


def announce_waiting(
    params: GenerationParams, operational: OperationalProgress, fraction: Callable[[], float]
) -> None:
    """Show the wait where the render shows its progress, from whichever thread is waiting."""
    if params.outage_watch is None:
        return
    report = params.progress_callback
    last = ""

    def announce(waited: int, limit: int) -> None:
        nonlocal last
        message = coded_stage(Stage.IMMICH_WAITING, waited=waited, limit=limit)
        if report is not None:
            report("download", fraction(), message)
        if message != last:
            last = message
            operational.waiting(message)

    params.outage_watch.announce = announce
