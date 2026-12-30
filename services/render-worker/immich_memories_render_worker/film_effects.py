"""A film's effects as the app sent them, and what the app is told of them once they are drawn."""

from collections import Counter
from dataclasses import replace

from immich_memories.analysis.dynamic.units import plan_from
from immich_memories.generate_film_effects import DrawnEffects, FilmEffects
from immich_memories.photos.found_heads import Seen
from immich_memories.store.photo_heads import seen_from
from immich_memories.tracks.routes import FilmRoutes
from immich_memories.tracks.sent_routes import received_routes


def film_effects(request) -> FilmEffects | None:
    """What the drawing code asks of its film. Raises `ValueError`, without a word of what was
    sent, when it can't be read."""
    sent = request.effects
    if sent is None:
        return None
    return FilmEffects(
        plan=None if sent.plan is None else plan_from(sent.plan),
        standing=frozenset(map(str, sent.standing)),
        pictures=frozenset(map(str, sent.pictures)),
        routes=FilmRoutes() if sent.routes is None else received_routes(sent.routes),
    )


def seen_heads(request) -> dict[str, Seen | None]:
    """What the app saw on the film's photos, so nobody has to look again here."""
    if request.effects is None:
        return {}
    try:
        return {
            str(asset_id): None if seen is None else seen_from(seen)
            for asset_id, seen in request.effects.heads.items()
        }
    except (KeyError, TypeError, ValueError):
        raise ValueError("What the app saw on the film's photos can't be read") from None


def shots_of(clips) -> list:
    """The cut's shots in the film, in its order: those on a shared screen or in an effect too."""
    return [
        shot
        for clip in clips
        if not clip.is_title_screen and not clip.extra
        for shot in clip.cells or (clip,)
    ]


def shows_the_cut(clips, requested: list[str], *, in_order: bool) -> bool:
    """Whether the film has every shot that was asked for, once, and no other."""
    shown = [shot.asset_id for shot in shots_of(clips)]
    return shown == requested if in_order else Counter(shown) == Counter(requested)


def effects_report(request, result) -> dict | None:
    """What became of the plan, and what the film plays row by row; None without a plan."""
    if request.effects is None or request.effects.plan is None:
        return None
    sent = plan_from(request.effects.plan)
    drawn = result.drawn_effects
    if drawn is None:
        drawn = DrawnEffects(replace(sent, units=(), passages=(), lengths={}))
    return drawn.record(sent) | {"film": _rows(result.assembly_clips)}


def _rows(clips) -> list[tuple[str, float]]:
    """What plays, and for how long, before the song's beat moved a cut."""
    return [
        (row.asset_id, row.duration)
        for clip in clips
        if not clip.is_title_screen
        # A shared screen is as many rows as it has shots, an effect is one.
        for row in (clip.cells if clip.cells and clip.moments is None else (clip,))
    ]
