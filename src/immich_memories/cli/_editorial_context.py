"""What one `generate` run is about, in the exact terms the editorial route reads.

The CLI's flags, presets and fetched sources land here and leave as a single
`EditorialRunContext`: the identity the artifacts are filed under, the windows
that may be acquired, and the timing policy the render must honour.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

from immich_memories.analysis.audience.shareability import level_of
from immich_memories.analysis.runtime.composition import EditorialRunContext
from immich_memories.analysis.sources.event_scope import read_special_event_admission
from immich_memories.api.person_expression import PersonExpression
from immich_memories.planning.auto_duration import DURATION_FROM_DURATION_FLAG
from immich_memories.timeperiod import DateRange

if TYPE_CHECKING:
    from immich_memories.analysis.sources.pool import EditorialSourcePool
    from immich_memories.api.models import Asset, VideoClipInfo
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.cli._run_inputs import ResolvedRunInputs
    from immich_memories.config.loader import Config
    from immich_memories.processing.output_canvas import OutputCanvas
    from immich_memories.processing.shot_layout import FilmScreen


_SCOPE_FROM_OUTING = "the standout recording and its pictures"


def special_day_sources(
    *,
    memory_type: str | None,
    assets: list,
    photo_assets: list | None,
    memory_preset_params: dict | None,
    config: Config,
    dry_run: bool = False,
    owner_required_asset_ids: tuple[str, ...] = (),
) -> tuple[list, list | None, dict | None]:
    """Settle what the day was about before sizing, choosing favourites or grouping extras."""
    from immich_memories.automation.catalogue import SCOPE_UNCATALOGUED
    from immich_memories.tracks.film import recorded_day

    assets, photo_assets = narrow_to_special_event(
        memory_type=memory_type,
        assets=assets,
        photo_assets=photo_assets,
        memory_preset_params=memory_preset_params,
    )
    params = with_the_days_occasion(
        memory_type, memory_preset_params, (assets, photo_assets), config
    )
    unchanged = assets, photo_assets, params
    if memory_type != "special_day" or not params or params.get("event_id"):
        return unchanged
    kind = (params.get("occasion") or {}).get("kind")
    catalogued = kind == "outing"
    if not catalogued and (
        params.get("window_origin") != SCOPE_UNCATALOGUED or kind in ("birth", "birthday")
    ):
        return unchanged
    outing = recorded_day(
        params["day"],
        [*assets, *(photo_assets or [])],
        config,
        catalogued=catalogued,
        dry_run=dry_run,
    )
    if not outing:
        if kind == "event" and params.get("window") and config.trips.home:
            return _visit(
                assets,
                photo_assets,
                params,
                config.trips.home,
                config.trips.min_distance_km,
                owner_required_asset_ids,
            )
        return unchanged
    return (
        *_members(assets, photo_assets, (*outing.members, *owner_required_asset_ids)),
        {
            **params,
            "occasion": {"kind": "outing"},
            "outing_activity": outing.activity,
            "window": outing.window,
            "window_origin": _SCOPE_FROM_OUTING,
        },
    )


def _visit(
    assets: list,
    photos: list | None,
    params: dict,
    home: tuple[float, float],
    away_km: float,
    required: tuple[str, ...],
) -> tuple[list, list | None, dict]:
    """The event's own stretch, minus another camera's pictures taken back home."""
    from immich_memories.analysis.special_days.occasion import away_from_home

    start, end = params["window"]

    def belongs(asset: Asset) -> bool:
        if not start <= asset.file_created_at <= end:
            return False
        return away_from_home(asset, home, away_km) is not False

    members = tuple(a.id for a in (*assets, *(photos or [])) if a.id in required or belongs(a))
    return (
        *_members(assets, photos, members),
        params | {"window_origin": "the event away from home shown by the day's pictures"},
    )


def narrow_to_special_event(
    *,
    memory_type: str | None,
    assets: list,
    photo_assets: list | None,
    memory_preset_params: dict | None,
) -> tuple[list, list | None]:
    """Keep only the catalogued members of a special event, components included."""
    if memory_type != "special_day":
        return assets, photo_assets
    from immich_memories.analysis.sources.event_scope import validate_special_event_scope

    params = memory_preset_params or {}
    members = validate_special_event_scope(params.get("event_id"), params.get("asset_ids", ()))
    if not members:
        return assets, photo_assets
    return _members(assets, photo_assets, members)


def _members(
    assets: list, photo_assets: list | None, members: Sequence[str]
) -> tuple[list, list | None]:
    from immich_memories.analysis.sources.event_scope import select_source_members
    from immich_memories.analysis.sources.live_photos import drop_live_photo_components

    narrowed = drop_live_photo_components(
        list(select_source_members(assets, members)), photo_assets or []
    )
    if photo_assets is None:
        return narrowed, None
    return narrowed, list(select_source_members(photo_assets, members))


def with_the_days_occasion(
    memory_type: str | None,
    memory_preset_params: dict | None,
    pools: tuple[list, list | None],
    config: Config,
) -> dict | None:
    """A special day's parameters with its occasion, read from its pictures when its row has none.

    Read before anything titles the film, so a birth day from an older scan's row is not titled
    by its month. ``pools`` are the run's videos and photos. The close family's birth dates
    come from the people registry, as the scan reads them (`occasion.with_its_occasion`); any
    other film comes back as it came.
    """
    if memory_type != "special_day" or memory_preset_params is None:
        return memory_preset_params
    if memory_preset_params.get("occasion") is not None:
        return memory_preset_params
    from immich_memories.analysis.special_days.occasion import (
        close_family_births,
        with_its_occasion,
    )
    from immich_memories.automation.catalogue import SCOPE_UNCATALOGUED
    from immich_memories.people.context import load_people_prompt_context

    videos, photos = pools
    return with_its_occasion(
        memory_preset_params,
        [*videos, *(photos or [])],
        births=close_family_births(load_people_prompt_context()),
        home=config.trips.home,
        away_km=config.trips.min_distance_km,
        scope_away_event=memory_preset_params.get("window_origin") == SCOPE_UNCATALOGUED,
    )


def build_editorial_context(
    *,
    resolved: ResolvedRunInputs,
    config: Config,
    memory_type: str | None,
    memory_key: str | None,
    output_stem: str,
    assets: list,
    date_range: DateRange,
    date_ranges: tuple[DateRange, ...] | list[DateRange] | None,
    duration: float,
    duration_source: str = DURATION_FROM_DURATION_FLAG,
    transition: str | None,
    title_override: str | None,
    person_names: list[str],
    accept_any_provenance: bool,
    owner_required_asset_ids: tuple[str, ...] = (),
    owner_excluded_asset_ids: tuple[str, ...] = (),
    forwarded_stand_ins: tuple[str, ...] = (),
    film_screen: FilmScreen | None = None,
) -> EditorialRunContext:
    """Bind the run's identity, scope and timing before any source is touched."""
    from immich_memories.processing.editorial_timing import build_editorial_timing_policy

    product = str(memory_type or "custom")
    person_expression = _person_expression(resolved)
    label, album_ref = _naming(
        product,
        resolved=resolved,
        date_range=date_range,
        title_override=title_override,
    )
    special_event = product == "special_day"
    key = _context_key(memory_key or output_stem, person_expression)
    # `generate --from-album --subject`: the album is a pool curated for that written subject.
    pool_subject = resolved.preset_params.get("subject") if product == "album" else None
    pool_excluded = (
        tuple(resolved.preset_params.get("excluded_phrases") or ()) if product == "album" else ()
    )
    pool_excluded_person_ids = (
        tuple(resolved.preset_params.get("excluded_person_ids") or ()) if product == "album" else ()
    )
    return EditorialRunContext(
        key=key,
        label=label,
        product=product,
        date_ranges=tuple(date_ranges) if date_ranges else (date_range,),
        target_seconds=duration,
        duration_source=duration_source,
        hemisphere=resolved.preset_params.get("hemisphere", "north"),
        celebrated_birthday=_celebrated_birthday(product, resolved, date_range),
        occasion=_occasion(product, resolved, date_range, config, person_names),
        forwarded_stand_ins=forwarded_stand_ins,
        window_origin=resolved.preset_params.get("window_origin"),
        film_screen=film_screen,
        render_timing=build_editorial_timing_policy(
            config=config,
            target_seconds=duration,
            memory_type=memory_type,
            date_start=date_range.start,
            date_end=date_range.end,
            person_name=person_names[0] if person_names else None,
            memory_preset_params=resolved.preset_params,
            transition=transition,
            transition_duration=config.defaults.transition_duration,
        ),
        artifact_dir=config.cache.cache_path / "editorial-runs" / key,
        audience=level_of(config.defaults.sharing),
        people=tuple(person_names),
        person_match=_person_match(resolved),
        person_expression=person_expression,
        accept_any_provenance=accept_any_provenance,
        owner_required_asset_ids=owner_required_asset_ids,
        owner_excluded_asset_ids=owner_excluded_asset_ids,
        base_brief=pool_subject,
        pool_excluded_phrases=pool_excluded,
        pool_excluded_person_ids=pool_excluded_person_ids,
        pool_is_subject=pool_subject is not None,
        trip=product == "trip",
        album_ref=album_ref,
        special_event_id=resolved.preset_params.get("event_id") if special_event else None,
        event_admission=read_special_event_admission(resolved.preset_params.get("event_admission")),
        event_asset_ids=(
            tuple(resolved.preset_params.get("asset_ids") or ()) if special_event else ()
        ),
        accounts=tuple(resolved.preset_params.get("accounts") or ()),
        resolved_person_condition=_resolved_person_condition(resolved),
        face_accounts=dict(resolved.preset_params.get("face_accounts") or {}),
    )


