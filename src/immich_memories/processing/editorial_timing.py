"""Finished-film budgets for selection and interval-certified content."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.processing.assembly_config import TitleScreenSettings
from immich_memories.processing.join_policy import film_mode, mode_without_effects
from immich_memories.processing.timeline_budget import (
    SettledShot,
    TimelinePlan,
    finalize_selected_timeline,
    plan_timeline,
)

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams


_TITLE_FIELDS = (
    "enabled",
    "title_duration",
    "ending_duration",
    "month_divider_duration",
    "divider_mode",
    "show_month_dividers",
    "month_divider_threshold",
    "show_location_cards",
)
_VERSION = "editorial-timing-overlap-v2"


def _digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _validate_title_options(title: object) -> None:
    """Reject a changed title contract before any of its durations reserve time."""
    if title is None:
        return
    if not isinstance(title, dict) or set(title) != set(_TITLE_FIELDS):
        raise ValueError("Editorial timing title fields changed")
    for name in ("title_duration", "ending_duration", "month_divider_duration"):
        value = title[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError("Invalid editorial title duration")


@dataclass(frozen=True)
class EditorialTimingPolicy:
    target_seconds: float
    memory_type: str | None
    title_settings_json: str
    transition: str
    transition_duration: float
    map_seconds: float = 0.0
    # How the same film would join its shots without effects, where that differs. Never saved:
    # shots are chosen as if there were none (`for_selection`).
    transition_without_effects: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        for value in (
            self.target_seconds,
            self.transition_duration,
            self.map_seconds,
        ):
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError("Editorial timing must be finite and nonnegative")
        if self.target_seconds == 0 or self.transition not in {
            "smart",
            "crossfade",
            "cut",
            "dip",
            "none",
        }:
            raise ValueError("Invalid editorial timing policy")
        _validate_title_options(json.loads(self.title_settings_json))

    def as_dict(self) -> dict:
        value = _without_empty_maps({**asdict(self), "version": _VERSION})
        del value["transition_without_effects"]
        return value

    def for_selection(self) -> EditorialTimingPolicy:
        """The timing its shots are chosen with: that of the same film without effects."""
        return replace(
            self,
            transition=self.transition_without_effects or self.transition,
            transition_without_effects=None,
        )

    def selection_budget(self, assets: Mapping, *, expected_clip_duration: float = 4.0) -> float:
        """Fund story slots before picking; selected dates refine the divider reserve later."""
        options = json.loads(self.title_settings_json)
        return plan_timeline(
            list(assets.values()),
            TitleScreenSettings(**options) if options is not None else None,
            self.target_seconds,
            self.memory_type,
            expected_clip_duration=expected_clip_duration,
            transition_mode=self.transition,
            transition_duration=self.transition_duration,
        ).content_budget

    def resolve(
        self, carriers: list[dict], assets: Mapping, screen_seconds: float | None = None
    ) -> TimelinePlan:
        """Reserve selected title overhead and credit the configured transition overlap.

        ``screen_seconds`` is the cut's time on screen when shared slots count a shot once
        (`analysis.selection.screen_time`); without it, every shot's seconds add up.
        """
        ids = [row["asset_id"] for row in carriers]
        if len(ids) != len(set(ids)) or any(key not in assets for key in ids):
            raise ValueError("Editorial timing escaped selected source metadata")
        selected = [SettledShot(assets[row["asset_id"]], row["seconds"]) for row in carriers]
        options = json.loads(self.title_settings_json)
        titles = TitleScreenSettings(**options) if options is not None else None
        preliminary = plan_timeline(
            selected,
            titles,
            self.target_seconds,
            self.memory_type,
            expected_content_clips=len(selected),
            transition_mode=self.transition,
            transition_duration=self.transition_duration,
        )
        timeline = finalize_selected_timeline(
            preliminary,
            selected,
            selected_duration=(
                sum(row["seconds"] for row in carriers)
                if screen_seconds is None
                else screen_seconds
            ),
            title_settings=titles,
            memory_type=self.memory_type,
            transition_mode=self.transition,
            transition_duration=self.transition_duration,
        )
        return replace(timeline, map_seconds=self.map_seconds)


def _without_empty_maps(value: dict) -> dict:
    """A film with no map time saves the timing it did before the field existed: cuts already
    saved still match it, and a render worker of an older version still reads it."""
    return {key: item for key, item in value.items() if key != "map_seconds" or item}


def timing_policy_for_params(params: GenerationParams) -> EditorialTimingPolicy:
    """Build from actual per-run title inputs, without reusing a previously frozen plan."""
    from immich_memories.generate_settings import build_title_settings

    raw = replace(params, timeline_plan=None)
    if params.target_duration_seconds is None:
        raise ValueError("Editorial timing requires the original requested duration")
    titles = build_title_settings(raw, raw.config, [])
    options = {key: getattr(titles, key) for key in _TITLE_FIELDS} if titles is not None else None
    return EditorialTimingPolicy(
        target_seconds=params.target_duration_seconds,
        memory_type=params.memory_type or "custom",
        title_settings_json=json.dumps(
            options, sort_keys=True, separators=(",", ":"), allow_nan=False
        ),
        transition=params.transition,
        transition_duration=params.transition_duration,
        map_seconds=params.map_seconds,
    )


def build_editorial_timing_policy(
    *,
    config,
    target_seconds,
    memory_type,
    date_start=None,
    date_end=None,
    person_name=None,
    memory_preset_params=None,
    transition=None,
    transition_duration=None,
    map_seconds=0.0,
) -> EditorialTimingPolicy:
    """Shared CLI, UI and matrix adapter for the ordinary production title policy."""
    from immich_memories.generate import GenerationParams

    policy = timing_policy_for_params(
        GenerationParams(
            clips=[],
            output_path=Path(),
            config=config,
            memory_type=memory_type,
            date_start=date_start,
            date_end=date_end,
            person_name=person_name,
            memory_preset_params=memory_preset_params or {},
            target_duration_seconds=target_seconds,
            map_seconds=map_seconds,
            transition=film_mode(transition, config),
            transition_duration=(
                config.defaults.transition_duration
                if transition_duration is None
                else transition_duration
            ),
        )
    )
    plain = mode_without_effects(transition, config)
    if plain == policy.transition:
        return policy
    return replace(policy, transition_without_effects=plain)


def _content_budget(timeline: TimelinePlan) -> float:
    """What the titles leave of the film, with what the joins overlap."""
    left = max(0, timeline.target_duration - timeline.title_budget)
    return left + timeline.transition_budget


def bind_editorial_timeline(
    policy: EditorialTimingPolicy, timeline: TimelinePlan, source_ids: list[str]
) -> dict:
    timeline_dict = _without_empty_maps(asdict(timeline))
    # WHY: this dict round-trips through JSON on disk (render inputs), which has no
    # tuple type. Normalize divider_month_keys to lists here too, so an in-memory
    # binding compares equal to one just read back from a saved cut (#2075).
    if timeline_dict["divider_month_keys"] is not None:
        timeline_dict["divider_month_keys"] = [
            list(key) for key in timeline_dict["divider_month_keys"]
        ]
    value = {"policy": policy.as_dict(), "timeline": timeline_dict, "source_ids": source_ids}
    return value | {"sha256": _digest(value)}


def read_editorial_timeline(binding: dict) -> TimelinePlan:
    """Reject changed bindings instead of normalizing a saved rendering contract."""
    if not isinstance(binding, dict) or set(binding) != {
        "policy",
        "timeline",
        "source_ids",
        "sha256",
    }:
        raise ValueError("Invalid editorial timing binding")
    if binding["sha256"] != _digest(
        {key: value for key, value in binding.items() if key != "sha256"}
    ):
        raise ValueError("Editorial timing binding changed")
    timeline_fields = dict(binding["timeline"])
    # WHY: a cut saved before divider_month_keys existed has no such key in its
    # stored "timeline" dict; .get() keeps that old binding reading exactly as
    # before (TimelinePlan defaults the field to None) instead of a KeyError (#2075).
    if timeline_fields.get("divider_month_keys") is not None:
        # The dict form stores plain lists (JSON has no tuple); the dataclass
        # field is a tuple of (year, month) pairs, hashable for frozenset() below it.
        timeline_fields["divider_month_keys"] = tuple(
            tuple(key) for key in timeline_fields["divider_month_keys"]
        )
    timeline = TimelinePlan(**timeline_fields)
    if (
        not math.isfinite(timeline.transition_budget)
        or timeline.transition_budget < 0
        or not math.isfinite(timeline.map_seconds)
        or timeline.map_seconds < 0
        or not math.isclose(timeline.content_budget, _content_budget(timeline))
        or len(binding["source_ids"]) != len(set(binding["source_ids"]))
    ):
        raise ValueError("Invalid editorial timeline budget")
    return timeline


def prepare_certified_timeline(params: GenerationParams) -> None:
    """Before media work, reuse the saved policy or require ordinary replanning."""
    binding = params.editorial_render_timing
    certified = any(clip.editorial_live_manifest is not None for clip in params.clips)
    if binding is None:
        return  # Existing direct/legacy callers retain their current budget guards.
    timeline = read_editorial_timeline(binding)
    if binding["policy"] != timing_policy_for_params(params).as_dict():
        raise ValueError("Editorial timing settings changed; replan the selection before rendering")
    if [clip.asset.id for clip in params.clips] != binding["source_ids"]:
        raise ValueError("Editorial timing selection changed; replan before rendering")
    if (
        certified
        and params.timeline_plan is not None
        and asdict(params.timeline_plan) != asdict(timeline)
    ):
        raise ValueError("Saved editorial timeline was replaced after certification")
    params.timeline_plan = timeline
