"""A moment left out for the SOFT mark alone gets its shot when the finished film has room.

A moment whose every picture is marked soft is left out of the cut. The mark is one number over
the whole frame, and most marked pictures of a real library have a sharp subject. Offering those
moments with the others moved picks that had nothing to do with them, for no gain: a full film
has no place for one more moment.

So the cut is made as if they did not exist. This runs once, on the finished film: while it is
short of its length by more than the usual tolerance, a waiting moment joins. Every shot that was
there stays, with its hold. A blurred face stays out; a picture with no face to ask may carry its
moment, since nothing tells the sharp ones from the others.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain
from typing import Any

from immich_memories.analysis.facts.clearest_face import no_faces
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_BLURRED,
    FACE_SHARP,
    IN_MOTION,
    NO_FACE,
)
from immich_memories.analysis.selection.completion import (
    ACCEPTED_SHORTFALL_FRACTION,
    RetainedMotion,
    refill_order,
    stories_sharing_time,
)
from immich_memories.analysis.stories.rule_quality import SOFT
from immich_memories.analysis.stories.rule_reader import NO_CLEAN_PICTURE
from immich_memories.analysis.stories.slots import weight_caps
from immich_memories.analysis.structure.carrier_projection import retire_unprojectable
from immich_memories.analysis.structure.people_and_views import (
    limit_views,
    mark_known_people,
    needs_people,
    offer_people,
)
from immich_memories.analysis.structure.unvouched_filler import (
    drop_unvouched_filler,
    filler_evidence,
)

Row = dict[str, Any]
SEATED = "waiting-moment"
# The best reading first; any other (a blurred face, an unread preview) keeps a moment waiting.
_MAY_CARRY = (FACE_SHARP, IN_MOTION, NO_FACE)


@dataclass(frozen=True)
class WaitingRoom:
    """What the finished film is, and what one more shot of it has to pass."""

    units: Sequence[Mapping[str, Any]]
    line_of: Callable[[str], str]
    # A picture as a row in its story, None when its moment belongs to no story.
    row_of: Callable[[str], Row | None]
    # The row as it would play, its motion resolved; None when it could not.
    resolved: Callable[[Row], Row | None]
    admits: Callable[[Row, Sequence[Row]], bool]
    reading: Callable[[str], str]
    quality: Callable[[str], float]
    # How many shots a story may hold, from its weight.
    cap_of: Callable[[str], int]
    # The content seconds a cut has, and those it takes on screen.
    budget_of: Callable[[list[Row]], float]
    seconds_of: Callable[[list[Row]], float]
    # What the seats read, by picture, for the run's private record.
    read: dict[str, dict[str, Any]] = field(default_factory=dict)

    def short(self, cut: list[Row]) -> bool:
        tolerance = 1 - ACCEPTED_SHORTFALL_FRACTION
        return self.seconds_of(cut) < self.budget_of(cut) * tolerance

    def fits(self, cut: list[Row]) -> bool:
        return self.seconds_of(cut) <= self.budget_of(cut) + 1e-6


def seat_waiting_moments(cut: list[Row], room: WaitingRoom) -> list[Row]:
    """The film with the waiting moments its free time has room for, in capture order."""
    if not room.short(cut):
        return cut
    seated = cut.copy()
    for moment in _waiting(cut, room):
        if not room.short(seated):
            break
        row = _carrier(moment, seated, room)
        if row is not None:
            seated.append(row)
            seated.sort(key=lambda shot: str(shot["taken"]))
    return seated


def _waiting(cut: Sequence[Row], room: WaitingRoom) -> list[list[Row]]:
    """Each unshown moment holding only marked pictures, no star among them: the stories with
    no shot first, then in the order the film funds its stories."""
    moments: dict[Any, list[Mapping[str, Any]]] = {}
    for unit in room.units:
        moments.setdefault(unit.get("moment") or unit["asset_id"], []).append(unit)
    shown = {shot.get("moment") for shot in cut}
    shots = Counter(shot.get("story_episode") for shot in cut)
    waiting = []
    for moment, units in moments.items():
        if moment in shown or not all(_marked(unit, room) for unit in units):
            continue
        rows = [row for unit in units if (row := room.row_of(unit["asset_id"])) is not None]
        if rows and room.cap_of(rows[0]["story_episode"]) > 0:
            waiting.append(rows)
    return sorted(
        waiting,
        key=lambda rows: (
            shots[rows[0]["story_episode"]] > 0,
            rows[0].get("chapter") or 0,
            str(rows[0]["taken"]),
        ),
    )


def _marked(unit: Mapping[str, Any], room: WaitingRoom) -> bool:
    return SOFT in room.line_of(unit["asset_id"]) and not unit.get("favourite")


def _carrier(moment: Sequence[Row], cut: list[Row], room: WaitingRoom) -> Row | None:
    """The moment's best picture that the film admits and has the time for."""
    story = moment[0]["story_episode"]
    if sum(shot["story_episode"] == story for shot in cut) >= room.cap_of(story):
        return None
    readings = {row["asset_id"]: room.reading(row["asset_id"]) for row in moment}
    for asset, why in readings.items():
        room.read[asset] = {"soft": True, "overruled": why != FACE_BLURRED, "why": why}
    able = [row for row in moment if readings[row["asset_id"]] in _MAY_CARRY]
    for row in sorted(
        able,
        key=lambda row: (
            _MAY_CARRY.index(readings[row["asset_id"]]),
            -room.quality(row["asset_id"]),
        ),
    ):
        shot = room.resolved(row)
        if shot is not None and room.fits([*cut, shot]) and room.admits(shot, cut):
            room.read[row["asset_id"]]["seated"] = True
            return shot | {SEATED: True}
    return None


