"""Final generation guards for the resolved content/title timeline."""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.generate_clips import MIN_CLIP_DURATION
from immich_memories.operational_warnings import coded
from immich_memories.processing.output_contract import check_output

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.encoding_plan import EncodingPlan

logger = logging.getLogger(__name__)


# Crossfades and frame rounding move the final runtime by a fraction of a second
# per clip, so a fixed one-second budget is a tighter bound on a 150s memory made
# of 30 clips than on a 20s one. Past a point an overshoot is a planning bug
# rather than jitter, and only then is discarding a finished render the right
# answer.
_DURATION_JITTER_FLOOR = 1.0
_DURATION_JITTER_RATIO = 0.02
# A floor on the hard limit too, so short memories keep a band where an
# overshoot is reported rather than thrown away.
_DURATION_HARD_FLOOR = 3.0
_DURATION_HARD_RATIO = 0.05


def _duration_limits(target: float) -> tuple[float, float]:
    """Return the tolerated limit and the limit past which we refuse the render."""
    tolerated = target + max(_DURATION_JITTER_FLOOR, target * _DURATION_JITTER_RATIO)
    return tolerated, target + max(_DURATION_HARD_FLOOR, target * _DURATION_HARD_RATIO)


def validate_final_duration(
    params: GenerationParams, actual_duration: float, map_extra_seconds: float = 0.0
) -> str | None:
    """Check a render against its runtime budget.

    Returns a warning for an overshoot worth reporting, or None. Raises only
    when the artifact is far enough over that it indicates a planning fault --
    a finished render is expensive, and throwing one away for jitter costs the
    whole run. `map_extra_seconds` is the map time past the regular cards and title
    (see processing/film_timeline): it goes on top of the requested length.
    """
    target = params.target_duration_seconds
    if target is None:
        return None

    budget = target
    plan = params.timeline_plan
    if (
        plan is not None
        # WHY: a capped plan still spends divider_duration * max_dividers on top
        # of the plain target, same as "all" — the soft max must cover it too,
        # or a capped year film trips the hard-limit check on its own dividers (#2075).
        and plan.divider_policy in ("all", "capped")
        and plan.eligible_dividers > 0
        and plan.soft_max_duration is not None
    ):
        budget = plan.soft_max_duration

    budget += max(0.0, map_extra_seconds)
    # Cuts moved onto the music's beat may run the film up to a beat long (#2473).
    budget += max(0.0, params.beat_period)
    budget += _slot_room(params)
    tolerated, hard_limit = _duration_limits(budget)
    if actual_duration > hard_limit:
        from immich_memories.generate import GenerationError

        raise GenerationError(
            f"Final artifact exceeds duration budget: {actual_duration:.1f}s > {hard_limit:.1f}s"
        )
    if actual_duration > tolerated:
        return coded(
            "film_over_budget",
            actual=f"{actual_duration:.1f}",
            budget=f"{budget:.1f}",
            over=f"{actual_duration - budget:.1f}",
        )
    return None