def film_screen_for(
    canvas: OutputCanvas,
    scale_mode: str | None,
    config: Config,
    *,
    turns: bool = False,
    subjects: tuple[str, ...] = (),
) -> FilmScreen:
    """The canvas the render will use, so selection decides the shared slots: with the look the
    film has without effects, which never change what is chosen (`screen_fill.film_scale_mode`).

    With ``turns`` (the orientation left automatic), selection turns the canvas the way the
    cut's pictures fill more of it, a tie keeping the configured orientation, and the run
    renders on the canvas it recorded. ``subjects`` are who the film is about, by name.
    """
    from immich_memories.config.models.render import normalize_scale_mode
    from immich_memories.processing.shot_layout import FilmScreen

    look = normalize_scale_mode(scale_mode or config.defaults.scale_mode)
    width, height = config.output.resolution_tuple
    return FilmScreen(
        (canvas.width, canvas.height),
        look,
        config.defaults.transition_duration,
        turns=("portrait" if height > width else "landscape") if turns else None,
        subjects=subjects,
    )


def _celebrated_birthday(
    product: str, resolved: ResolvedRunInputs, date_range: DateRange
) -> str | None:
    """The birthday a birthday film celebrates ("MM-DD"), the one its title already names
    (`birthday_title`): the day its year ends on, or the middle of a birthdays film's newest window."""
    if product != "person_spotlight" or not resolved.preset_params.get("birthday"):
        return None
    from immich_memories.memory_types.date_builders import celebrated_day

    return celebrated_day(date_range.end, resolved.preset_params).strftime("%m-%d")


