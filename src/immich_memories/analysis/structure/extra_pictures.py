"""Extra pictures: what the film left out that may stand beside its shots in a group.

This runs once the film is finished and written down, and only when something would use the
pictures. It never changes a shot. It asks the cheap questions of every picture the film could
have shown, then reads the rest a few at a time and returns every one that may be shown: how
many a group takes, and how long it lasts for it, is the group's business. Few or none is a
normal answer. Only a very large period is not read to its end; it is read from all over the
film's days, starred and better pictures first, and what was left is counted.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from itertools import chain, zip_longest
from typing import Any

from immich_memories.analysis.audience.review_list import exposure_probabilities
from immich_memories.analysis.audience.shareability import allowed
from immich_memories.analysis.audience.verdicts import (
    AudienceBank,
    AudienceGate,
    BankWithoutHolds,
)
from immich_memories.analysis.film.contract import StructurePlannerPorts, StructurePlanningInput
from immich_memories.analysis.film.material import Material, Wall
from immich_memories.analysis.preparation.detectors import MARQO_HEAD
from immich_memories.analysis.structure.extra_picture_rules import ExtraPictureRules
from immich_memories.analysis.structure.face_search import Eyes, FaceSearch, whose_time
from immich_memories.analysis.structure.face_series import FacePhoto
from immich_memories.analysis.structure.film_gate import film_gate
from immich_memories.analysis.structure.group_material import (
    STRANGERS,
    ExtraPicture,
    FacesInTime,
    FilmPhoto,
    GroupMaterial,
    PersonRun,
    movable_photos,
    shape_of,
)
from immich_memories.analysis.structure.person_runs import Posed
from immich_memories.analysis.structure.person_search import Bodies, runs_of_the_person
from immich_memories.analysis.structure.picture_ties import picture_ties
from immich_memories.analysis.structure.pictures_shown import PicturesShown
from immich_memories.api.models import Asset
from immich_memories.planning.one_event import is_one_event
from immich_memories.processing.group_person import shown_on

__all__ = ["GROUP_MATERIAL", "group_material"]

logger = logging.getLogger(__name__)

# On the plan: what groups can be made of (`GroupMaterial.as_record`).
GROUP_MATERIAL = "group_material"
# Pictures one film may look at closely (preview, caption, privacy check). Each costs a read of
# its preview, and a caption where the install describes pictures. The ones another part has in
# mind are always looked at, however many they are.
_MOST_LOOKS = 1000
# Pictures prepared together: one round of the caption server and the privacy reader.
_ROUND = 32

Rows = Sequence[Mapping[str, Any]]


def group_material(
    cut: Rows,
    source: StructurePlanningInput,
    ports: StructurePlannerPorts,
    material: Material,
    wall: Wall,
    library: AudienceBank,
) -> GroupMaterial:
    """What groups can be made of: this cut's photos, and every usable picture beside it."""
    moment_of = wall.moment_of_asset
    try:
        rules = ExtraPictureRules(source, ports, material)
        gate = film_gate(
            source,
            ports,
            material,
            BankWithoutHolds(library),
            # Named for the gate; a bank without holds never asks for it to be written.
            bank_path=source.artifact_dir / "derived-decisions" / "extra-pictures.private.json",
        )
        quality = material.builder.quality
        search = _Search(cut, source, ports, rules, gate, quality)
        search.run()
        shots = [source.assets[row["asset_id"]] for row in cut]

        def extra(asset: Asset) -> ExtraPicture:
            return _extra(asset, shots, moment_of, rules.who(asset) or "", quality(asset.id))

        extras = [extra(asset) for asset in search.found]
        photos = movable_photos(cut, source.assets, moment_of)
        if search.one_event:
            # The film's own photos first: an extra picture is named after the one it looks like.
            photos = tuple(replace(row, view=search.scene_of(row.asset_id)) for row in photos)
            strangers = _strangers(shots, search.found)
            extras = [
                replace(
                    row,
                    view=search.scene_of(row.asset_id),
                    who=row.who or (STRANGERS if row.asset_id in strangers else ""),
                )
                for row in extras
            ]
        faces = search.faces(shots, photos, ports.eyes)
        # One run through time is enough for a film.
        runs = [] if faces else search.person_runs(shots, ports.bodies)
        return GroupMaterial(
            photos,
            tuple(sorted(extras, key=lambda e: (not e.starred, -e.quality, e.taken, e.asset_id))),
            {reason: tuple(sorted(ids)) for reason, ids in sorted(search.refused.items())},
            tuple(sorted(search.left)),
            search.one_event,
            person_runs=tuple(
                PersonRun(
                    tuple(extra(source.assets[row.asset_id]) for row in run),
                    tuple(row.body.box for row in run),
                )
                for run in runs
            ),
            ties=picture_ties(shots, search.found, wall, one_event=search.one_event),
            faces=FacesInTime(
                tuple(extra(source.assets[face.asset_id]) for face in faces[:-1]),
                faces[-1].asset_id,
                {face.asset_id: face.on_the_screen for face in faces},
            )
            if faces
            else None,
        )
    except Exception:  # WHY: extra pictures never cost a film; its shots stand without them
        logger.warning("Extra pictures could not be chosen; the film is made without them")
        logger.debug("Choosing extra pictures failed", exc_info=True)
        return GroupMaterial()


