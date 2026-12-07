"""Output filename and title helpers based on memory type context."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from immich_memories.api.person_expression import PersonExpression
from immich_memories.i18n_places import cast_list

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.timeperiod import DateRange

# 8 hex characters: short enough to read in a filename, and with a few hundred
# renders per library the odds of two recipes colliding are negligible.
_RECIPE_HASH_CHARS = 8
_RECIPE_HASH_SUFFIX = re.compile(rf"_[0-9a-f]{{{_RECIPE_HASH_CHARS}}}$")

# Segment boundaries are floats derived from analysis. A rerun landing a few
# milliseconds apart is the same edit, so boundaries are compared at 10 ms.
_BOUNDARY_PRECISION = 2


_SLUG_STRIP = re.compile(r"[^a-z0-9-]+")


def safe_slug(text: str, max_length: int = 40) -> str:
    """Fold text to lowercase ASCII words joined by underscores, or "" if none survive.

    Names come from Immich (people, albums, places), so they can hold `/`, `..`
    or anything else; nothing but `[a-z0-9_-]` ever reaches a filename (#1212).
    """
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _SLUG_STRIP.sub("_", folded.lower()).strip("_-")[:max_length].strip("_-")


def _person_slug(name: str) -> str:
    # A name with no ASCII letters (a CJK name) still needs its own file name.
    return safe_slug(name) or "person-" + hashlib.sha256(name.encode()).hexdigest()[:8]


def normalize_output_path(path: Path, container: Literal["mp4", "mov"]) -> Path:
    """Return an output path whose suffix matches the resolved container."""
    expected_suffix = f".{container}"
    if path.suffix.lower() == expected_suffix:
        return path
    return path.with_suffix(expected_suffix)


def build_memory_output_path(
    *,
    output_dir: Path,
    person_names: list[str] | tuple[str, ...],
    memory_type: str | None,
    date_range: DateRange,
    container: str,
    person_match: str = "and",
    special_event_id: str | None = None,
    person_expression: PersonExpression | None = None,
) -> Path:
    """The CLI's default file name for a memory: who is in it, what it covers."""
    person_slug = "_".join(_person_slug(n) for n in person_names) if person_names else "all"
    if len(person_names) > 1 and person_match == "or" and memory_type != "multi_person":
        person_slug = "_or_".join(_person_slug(n) for n in person_names)
    type_slug = memory_type or "memories"
    if memory_type == "multi_person" and person_match == "or":
        type_slug = "multi_person_or"
    if date_range.is_calendar_year:
        date_slug = str(date_range.start.year)
    else:
        date_slug = f"{date_range.start.strftime('%Y%m%d')}-{date_range.end.strftime('%Y%m%d')}"
    event_suffix = _event_filename_suffix(memory_type, special_event_id)
    expression_suffix = _people_filename_suffix(person_expression)
    return (
        output_dir
        / f"{person_slug}_{type_slug}_{date_slug}{event_suffix}{expression_suffix}.{container}"
    )


def album_film_path(output_dir: Path, album_name: str | None, container: str) -> Path:
    """The file an album film is named after: `album_<slug>`, or `album` when no slug survives."""
    slug = safe_slug(album_name or "")
    return output_dir / f"{f'album_{slug}' if slug else 'album'}.{container}"


def _people_filename_suffix(expression: PersonExpression | None) -> str:
    if expression is None:
        return ""
    canonical = json.dumps(expression.to_dict(), sort_keys=True, separators=(",", ":"))
    return "_people-" + hashlib.sha256(canonical.encode()).hexdigest()[:10]


def _event_filename_suffix(memory_type: str | None, event_id: str | None) -> str:
    """Separate same-day occasions without publishing their titles or membership."""
    if memory_type != "special_day" or not event_id:
        return ""
    return "_event-" + hashlib.sha256(event_id.encode()).hexdigest()[:10]


def build_title_person_name(
    memory_type: str | None,
    preset_params: dict,
    person_name: str | None,
    use_first_name_only: bool = True,
    locale: str = "en",
) -> str | None:
    """Build person name for title screens, handling multi-person presets.

    Args:
        memory_type: Memory type key or None.
        preset_params: Memory preset parameters dict.
        person_name: Single selected person name, or None.
        use_first_name_only: Whether to truncate to first name.
        locale: The film's language, whose comma separates a cast of three or more.

    Returns:
        Formatted person name string, or None.
    """
    names = title_cast_names(preset_params, use_first_name_only)
    grouped = preset_params.get("person_expression") is not None
    if (memory_type == "multi_person" or grouped) and len(names) >= 2:
        # A film of pictures with either person is still about both of them. A group or
        # an expression names its cast the same way: "·" is what comes before the period.
        return cast_list(names, locale)
    if names:
        return names[0]
    if "person_display_names" in preset_params or not person_name:
        return None
    return person_name.split()[0] if use_first_name_only else person_name


def title_cast_names(preset_params: dict, use_first_name_only: bool) -> list[str]:
    """The names a title shows for a film's people: first names unless the install says not."""
    display = preset_params.get("person_display_names")
    if display is not None:
        names = [name for name in display.values() if name]
    elif preset_params.get("person_expression") is not None:
        names = list(PersonExpression.from_dict(preset_params["person_expression"]).leaf_values)
    else:
        names = preset_params.get("person_names", [])
    return [name.split()[0] for name in names] if use_first_name_only else names


def get_divider_mode(
    memory_type: str | None,
    date_start: date | None,
    date_end: date | None,
) -> str:
    """Decide which divider style to use: "none", "month", or "year".

    Rules:
    - Monthly highlights / trip: no dividers
    - On This Day: always year dividers (same date across years)
    - Short ranges (<=3 months): no dividers
    - Multi-year ranges: year dividers
    - Everything else (4+ months, single year): month dividers

    Args:
        memory_type: Memory type key or None.
        date_start: Start date of the range.
        date_end: End date of the range.

    Returns:
        "none", "month", or "year".
    """
    # Types that never get dividers
    if memory_type in ("monthly_highlights", "trip"):
        return "none"

    # On This Day always uses year dividers
    if memory_type == "on_this_day":
        return "year"

    if not date_start or not date_end:
        return "month"

    month_span = (date_end.year - date_start.year) * 12 + (date_end.month - date_start.month) + 1

    # Short range: no dividers
    if month_span <= 3:
        return "none"

    # Multi-year range: year dividers
    if date_start.year != date_end.year:
        return "year"

    # Single year, 4+ months: month dividers
    return "month"


def recipe_hash(
    *,
    memory_type: str | None,
    date_start: date | None,
    date_end: date | None,
    target_duration: float,
    clips: Sequence[tuple[str, float, float]],
    extras: Mapping[str, object] | None = None,
) -> str:
    """Fingerprint the inputs that decide what a render contains.

    Two runs that would cut the same clips, in the same order, over the same
    range hash the same and so write the same file -- the newer render replaces
    the older instead of piling up beside it. Change the selection, the order,
    the duration or the memory type and the hash changes with it.

    This is a fingerprint of the *recipe*, not of the output. Music generation is
    unseeded, so two renders sharing a hash are the same edit but not the same
    bytes; the newer one wins deliberately.
    """
    payload = {
        "memory_type": memory_type or "",
        "date_start": date_start.isoformat() if date_start else "",
        "date_end": date_end.isoformat() if date_end else "",
        "target_duration": round(target_duration, _BOUNDARY_PRECISION),
        "clips": [
            [
                asset_id,
                round(start, _BOUNDARY_PRECISION),
                round(end, _BOUNDARY_PRECISION),
            ]
            for asset_id, start, end in clips
        ],
        "extras": {k: str(v) for k, v in sorted((extras or {}).items())},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:_RECIPE_HASH_CHARS]


def carries_recipe_hash(path: Path) -> bool:
    """Whether this name already ends in a recipe hash, so selection has named it."""
    return _RECIPE_HASH_SUFFIX.search(path.stem) is not None


def apply_recipe_hash(path: Path, digest: str) -> Path:
    """Return the path carrying this recipe hash, replacing any it already has."""
    stem = _RECIPE_HASH_SUFFIX.sub("", path.stem)
    return path.with_name(f"{stem}_{digest}{path.suffix}")


def name_after_recipe(
    output_path: Path,
    *,
    selected_clips: list,
    clip_segments: dict,
    editorial_selections: tuple[EditorialSelection, ...] = (),
    memory_type: str | None,
    date_range,
    target_duration: float,
) -> Path:
    """Name the output after its recipe so an identical rerun replaces it.

    The name can only be finalised after selection: the clips that define the edit
    are not known before it, and a revision changes them again.
    """
    clips = []
    for clip in selected_clips:
        asset_id = clip.asset.id
        start, end = clip_segments.get(asset_id, (0.0, 0.0))
        clips.append((asset_id, start, end))
    rendering = tuple(
        (selection.asset_id, selection.render_mode, selection.render_frame_seconds)
        for selection in editorial_selections
    )

    digest = recipe_hash(
        memory_type=memory_type,
        date_start=date_range.start.date() if date_range else None,
        date_end=date_range.end.date() if date_range else None,
        target_duration=target_duration,
        clips=clips,
        extras={"editorial_rendering": rendering} if rendering else None,
    )
    return apply_recipe_hash(output_path, digest)
