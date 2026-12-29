"""The storyboard of a rendered film: its cut, with the owner's review edits when it had some.

A film rendered from a saved revision plays the cut less what the owner removed, with their
swaps, trims and additions. The edits it was rendered with are banked per film
(`store/owner_edits.py`); this lays them over the cut's plan and projection so the storyboard
reads what the film plays, timed the same way `read_storyboard` times the cut.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.operations.cut_revisions import added_hold, content_seconds, pool_assets
from immich_memories.operations.groups_in_cut import effects_in_cut
from immich_memories.operations.storyboard import (
    MOTION_KINDS,
    PLAN_FILE,
    PROJECTION_FILE,
    Storyboard,
    read_storyboard,
    storyboard_from_plan,
)
from immich_memories.processing.edited_slots import slots_after_edits, stands_like

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config
    from immich_memories.db import Store
    from immich_memories.tracking.models import RunMetadata

ADDED_REASON = "Added by you"


def title_extras_of(config: Config, attempt_dir: Path) -> dict[str, Any]:
    """The title settings a render adds that the plan never recorded: maps, home base, trip title.

    They decide how long a trip's intro and location cards run (a map flight of 6 to 8 s, not a
    3 s card), so a length estimate without them comes out short. The same values
    `generate_settings.build_title_settings` gives the render, from the same config and from
    the memory parameters the cut kept.
    """
    from immich_memories.generate_privacy import generate_trip_title_text
    from immich_memories.i18n import resolve_film_locale
    from immich_memories.processing.map_move_timing import MapMoveTiming
    from immich_memories.processing.render_inputs import read_cut_titles

    saved = read_cut_titles(attempt_dir)
    params = saved.preset_params if saved is not None else {}
    screens = config.title_screens
    return {
        "map_tiles": config.network.map_tiles,
        "map_move": MapMoveTiming(
            min_seconds=screens.map_move_min_seconds, max_seconds=screens.map_move_max_seconds
        ),
        "home_lat": params.get("home_lat"),
        "home_lon": params.get("home_lon"),
        "home_radius_km": params.get("home_radius_km"),
        "trip_title_text": generate_trip_title_text(params, resolve_film_locale(screens.locale)),
    }


def film_storyboard(
    attempt_dir: Path,
    edits: Mapping[str, Any] | None,
    *,
    title_extras: Mapping[str, Any] | None = None,
) -> Storyboard | None:
    """The cut in `attempt_dir` as a film with these review `edits` plays it.

    `edits` is the record `project_editorial_owner_edits` built for the film; None reads the
    cut as chosen. None comes back when the attempt left no plan.
    """
    revised = _film_plan(attempt_dir, edits)
    if revised is None:
        return None
    return storyboard_from_plan(
        *revised, title_extras=title_extras, effects=effects_in_cut(attempt_dir)
    )


def run_storyboard(
    store: Store,
    run: RunMetadata | None,
    attempt_dir: Path,
    *,
    title_extras: Mapping[str, Any] | None = None,
) -> Storyboard | None:
    """What this run's film plays, at the times it was rendered with.

    A run with no film yet, or one from before runs kept their shots' times, reads the times
    its render is expected to give.
    """
    edits = film_edits_of_run(store, run, attempt_dir) if run is not None else None
    return _at_film_times(film_storyboard(attempt_dir, edits, title_extras=title_extras), run)


def storyboard_of(
    store: Store,
    run_id: str | None,
    attempt_dir: Path | None,
    *,
    title_extras: Mapping[str, Any] | None = None,
) -> Storyboard | None:
    """`run_storyboard` for a caller that holds only the run's id, or neither yet."""
    from immich_memories.tracking.run_database import RunDatabase

    if attempt_dir is None:
        return None
    run = RunDatabase(store).get_run(run_id) if run_id else None
    return run_storyboard(store, run, attempt_dir, title_extras=title_extras)


def cut_storyboard(
    store: Store,
    run: RunMetadata | None,
    attempt_dir: Path,
    *,
    title_extras: Mapping[str, Any] | None = None,
) -> Storyboard | None:
    """The cut a run chose, at its film's own times when the film plays that cut.

    The review page edits the cut, so a film rendered from a revision doesn't change it.
    """
    board = read_storyboard(attempt_dir, title_extras=title_extras)
    if run is None or film_edits_of_run(store, run, attempt_dir):
        return board
    return _at_film_times(board, run)


def _at_film_times(board: Storyboard | None, run: RunMetadata | None) -> Storyboard | None:
    if board is None or run is None or not run.shot_times or not run.output_duration_seconds:
        return board
    return board.as_rendered(run.shot_times, run.output_duration_seconds)