def _extra(
    asset: Asset,
    shots: Sequence[Asset],
    moment_of: Mapping[str, str],
    who: str,
    quality: float,
) -> ExtraPicture:
    taken, moment = asset.local_taken_at, moment_of.get(asset.id, "")
    same = [shot for shot in shots if moment and moment_of.get(shot.id) == moment]
    beside = min(same or shots, key=lambda shot: (abs(shot.local_taken_at - taken), shot.id))
    return ExtraPicture(
        asset.id,
        taken,
        moment,
        after=sum(shot.local_taken_at <= taken for shot in shots),
        beside=beside.id,
        purpose="moment" if same else "period",
        who=who,
        starred=asset.is_favorite,
        quality=quality,
        shape=shape_of(asset),
    )


def _strangers(shots: Sequence[Asset], found: Sequence[Asset]) -> set[str]:
    """The pictures of only people nobody named, in a film whose photos show somebody again and
    again: the runner's film has room for other runners, after the runner."""
    seen = Counter(person for shot in shots for person in {row.id for row in shot.people})
    back = {person for person, times in seen.items() if times > 1}
    return {
        asset.id
        for asset in found
        if back
        and (asset.people or asset.faces)
        and not any(person.id in back or person.name for person in asset.people)
    }


class _Search:
    """One pass over the pictures the film left out."""

    def __init__(
        self,
        cut: Rows,
        source: StructurePlanningInput,
        ports: StructurePlannerPorts,
        rules: ExtraPictureRules,
        gate: AudienceGate,
        quality: Callable[[str], float],
    ) -> None:
        self._source, self._rules, self._gate, self._quality = source, rules, gate, quality
        self._in_film = tuple(
            dict.fromkeys(a for row in cut for a in (row["asset_id"], *(row.get("members") or ())))
        )
        self._offered = frozenset(source.extra_pictures or ())
        self.one_event = is_one_event(
            source.case.product, {asset.local_taken_at.date() for asset in source.assets.values()}
        )
        self._shown = PicturesShown(ports.thumbnail_hash, ports.scene_print)
        self.scene_of = self._shown.scene_of
        self.found: list[Asset] = []
        self.refused: dict[str, list[str]] = defaultdict(list)
        self.left: list[str] = []
        self._waiting: list[Asset] = []

    def run(self) -> None:
        waiting = []
        for asset in self._rules.candidates(frozenset(self._in_film)):
            if reason := self._rules.refusal(asset):
                self.refused[reason].append(asset.id)
            else:
                waiting.append(asset)
        queue = self._in_turns(waiting)
        if queue:
            for asset_id in self._in_film:
                self._shown.add(asset_id)
        self._waiting = waiting
        in_mind = sum(asset.id in self._offered for asset in queue)
        looked_at = queue[: max(_MOST_LOOKS, in_mind)]
        for start in range(0, len(looked_at), _ROUND):
            self._look_at(looked_at[start : start + _ROUND])
        self.left = [asset.id for asset in queue[len(looked_at) :]]

    def person_runs(self, shots: Sequence[Asset], bodies: Bodies | None) -> list[list[Posed]]:
        """The runs of the film's person. Nothing here keeps a picture from another group."""
        screen = self._source.film_screen
        # One event is no time passing.
        if bodies is None or self.one_event or screen is None or not shown_on(screen.canvas):
            return []

        try:
            return runs_of_the_person(
                shots, self._waiting, screen.canvas, bodies, self._shown.copies, self._may_show
            )
        except Exception:  # WHY: a run is one group less, never the others
            logger.warning("Runs of one person could not be looked for; the film goes without")
            logger.debug("Looking for runs of one person failed", exc_info=True)
            return []

    def _may_show(self, asset: Asset) -> bool:
        """Every check on a picture but the one on repeats, of which only a copy is refused."""
        return (
            self._shown.readable(asset.id)
            and not any(self._shown.copies(asset.id, shot) for shot in self._in_film)
            and not self._rules.blurred(asset)
            and self._reads([asset])
            and not self._rules.refusal_once_prepared(asset, self._exposure([asset.id]))
            and self._allowed(asset)
        )

    def faces(
        self, shots: Sequence[Asset], photos: Sequence[FilmPhoto], eyes: Eyes | None
    ) -> list[FacePhoto]:
        """The run of the person's faces, the last on a photo of the film; none for most films."""
        screen = self._source.film_screen
        if eyes is None or self.one_event or screen is None or not shown_on(screen.canvas):
            return []
        whose = whose_time(self._source.case, shots, self._waiting)
        if whose is None:
            return []
        # The first shot of a month carries its card, and there is no text on the faces.
        months = [(shot.local_taken_at.year, shot.local_taken_at.month) for shot in shots]
        opens = {shot.id for n, shot in enumerate(shots) if months[n] not in months[:n]}
        movable = {photo.asset_id for photo in photos} - opens
        width, height = screen.canvas
        search = FaceSearch(
            [shot for shot in shots if shot.id in movable],
            self._waiting,
            (round(width), round(height)),
            eyes,
            self._may_show,
        )
        try:
            return search.found(*whose)
        except Exception:  # WHY: a run is one group less, never the others
            logger.warning("A run of faces could not be looked for; the film goes without")
            logger.debug("Looking for a run of faces failed", exc_info=True)
            return []

    def _allowed(self, asset: Asset) -> bool:
        return allowed(self._gate.verdict_of(_unit(asset)), self._source.audience)

    def _in_turns(self, waiting: Sequence[Asset]) -> list[Asset]:
        """One picture of each day at a time, the best of a day first, the days taken from all
        over the film: what is read of a large period stands for the whole of it. Pictures
        another part has in mind come before all others."""
        days: dict[Any, list[Asset]] = defaultdict(list)
        for asset in waiting:
            days[asset.local_taken_at.date()].append(asset)
        for pictures in days.values():
            pictures.sort(key=lambda a: (not a.is_favorite, -self._quality(a.id), a.id))
        rounds = zip_longest(*(days[day] for day in _spread(sorted(days))))
        in_turns = [asset for asset in chain.from_iterable(rounds) if asset is not None]
        return sorted(in_turns, key=lambda asset: asset.id not in self._offered)

    def _look_at(self, batch: Sequence[Asset]) -> None:
        # A repeat or a blurred picture is out before anything is spent on describing it.
        clear = [asset for asset in batch if self._keep(asset, self._refused_on_sight(asset))]
        prepared = self._prepared(clear)
        exposure = self._exposure([asset.id for asset in prepared])
        for asset in prepared:
            if self._keep(asset, self._refused_once_read(asset, exposure)):
                self.found.append(asset)
                self._shown.add(asset.id)

    def _keep(self, asset: Asset, reason: str | None) -> bool:
        if reason is not None:
            self.refused[reason].append(asset.id)
        return reason is None

    def _refused_on_sight(self, asset: Asset) -> str | None:
        if not self._shown.readable(asset.id):
            return "preview"
        if self._shown.repeats(asset.id):
            return "repeat"
        return "blurred" if self._rules.blurred(asset) else None

    def _refused_once_read(self, asset: Asset, exposure: Mapping[str, float]) -> str | None:
        if reason := self._rules.refusal_once_prepared(asset, exposure):
            return reason
        # Again: a picture of this round may have joined since.
        if self._shown.repeats(asset.id):
            return "repeat"
        return None if self._allowed(asset) else "audience"

    def _prepared(self, assets: Sequence[Asset]) -> Sequence[Asset]:
        """The pictures whose facts could be read: all together, or one by one when that fails,
        so one that can't be read doesn't cost the others."""
        if not assets or self._reads(assets):
            return assets
        return [a for a in assets if self._keep(a, None if self._reads([a]) else "facts")]

    def _reads(self, assets: Sequence[Asset]) -> bool:
        try:
            self._gate.read_ahead([_unit(asset) for asset in assets])
        except Exception:  # WHY: an extra picture that can't be prepared is left out, no more
            logger.debug("Extra pictures could not be prepared", exc_info=True)
            return False
        return True

    def _exposure(self, asset_ids: Sequence[str]) -> dict[str, float]:
        version = self._source.config.editorial.active_head_versions.get(MARQO_HEAD)
        return exposure_probabilities(self._source.store, asset_ids, version) if version else {}


def _unit(asset: Asset) -> dict[str, Any]:
    """The picture as the gate reads a shot: the still alone, whatever clip came with it."""
    return {"asset_id": asset.id, "kind": "still", "favourite": asset.is_favorite}


def _spread(items: Sequence[Any]) -> list[Any]:
    """The same items, the middle one first, then the middle of each half, and so on."""
    ordered, spans = [], [(0, len(items))]
    while spans:
        halves = []
        for start, end in spans:
            if start < end:
                middle = (start + end) // 2
                ordered.append(items[middle])
                halves += [(start, middle), (middle + 1, end)]
        spans = halves
    return ordered