def _sample_for_minimum_duration(
    clips: list[AssemblyClip],
    budget: float,
) -> list[AssemblyClip]:
    """Evenly sample a long selection so clips do not become unusably short."""
    max_clip_count = max(1, int(budget // MIN_CLIP_DURATION))
    if len(clips) <= max_clip_count:
        return clips
    if max_clip_count == 1:
        return [clips[len(clips) // 2]]
    last_index = len(clips) - 1
    indices = [round(i * last_index / (max_clip_count - 1)) for i in range(max_clip_count)]
    return [clips[index] for index in indices]


def _assert_bound_membership(
    binding: dict, assembly_clips: list[AssemblyClip], departed: tuple[str, ...] = ()
) -> None:
    """Name exactly how a bound selection changed, instead of a bare mismatch.

    Only a source that preparation saw leave the film may be missing (#2679).
    """
    from collections import Counter

    from immich_memories.processing.editorial_timing import read_editorial_timeline

    read_editorial_timeline(binding)
    expected = [key for key in binding["source_ids"] if key not in departed]
    actual = [clip.asset_id for clip in assembly_clips]
    if actual != expected:
        missing = [key for key in expected if key not in actual]
        extra = [key for key in actual if key not in expected]
        duplicated = [key for key, count in Counter(actual).items() if count > 1]
        order_changed = not (missing or extra or duplicated)
        raise ValueError(
            "Editorial selected content changed before assembly: "
            f"missing={missing}; extra={extra}; duplicated={duplicated}; "
            f"order_changed={order_changed}"
        )


def _plays_certified_motion(
    source, assembly_clips: list[AssemblyClip], departed: tuple[str, ...]
) -> bool:
    """Whether a certified Live source plays its exact certified interval.

    False for one that left the film or plays as its still (#2679): neither has a
    certified interval left to hold.
    """
    from immich_memories.processing.editorial_live_render import validate_editorial_live_clip

    asset_id = source.asset.id
    validate_editorial_live_clip(source)
    matches = [clip for clip in assembly_clips if clip.asset_id == asset_id]
    if not matches and asset_id in departed:
        return False
    if len(matches) != 1:
        raise ValueError("Certified editorial Live source was lost or duplicated before assembly")
    if matches[0].is_photo:
        return False
    assert source.editorial_live_manifest is not None
    start, end = source.editorial_live_manifest["selected_interval"]
    rendered = matches[0]
    if (
        isinstance(rendered.duration, bool)
        or not math.isfinite(rendered.duration)
        or rendered.duration != end - start
        or rendered.input_seek != start
    ):
        raise ValueError("Certified editorial Live interval changed before assembly")
    return True


def with_departed_sources(
    params: GenerationParams, prepared: list[AssemblyClip]
) -> GenerationParams:
    """The parameters that expect gone each selected source preparation let go (#2679).

    The caller that prepared the sources records them here, on the parameters it checks
    the cut with. Preparation used to write them on whatever parameters it was handed,
    and a copy of the parameters lost them, so the film failed for a source that had
    rightly left it (#3140).
    """
    kept = {clip.asset_id for clip in prepared}
    gone = tuple(clip.asset.id for clip in params.clips if clip.asset.id not in kept)
    return replace(params, departed_sources=gone)


def validate_certified_content(
    params: GenerationParams, assembly_clips: list[AssemblyClip]
) -> set[str]:
    """Preserve bound selection membership and every certified Live interval.

    Returns the certified sources that still play their certified interval.
    """
    departed = params.departed_sources
    if params.editorial_render_timing is not None:
        _assert_bound_membership(params.editorial_render_timing, assembly_clips, departed)

    certified = [clip for clip in params.clips if clip.editorial_live_manifest is not None]
    if len({clip.asset.id for clip in certified}) != len(certified):
        raise ValueError("Certified editorial Live source is duplicated in the render request")
    return {
        source.asset.id
        for source in certified
        if _plays_certified_motion(source, assembly_clips, departed)
    }


def _screen_seconds(params: GenerationParams, clips: list[AssemblyClip]) -> float:
    """The seconds the cut's shots hold: shots that share a slot count once (#2468).

    What the slot adds for its motion and for looking at every picture in it is not counted:
    it comes on top of the film (`_slot_room`), and no shot is shortened to pay for it.
    """
    if params.shot_layout is None:
        return sum(clip.duration for clip in clips)
    return params.shot_layout.screen_seconds((clip.asset_id, clip.duration) for clip in clips)


def _slot_room(params: GenerationParams) -> float:
    """Seconds the film's shared slots can run past their longest shots."""
    if params.shot_layout is None or not params.shot_layout.slots:
        return 0.0
    from immich_memories.processing.slot_timing import longest_slots

    lengths = longest_slots(params.shot_layout.slots, params.transition_duration)
    return sum(seconds - slot.seconds for slot, seconds in lengths.items())


def _trim_around_certified(
    params: GenerationParams,
    clips: list[AssemblyClip],
    certified: set[str],
    budget: float,
) -> list[AssemblyClip]:
    """Fit the content to its budget by shortening only the shots that hold no certified
    Live interval: each by the same share, none below `MIN_CLIP_DURATION`.

    A certified interval plays exactly as certified, so the time it cannot give goes to the
    stills and plain videos around it. Selection counts the cut within its budget, so this
    only takes up what the render shows differently, a fraction of a second; a cut it
    cannot fit fails with the seconds it is over.
    """

    def shortened(share: float) -> list[AssemblyClip]:
        return [
            clip
            if clip.asset_id in certified or clip.duration <= MIN_CLIP_DURATION
            else replace(clip, duration=max(MIN_CLIP_DURATION, clip.duration * share))
            for clip in clips
        ]

    shortest = _screen_seconds(params, shortened(0.0))
    if shortest > budget:
        over = _screen_seconds(params, clips) - budget
        raise ValueError(
            "Final timeline budget contradicts certified editorial Live intervals: the "
            f"content is {over:.2f}s over its {budget:.2f}s budget, and shortening every "
            f"other shot to {MIN_CLIP_DURATION:.1f}s still leaves it "
            f"{shortest - budget:.2f}s over"
        )
    # The longest share that fits: the time on screen grows with it.
    low, high = 0.0, 1.0
    for _ in range(40):
        middle = (low + high) / 2
        if _screen_seconds(params, shortened(middle)) <= budget:
            low = middle
        else:
            high = middle
    logger.info(
        "Shortening the shots around certified Live intervals to %.0f%% to fit %.1fs of content",
        low * 100,
        budget,
    )
    return shortened(low)


def apply_final_content_budget(
    params: GenerationParams,
    assembly_clips: list[AssemblyClip],
) -> list[AssemblyClip]:
    """Resolve a timeline when needed and trim the clips proportionally to the content budget.

    A certified Live interval keeps its exact length; the other shots absorb the trim.
    """
    certified = validate_certified_content(params, assembly_clips)
    if params.target_duration_seconds is None or not assembly_clips:
        return assembly_clips
    if params.timeline_plan is None:
        from immich_memories.generate_settings import build_title_settings
        from immich_memories.processing.timeline_budget import plan_timeline

        title_settings = build_title_settings(params, params.config, assembly_clips)
        params.timeline_plan = plan_timeline(
            assembly_clips,
            title_settings,
            params.target_duration_seconds,
            params.memory_type,
            expected_content_clips=len(assembly_clips),
            transition_mode=params.transition,
            transition_duration=params.transition_duration,
        )

    budget = params.timeline_plan.content_budget
    total = _screen_seconds(params, assembly_clips)
    if total <= budget or total <= 0.0:
        return assembly_clips
    if certified:
        return _trim_around_certified(params, assembly_clips, certified, budget)

    assembly_clips = _sample_for_minimum_duration(assembly_clips, budget)
    total = _screen_seconds(params, assembly_clips)
    ratio = budget / total
    logger.info(
        "Trimming selected content from %.1fs to %.1fs across %d clips",
        total,
        budget,
        len(assembly_clips),
    )
    return [replace(clip, duration=clip.duration * ratio) for clip in assembly_clips]


def check_rendered_film(
    params: GenerationParams,
    staged_path: Path,
    plan: EncodingPlan,
    extra_seconds: float = 0.0,
) -> tuple[dict[str, object], str | None]:
    """Check the rendered film's container against its plan and its runtime against the budget.

    `extra_seconds` go on top of the requested length: the maps' and the dynamic plan's.
    Nothing is decoded or published here: the film is decoded once, after its
    last write. The runtime is checked now rather than after the music phase:
    it is already final (music remuxes audio with `-c:v copy`), and rejecting
    later means discarding a render that has also paid for ACE-Step, Demucs
    and the mix.
    """
    probe = check_output(staged_path, plan)
    return probe.render_metrics(plan), validate_final_duration(
        params, probe.duration_seconds, extra_seconds
    )