def film_carriers(attempt_dir: Path, edits: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The plan rows of what the film plays, in capture order; empty when there is no plan.

    A row keeps the plan's `kind` and, for a Live Photo burst, the `members` it stitches.
    """
    revised = _film_plan(attempt_dir, edits)
    rows = (revised[0].get("carriers") or ()) if revised is not None else ()
    return sorted((dict(row) for row in rows), key=lambda row: str(row.get("taken") or ""))


def film_intervals(
    attempt_dir: Path, edits: Mapping[str, Any] | None
) -> dict[str, tuple[float, float]]:
    """The stretch of each source the film plays, in the source's seconds, the owner's trims in."""
    revised = _film_plan(attempt_dir, edits)
    intervals = (revised[1].get("intervals") or {}) if revised is not None else {}
    return {
        str(asset_id): (float(bounds[0]), float(bounds[1]))
        for asset_id, bounds in intervals.items()
        if isinstance(bounds, list | tuple) and len(bounds) == 2
    }


def film_edits_of_run(store: Store, run: RunMetadata, attempt_dir: Path) -> dict | None:
    """The review edits a film run was rendered with; None for a cut or a film of the cut."""
    from immich_memories.store.owner_edits import owner_edits_of_film

    if not run.output_path:
        return None
    return owner_edits_of_film(store, Path(attempt_dir).name, Path(run.output_path).stem)


def _film_plan(
    attempt_dir: Path, edits: Mapping[str, Any] | None
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    plan_path = Path(attempt_dir) / PLAN_FILE
    if not plan_path.is_file():
        return None
    plan = json.loads(plan_path.read_text())
    projection_path = Path(attempt_dir) / PROJECTION_FILE
    projection = json.loads(projection_path.read_text()) if projection_path.is_file() else {}
    if edits:
        plan, projection = _revised(Path(attempt_dir), plan, projection, edits)
    return plan, projection


def _revised(
    attempt_dir: Path,
    plan: Mapping[str, Any],
    projection: Mapping[str, Any],
    edits: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    swaps = {row["original"]: row["replacement"] for row in edits.get("replacements") or ()}
    added = list(edits.get("added_asset_ids") or ())
    intervals = dict(projection.get("intervals") or {})
    pool = pool_assets(attempt_dir) if swaps or added else {}
    rows = _kept_rows(plan, set(edits.get("removed_asset_ids") or ()), swaps, intervals, pool)
    for trim in edits.get("interval_edits") or ():
        intervals[str(trim["asset_id"])] = list(trim["selected_interval"])
    rows += _added_rows(rows, added, intervals, pool)
    taken = {str(row["asset_id"]): str(row.get("taken") or "") for row in rows}
    # The owner's edits are the last pass: the film grows to hold what they kept, unsqueezed.
    content = content_seconds(
        sorted(
            (
                (str(row["asset_id"]), _seconds(row, intervals), tuple(row.get("slot") or ()))
                for row in rows
            ),
            key=lambda shot: taken[shot[0]],
        )
    )
    realization = {**(plan.get("duration_realization") or {}), "content_budget_seconds": content}
    revised = {**plan, "carriers": rows, "duration_realization": realization}
    return revised, {**projection, "intervals": intervals}


def _kept_rows(
    plan: Mapping[str, Any],
    removed: set[str],
    swaps: Mapping[str, str],
    intervals: dict[str, Any],
    pool: Mapping[str, Asset],
) -> list[dict[str, Any]]:
    """The cut's rows less the removed ones, a swapped shot carrying its replacement."""
    kept = {
        str(row.get("asset_id")): row
        for row in plan.get("carriers") or ()
        if str(row.get("asset_id")) not in removed
    }
    slots = slots_after_edits(
        {key: tuple(map(str, row["slot"])) if "slot" in row else None for key, row in kept.items()},
        swaps,
        lambda key, playing: (
            key in pool and playing in pool and stands_like(pool[key], pool[playing])
        ),
    )
    rows = []
    for asset_id, row in kept.items():
        if slots is not None:
            row = {**row, "slot": list(slots[swaps.get(asset_id, asset_id)])}
        if asset_id in swaps:
            replacement = swaps[asset_id]
            row = {**row, "asset_id": replacement}
            if replacement in pool:
                row["taken"] = pool[replacement].local_taken_at.isoformat()
            if asset_id in intervals:
                intervals[replacement] = intervals.pop(asset_id)
        rows.append(dict(row))
    return rows


def _added_rows(
    rows: list[dict[str, Any]],
    added: list[str],
    intervals: Mapping[str, Any],
    pool: Mapping[str, Asset],
) -> list[dict[str, Any]]:
    """A row for each picture the owner added, held as long as the cut's own shots of its kind."""
    measure = [(_seconds(row, intervals), str(row.get("kind")) in MOTION_KINDS) for row in rows]
    out = []
    for asset_id in (asset_id for asset_id in added if asset_id in pool):
        seconds, motion = added_hold(measure, pool[asset_id])
        out.append(
            {
                "asset_id": asset_id,
                "taken": pool[asset_id].local_taken_at.isoformat(),
                "kind": "video" if motion else "still",
                "seconds": seconds,
                "why": ADDED_REASON,
            }
        )
    return out


def _seconds(row: Mapping[str, Any], intervals: Mapping[str, Any]) -> float:
    bounds = intervals.get(str(row.get("asset_id")))
    if isinstance(bounds, list | tuple) and len(bounds) == 2:
        return float(bounds[1]) - float(bounds[0])
    return float(row.get("seconds") or 0.0)
