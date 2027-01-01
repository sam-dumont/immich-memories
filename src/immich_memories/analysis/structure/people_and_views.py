"""Keep a breath of scenery between people without turning a trip into a slide show of views."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from itertools import chain, groupby
from operator import itemgetter
from typing import Any

Row = dict[str, Any]
Screen = list[Row]
_PEOPLE = re.compile(r"\bpeople=([\w-]+)")
# Three screens can establish the place, show it up close and leave it.
_VIEWS = 3


def _presence(row: Row) -> bool | None:
    line = row.get("line") or ""
    # A distant performance can fill the frame without a single detectable face.
    if row.get("known_people") or "activity=performing" in line:
        return True
    match = _PEOPLE.search(line)
    if not match or match[1] == "undetermined":
        return None
    return match[1] != "none"


def _people(screen: Screen) -> bool:
    return any(_presence(row) for row in screen)


def _view(screen: Screen) -> bool:
    return all(_presence(row) is False for row in screen)


def _framed(screens: list[Screen]) -> list[Screen]:
    """Only the first and last screens with people can frame the chronological body.

    Where there is only one, open with it. Never replay it at the end.
    """
    people = [i for i, screen in enumerate(screens) if _people(screen)]
    if not people:
        return screens
    first, last = people[0], people[-1]
    result = screens.copy()
    if first != last and _view(screens[-1]):
        result.append(result.pop(last))
    if _view(screens[0]):
        result.insert(0, result.pop(first))
    return result


def play_order(rows: Sequence[Row]) -> list[Row]:
    """From the capture-ordered selection and its frozen shared screens, derive play order."""
    screens = [
        list(group) for _, group in groupby(rows, lambda r: r.get("slot") or [r["asset_id"]])
    ]
    return list(chain.from_iterable(_framed(screens)))


def _spare_views(screens, protected, quality):
    def keep(screen):
        return any(row.get("favourite") or row["asset_id"] in protected for row in screen)

    def rank(screen):
        return keep(screen), max(quality(row["asset_id"]) for row in screen)

    for views, group in groupby(screens, _view):
        if views:
            for screen in sorted(group, key=rank, reverse=True)[_VIEWS:]:
                if not keep(screen):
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


def offer_people(cut: list[Row], room) -> list[Row]:
    """Look for a missing opening or closing in admissible, unused moments, once each."""
    if not needs_people(cut):
        return cut
    shown = {row["moment"] for row in cut}
    seated = cut.copy()
    for offer in _unshown(room, shown):
        if not needs_people(seated):
            break
        if offer["moment"] in shown:
            continue
        story = offer["story_episode"]
        if sum(row["story_episode"] == story for row in seated) >= room.cap_of(story):
            continue
        if not room.admits(offer, seated):
            continue
        shot = room.resolved(offer)
        if shot and room.fits([*seated, shot]):
            seated.append(shot)
            shown.add(shot["moment"])
    return sorted(seated, key=itemgetter("taken"))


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


def limit_views(run, source, quality: Callable[[str], float], era_of) -> None:
    """Limit runs in screen time. With no people, the place is the subject."""
    for row in run.carriers:
        if _presence(row) is False and any(
            person.name for person in source.assets[row["asset_id"]].people
        ):
            row["known_people"] = True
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
    return list(_spare_views(_framed(screens), protected, quality))
