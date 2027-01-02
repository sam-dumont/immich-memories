"""Frame the ends within their own days without removing any selected screen."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from itertools import chain, groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.facts.clearest_face import no_faces
from immich_memories.analysis.facts.standing_facts import names_an_animal
from immich_memories.analysis.film.straight_cuts import seconds_on_screen, shot_facts, without_fades

if TYPE_CHECKING:
    from immich_memories.analysis.film.contract import StructurePlanningInput

Row = dict[str, Any]
Screen = list[Row]
_PEOPLE = re.compile(r"\bpeople=([\w-]+)")


def _presence(row: Row) -> bool | None:
    line = row.get("line") or ""
    # A distant performance can fill the frame without a single detectable face.
    if "activity=performing" in line or "activity=animal-nature" in line:
        return True
    if names_an_animal(line.partition(" | at ")[0]):
        return True
    if row.get("scenic_view"):
        return False
    if row.get("known_people"):
        return True
    match = _PEOPLE.search(line)
    if not match or match[1] == "undetermined":
        return None
    return match[1] != "none"


def _people(screen: Screen) -> bool:
    return any(_presence(row) for row in screen)


def _view(screen: Screen) -> bool:
    return all(_presence(row) is False for row in screen)


def _same_day(screens: Sequence[Screen]) -> bool:
    # A shared screen can straddle midnight. Every picture it would pass matters.
    days = {(row.get("taken") or "")[:10] for screen in screens for row in screen}
    return len(days) == 1 and "" not in days


def _framed(screens: list[Screen]) -> list[Screen]:
    """Move a screen with people to an edge only within its capture day."""
    people = [i for i, screen in enumerate(screens) if _people(screen)]
    if not people:
        return screens
    first, last = people[0], people[-1]
    result = screens.copy()
    if first != last and _view(screens[-1]) and _same_day(screens[last:]):
        result.append(result.pop(last))
    if _view(screens[0]) and _same_day(screens[: first + 1]):
        result.insert(0, result.pop(first))
    return result


def play_order(rows: Sequence[Row], *, source: StructurePlanningInput | None = None) -> list[Row]:
    """From the capture-ordered selection and its frozen shared screens, derive play order."""
    screens = [
        list(group) for _, group in groupby(rows, lambda r: r.get("slot") or [r["asset_id"]])
    ]
    framed = list(chain.from_iterable(_framed(screens)))
    if source is None or source.render_timing is None or framed == list(rows):
        return framed

    # A new neighbour can turn a straight cut into a fade. Count shared
    # screens and protected speech the same way the finished film does.
    timing = source.render_timing.for_selection()
    facts = {row["asset_id"]: shot_facts(source.assets[row["asset_id"]]) for row in rows}

    def seconds(order: Sequence[Row]) -> float:
        return seconds_on_screen(
            without_fades(order, facts, timing.transition, timing.transition_duration)
        )

    return list(rows) if seconds(framed) + 1e-6 < seconds(rows) else framed


def needs_people(cut: Sequence[Row]) -> bool:
    """An empty frame can yield an end to a picture that has yet to be picked."""
    return (
        any(_presence(row) is False for row in cut) and sum(bool(_presence(row)) for row in cut) < 2
    )


def _unshown(room, shown):
    offers = []
    for unit in room.units:
        if unit.get("moment") in shown or unit.get("edited_export"):
            continue
        row = room.row_of(unit["asset_id"])
        if row and _presence(row) and "SOFT" not in row.get("line", ""):
            offers.append(row)

    return sorted(offers, key=lambda row: -room.quality(row["asset_id"]))


def offer_people(cut: list[Row], room) -> list[Row]:
    """Offer unused subject moments only in time already available to their story."""
    if not needs_people(cut):
        return cut
    shown = {row["moment"] for row in cut}
    seated = cut.copy()
    held = Counter(row["story_episode"] for row in seated)
    for offer in _unshown(room, shown):
        story = offer["story_episode"]
        if held[story] >= room.cap_of(story):
            continue
        if offer["moment"] in shown:
            continue
        if not room.admits(offer, seated):
            continue
        shot = room.resolved(offer)
        if shot is None:
            continue
        proposed = sorted([*seated, shot], key=itemgetter("taken"))
        if not room.fits(proposed):
            continue
        seated = proposed
        shown.add(shot["moment"])
        held[shot["story_episode"]] += 1
        if not needs_people(seated):
            break
    return seated


def mark_known_people(row: Row, source, face_view=no_faces) -> None:
    """A named face can correct a frame marked empty, a face box alone cannot."""
    key = row["asset_id"]
    asset = source.assets[key]
    reading = source.audience_annotations.get(key)
    # A name attached to a clip does not tell how much of the picture the person
    # fills. Require both a scenery reading and a measured face smaller than
    # a twentieth of the frame on each side. Missing measurements prove nothing.
    if (
        reading
        and dict(reading.heads).get("frame_kind") == "place_or_scenery"
        and 0 < face_view(key).largest_area < (1 / 20) ** 2
    ):
        row["scenic_view"] = True
    elif _presence(row) is False and any(person.name for person in asset.people):
        row["known_people"] = True