def fill_free_time(run, source, ports, material, selection, *, era_of, gates, partition_of, limit):
    """Offer the waiting moments to a finished film; returns what was read, for its record.

    A film with no room asks nothing. One that grows is timed again on its own title budget; the
    shots it had keep their holds, since the new ones only fit the time nobody used.
    """

    def waiting_room():
        return _waiting_room(run, source, ports, material, selection, gates, partition_of, limit)

    room = None
    if ports.subject_reading is not None or needs_people(run.carriers):
        room = waiting_room()
        seated = offer_people(run.carriers, room)
        if ports.subject_reading is not None:
            seated = seat_waiting_moments(seated, room)
        _keep_additions(run, source, seated)

    before = run.carriers
    read_faces = getattr(ports, "face_view", no_faces)
    limit_views(run, source, material.builder.quality, era_of, face_view=read_faces)
    if len(run.carriers) < len(before):
        room = room or waiting_room()
        _refill_views(run, source, room, before, selection, gates, era_of, read_faces)
    return room.read if room else {}


def _waiting_room(run, source, ports, material, selection, gates, partition_of, limit):
    caps = weight_caps(selection.slots)
    # A quiet week with nothing but refused pictures weighs none: it is worth the one shot it
    # was turned down for.
    cap_of = {
        s["key"]: caps[
            "glimpse" if s.get("sparse_quality_reason") == NO_CLEAN_PICTURE else s["weight"]
        ]
        for s in selection.story.stories
    }
    motion = RetainedMotion(ports.resolve_motion, run.bind_stitch)
    evidence = filler_evidence(source)

    def budget_of(cut: list[Row]) -> float:
        if source.render_timing is None:
            return run.final_content_cap
        return source.render_timing.resolve(
            cut, source.assets, run.screen.seconds(cut)
        ).content_budget

    def resolved(row: Row) -> Row | None:
        shot = material.builder.admit_original_motion(motion([row])[0])
        return next(iter(retire_unprojectable([shot], source, [])), None)

    def admitted(row: Row, cut: Sequence[Row]) -> bool:
        part = partition_of(str(row["taken"])) if limit is not None else None
        if part is not None and sum(partition_of(str(c["taken"])) == part for c in cut) >= limit:
            return False
        if not drop_unvouched_filler([row], evidence)[0]:
            return False
        return gates.admits(row, cut=cut, tier_of={}) is None

    return WaitingRoom(
        units=list(chain.from_iterable(material.units.values())),
        line_of=lambda asset: source.annotations.get(asset, ""),
        row_of=run.row_of,
        resolved=resolved,
        admits=admitted,
        reading=lambda asset: ports.subject_reading(source.assets[asset]),
        quality=material.builder.quality,
        cap_of=lambda story: cap_of.get(story, 0),
        budget_of=budget_of,
        seconds_of=run.screen.seconds,
    )


def _refill_views(run, source, room, before, selection, gates, era_of, read_faces):
    if not room.short(run.carriers):
        return
    # The story may already have earned extra shots when other stories ran out.
    # Losing a view should not take away the chance to use that grant for a person.
    earned = Counter(row["story_episode"] for row in before)
    # A scenery trim rejected the view, not another picture of the moment. Other
    # reviews may have rejected the moment itself, so their refusals stand.
    removed = {row["asset_id"] for row in run.cut_carriers}
    refused = {row.get("moment") for row in run.cut_carriers if row.get("review_stage") != "views"}
    days = {row["taken"][:10] for row in before if row["asset_id"] in removed}
    order = refill_order(selection.left_out)
    waiting = [
        unit
        for unit in room.units
        if unit["asset_id"] not in removed
        and unit.get("moment") not in refused
        and unit["asset_id"] in order
    ]

    def row_of(asset):
        row = room.row_of(asset)
        if row is not None:
            mark_known_people(row, source, read_faces)
        return row

    def priority(row):
        return row["taken"][:10] not in days, order[row["asset_id"]]

    def admits(row, cut):
        return (
            selection.place_allows(row, cut)
            and room.admits(row, cut)
            and gates.standing.stands_unaided(row["asset_id"])
        )

    refill = replace(
        room,
        units=waiting,
        row_of=row_of,
        cap_of=lambda story: max(earned[story], room.cap_of(story)),
        admits=admits,
    )
    seated = offer_people(
        run.carriers,
        refill,
        wanted=lambda cut: len(cut) < len(before) and room.short(cut),
        priority=priority,
        share_time=stories_sharing_time(source.intent, before),
    )
    if len(seated) > len(run.carriers):
        held = {row["asset_id"] for row in run.carriers}
        for row in seated:
            if row["asset_id"] not in held:
                selection.left_out.pop(row["asset_id"], None)
        _keep_additions(run, source, seated)
        # A new layout can separate two views that once shared a screen.
        limit_views(run, source, room.quality, era_of, face_view=read_faces)


def _keep_additions(run, source, seated):
    if len(seated) > len(run.carriers):
        run.carriers = seated
        if source.render_timing is not None:
            run.render_timeline = source.render_timing.resolve(
                seated, source.assets, run.screen_seconds()
            )
            run.final_content_cap = run.render_timeline.content_budget