def _occasion(
    product: str,
    resolved: ResolvedRunInputs,
    date_range: DateRange,
    config: Config,
    person_names: list[str],
) -> str:
    """What the film is the occasion of, in the film's language, for its summary to lead with:
    the holiday's name, the trip's destination, or whose birthday it is."""
    from immich_memories.i18n import resolve_film_locale

    params = resolved.preset_params
    locale = resolve_film_locale(config.title_screens.locale)
    if product == "holiday" and params.get("holiday"):
        from immich_memories.memory_types.factory import holiday_label

        return holiday_label(
            params["holiday"],
            date_range.end.year,
            locale,
            country=params.get("country") or "US",
            own_name=params.get("holiday_name"),
        )
    if product == "trip":
        return str(params.get("location_name") or "")
    if _celebrated_birthday(product, resolved, date_range) and person_names:
        from immich_memories.titles.film_title import birthday_words

        return birthday_words(person_names[0].split()[0], locale)
    return ""


def _person_match(resolved: ResolvedRunInputs) -> Literal["and", "or"]:
    return "or" if resolved.preset_params.get("person_match") == "or" else "and"


def _person_expression(resolved: ResolvedRunInputs) -> PersonExpression | None:
    record = resolved.preset_params.get("person_expression")
    return PersonExpression.from_dict(record) if record is not None else None


def _resolved_person_condition(resolved: ResolvedRunInputs) -> PersonExpression | None:
    """The fetch's own face-id condition (`cli/run_people.py`), not the display names above."""
    record = resolved.preset_params.get("person_condition_resolved")
    return PersonExpression.from_dict(record) if record is not None else None


def _context_key(base: str, person_expression: PersonExpression | None) -> str:
    if person_expression is None:
        return base
    import hashlib
    import json

    digest = hashlib.sha256(
        json.dumps(person_expression.to_dict(), sort_keys=True).encode()
    ).hexdigest()
    return f"{base}-people-{digest[:12]}"


def _naming(
    product: str,
    *,
    resolved: ResolvedRunInputs,
    date_range: DateRange,
    title_override: str | None,
) -> tuple[str, str | None]:
    """Name the film without deciding how the editor acquires its pictures."""
    if product == "album":
        return (
            str(resolved.preset_params.get("album_name") or date_range.description),
            str(resolved.preset_params.get("album_id") or ""),
        )
    if product == "trip":
        location = resolved.preset_params.get("location_name")
        album_name = resolved.preset_params.get("album_name")
        return (
            str(album_name or title_override or location or date_range.description),
            resolved.preset_params.get("album_id"),
        )
    return title_override or date_range.description, None


def resolve_editorial_pool(
    *,
    client: SyncImmichClient,
    config: Config,
    context: EditorialRunContext,
    selected: Sequence[Asset | VideoClipInfo],
) -> EditorialSourcePool:
    """Finish discovery before editing, preserving the source's explicit membership."""
    from immich_memories.analysis.sources.pool import discover_source_context, resolve_source_pool
    from immich_memories.analysis.sources.window_context import library_source_scope

    # Albums already define their context. Window discovery reads surrounding
    # metadata for events and capture runs before entering the same source boundary.
    contextual = None
    if context.album_ref is None:
        from immich_memories.api.models import asset_of

        members = context.event_asset_ids if context.special_event_id else None
        if context.window_origin == _SCOPE_FROM_OUTING:
            members = tuple(asset_of(source).id for source in selected)
        contextual = discover_source_context(
            client,
            library_source_scope(
                client,
                config,
                context.date_ranges,
                asset_ids=members,
                accept_any_provenance=context.accept_any_provenance,
                forwarded_stand_ins=context.forwarded_stand_ins,
            ),
            accounts=context.accounts,
        )
    return resolve_source_pool(client, selected, context=contextual)
