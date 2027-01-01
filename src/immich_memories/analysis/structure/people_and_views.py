"""Keep a breath of scenery between people without turning a trip into a slide show of views."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from itertools import chain, groupby, zip_longest
from operator import itemgetter
from typing import Any

from immich_memories.analysis.facts.clearest_face import no_faces

Row = dict[str, Any]
Screen = list[Row]
_PEOPLE = re.compile(r"\bpeople=([\w-]+)")
# Three screens can establish the place, show it up close and leave it.
_VIEWS = 3


def _presence(row: Row) -> bool | None:
    line = row.get("line") or ""
    # A distant performance can fill the frame without a single detectable face.
    if "activity=performing" in line:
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


def play_order(rows: Sequence[Row]) -> list[Row]:
    """From the capture-ordered selection and its frozen shared screens, derive play order."""
    screens = [
        list(group) for _, group in groupby(rows, lambda r: r.get("slot") or [r["asset_id"]])
    ]
    return list(chain.from_iterable(_framed(screens)))


def _keep(screen, protected):
    return any(row.get("favourite") or row["asset_id"] in protected for row in screen)


def _outside(screens: list[Screen], protected) -> list[Row]:
    """Give up a day of unprotected views rather than move people across midnight."""
    first = next((i for i, screen in enumerate(screens) if _people(screen)), None)
    if first is None:
        return []
    lost = []
    for i, screen in enumerate(screens[:first]):
        if not _view(screen) or _keep(screen, protected) or _same_day(screens[i : first + 1]):
            break
        lost.extend(screen)
    return lost


def _spare_views(screens, protected, quality):
    def rank(screen):
        return _keep(screen, protected), max(quality(row["asset_id"]) for row in screen)

    for views, group in groupby(screens, _view):
        if views:
            for screen in sorted(group, key=rank, reverse=True)[_VIEWS:]:
                if not _keep(screen, protected):
                    yield from screen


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


def _in_turn(offers, held, room, share_time):
    """Offer each story its own turns first, then share any left across eligible stories."""
    waiting: dict[str, list[Row]] = {}
    for offer in offers:
        story = offer["story_episode"]
        if held[story] < room.cap_of(story):
            yield offer
        elif story in share_time:
            waiting.setdefault(story, []).append(offer)
    for turn in zip_longest(*waiting.values()):
        yield from (row for row in turn if row is not None)


def offer_people(
    cut: list[Row], room, *, wanted=needs_people, priority=None, share_time=()
) -> list[Row]:
    """Offer unused people moments for the ends or for time freed by a run of views."""
    if not wanted(cut):
        return cut
    shown = {row["moment"] for row in cut}
    seated = cut.copy()
    offers = _unshown(room, shown)
    if priority is not None:
        offers.sort(key=priority)
    held = Counter(row["story_episode"] for row in seated)
    for offer in _in_turn(offers, held, room, share_time):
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
        if not wanted(seated):
            break
    return seated


def _protected(source, carriers, era_of):
    protected = set(source.owner_required_asset_ids)
    if era_of:
        # Keep a voice from each promised period, even when it only has scenery.
        years: dict[str, str] = {}
        for row in carriers:
            if year := era_of(row["taken"]):
                years.setdefault(year, row["asset_id"])
        protected.update(years.values())
    return protected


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


def limit_views(
    run, source, quality: Callable[[str], float], era_of, *, face_view=no_faces
) -> None:
    """Limit runs in screen time. With no people, the place is the subject."""
    for row in run.carriers:
        mark_known_people(row, source, face_view)
    if not any(_presence(row) is False for row in run.carriers):
        return
    if not any(_presence(row) for row in run.carriers):
        return

    protected = _protected(source, run.carriers, era_of)
    # A shorter cut can no longer afford a shared page. Recount after each
    # reduction so its pictures, now shown alone, each count as a view.
    while spare := _excess_views(run, protected, quality):
        gone = {row["asset_id"] for row in spare}
        kept = [row for row in run.carriers if row["asset_id"] not in gone]
        if source.render_timing is not None:
            seconds = run.screen.seconds(kept)
            timing = source.render_timing.resolve(kept, source.assets, seconds)
            if seconds > timing.content_budget:
                return
            run.render_timeline = timing
            run.final_content_cap = timing.content_budget
        run.carriers = kept
        run.cut_carriers.extend(
            row | {"reason": "A run of views without people", "review_stage": "views"}
            for row in spare
        )


def _excess_views(run, protected, quality) -> list[Row]:
    layout = run.screen.layout(run.carriers)

    def slot(row):
        key = row["asset_id"]
        share = layout.slot_of(key) if layout else None
        return share.asset_ids if share else (key,)

    screens = [list(group) for _, group in groupby(run.carriers, slot)]
    edges = _outside(screens, protected)
    # A lone people moment opens once. Retain the views it introduces.
    if sum(map(_people, screens)) > 1:
        edges.extend(_outside(screens[::-1], protected))
    return edges or list(_spare_views(_framed(screens), protected, quality))
