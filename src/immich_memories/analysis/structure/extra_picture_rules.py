"""What keeps a picture from standing beside the film's shots.

Nobody chose an extra picture and nobody misses it, so every rule here answers doubt with a
refusal: a fact that is missing counts against it. The app's own checks come first; what is
added is for a picture shown small, among others, where nobody will look twice at it: private
rooms, the exposure head's grey zone, number plates, and private matters a caption states.
Bare skin alone is no reason: the audience check rules on that at the film's own level.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from functools import cached_property
from itertools import chain
from typing import Any

from immich_memories.analysis.audience.questions import exposure_flagged, private_finding
from immich_memories.analysis.audience.review_list import GREY_LOW
from immich_memories.analysis.audience.shareability import (
    SHAREABLE,
    evidence_for_unit,
    never_auto_ids,
)
from immich_memories.analysis.corpus.forwarded_fallback import is_forwarded_copy
from immich_memories.analysis.corpus.name_filter import not_on_the_timeline
from immich_memories.analysis.facts.carrier_eligibility import (
    PLACE_KIND,
    SCREEN_DOCUMENT_LABELS,
    excluded_carrier_sources,
    screen_flagged,
)
from immich_memories.analysis.facts.standing_facts import names_someone_alive
from immich_memories.analysis.film.contract import StructurePlannerPorts, StructurePlanningInput
from immich_memories.analysis.film.material import Material
from immich_memories.analysis.preparation.detectors import MARQO_HEAD
from immich_memories.analysis.preparation.subject_sharpness import sharp_enough_to_add
from immich_memories.analysis.stories.replies import PERSON_FILMS, film_close_family
from immich_memories.analysis.stories.rule_quality import SOFT, pixels_disqualify
from immich_memories.analysis.stories.rule_reader import PRIVATE_VENUES, RuleStructureReader
from immich_memories.analysis.structure.group_material import SCENERY
from immich_memories.api.models import Asset
from immich_memories.tracks.cameras import HouseholdCameras

# Why a picture stayed out, by the name the record keeps, in the words `runs why` prints.
REFUSALS = {
    "facts": "some of its facts are missing",
    "timeline": "it is archived, hidden or locked in Immich",
    "owner": "you asked never to use it",
    "excluded person": "it shows a person this film leaves out",
    "document": "it is a document, a screen, a collage or a close-up",
    "copy": "it is a forwarded copy",
    "someone else's": "no camera of this household is known to have taken it",
    "private room": "it was taken in a private room",
    "exposure": "it may show too much skin",
    "private": "its description names something private",
    "number plate": "its description names a number plate",
    "person": "the film's person isn't on it, nor anyone close to them, and it is no scenery",
    "weak": "it doesn't stand on its own",
    "blurred": "its subject is blurred",
    "preview": "its preview could not be read",
    "repeat": "it repeats a picture the film already shows",
    "audience": "the privacy check keeps it out of this film",
    "not looked at": "this period has more pictures than one film looks at",
    "unknown": "this film knows nothing about it",
}

# Read as NAS facts, on every tier that reads any: without one of them nobody looked.
_ALWAYS_READ = frozenset({"frame_kind", "screen", "uncovered_person", "venue"})
_READ_ONCE_PREPARED = frozenset({MARQO_HEAD, "doc_docling"})

_PLATE = re.compile(
    r"\b(?:licen[cs]e|number|registration) ?plates?\b|\bnumberplates?\b", re.IGNORECASE
)


def _camera(asset: Asset) -> str | None:
    return (asset.exif_info.model if asset.exif_info else None) or None


class ExtraPictureRules:
    """The rules of one film, over the facts it reads; they see a picture's facts refreshed."""

    def __init__(
        self,
        source: StructurePlanningInput,
        ports: StructurePlannerPorts,
        material: Material,
        cut: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        self._source, self._ports = source, ports
        self._cameras = HouseholdCameras(source.assets.values(), tuple)
        unnamed = sum(_camera(source.assets[shot["asset_id"]]) is None for shot in cut)
        # A library of scans, or one that lost its camera names, says nothing by leaving them out.
        self._names_cameras = 2 * unnamed <= len(cut)
        self._documents = material.document_sources
        self._never = never_auto_ids(source.shareability_flags)
        self._standing = RuleStructureReader(source).standing
        self._close = film_close_family(source)
        self._excluded_people = frozenset(source.case.excluded_person_ids)
        self._selectable = frozenset(chain.from_iterable(source.moment_asset_ids.values()))
        self.about_a_person = (
            source.case.product in PERSON_FILMS
            and source.case.resolved_person_condition is not None
        )

    def candidates(self, shown: frozenset[str]) -> list[Asset]:
        """The stills the film doesn't show, in capture order: what selection could choose
        from, what another part has in mind, and in a film about a person the rest of its
        period."""
        ranges = self._source.case.ranges
        offered = frozenset(self._source.extra_pictures or ())
        return sorted(
            (
                asset
                for asset_id, asset in self._source.assets.items()
                if asset_id not in shown
                and not asset.is_video
                and (
                    asset_id in self._selectable
                    or asset_id in offered
                    or self.about_a_person
                    and any(span.contains(asset.local_taken_at) for span in ranges)
                )
            ),
            key=lambda asset: (asset.local_taken_at, asset.id),
        )

    def refusal(self, asset: Asset) -> str | None:
        """Why the facts already read keep this picture out; None while nothing does."""
        heads = self._heads(asset.id)
        line = self._source.annotations.get(asset.id, "")
        if not line or not heads.keys() >= _ALWAYS_READ or asset.id not in self._source.pixel_facts:
            return "facts"
        return (
            self._not_ours_to_use(asset)
            or self._private(asset, heads)
            or (None if self.who(asset) is not None else "person")
            or self._weak(asset, heads, line)
        )

    def _weak(self, asset: Asset, heads: Mapping[str, str], line: str) -> str | None:
        if self._source.audience == SHAREABLE and exposure_flagged(heads):
            # Standing would refuse it too, in a film sent outside the family, and not say why.
            return "exposure"
        if self._standing(asset.id) < 1 or pixels_disqualify(line, soft=False):
            return "weak"
        return None

    def refusal_once_prepared(self, asset: Asset, exposure: Mapping[str, float]) -> str | None:
        """The same, now that everything this install can read about the picture was read."""
        editorial = self._source.config.editorial
        needed = _READ_ONCE_PREPARED & editorial.active_head_versions.keys()
        if (
            not self._heads(asset.id).keys() >= needed
            or (editorial.preparation.demands_captions and not self._caption(asset.id))
            or (MARQO_HEAD in needed and asset.id not in exposure)
        ):
            return "facts"
        if exposure.get(asset.id, 0.0) >= GREY_LOW:
            return "exposure"
        return self.refusal(asset)

    def blurred(self, asset: Asset) -> bool:
        """Whether its subject is blurred at about the size a group shows it: the reading is
        made on a small tile, of the largest face where there is one."""
        marked = SOFT in self._source.annotations.get(asset.id, "")
        if self._ports.subject_reading is None:
            return marked
        return not sharp_enough_to_add(self._ports.subject_reading(asset), marked=marked)

    def who(self, asset: Asset) -> str | None:
        """What gives a picture its place in a film about a person: the person, someone close
        to them, or scenery; None when there is no reason. Any other film asks for none."""
        if not self.about_a_person:
            return ""
        if asset.id in self._selectable:
            return "the film's person"
        if self._close(self._source.annotations.get(asset.id, "")):
            return "close family"
        if self._company & {person.id for person in asset.people}:
            return "company"
        return SCENERY if self._empty_scenery(asset) else None

    @cached_property
    def _company(self) -> frozenset[str]:
        """Who stands beside the film's person on a picture, for a library with no family tree;
        nobody where the tree says who is close."""
        source = self._source
        if any(self._close(line) for line in source.annotations.values()):
            return frozenset()
        return frozenset(
            person.id
            for asset_id in self._selectable
            if (asset := source.assets.get(asset_id)) is not None
            for person in asset.people
        )

    def _empty_scenery(self, asset: Asset) -> bool:
        return self._heads(asset.id).get("frame_kind") == PLACE_KIND and self.nobody_on(asset)

    def thing(self, asset: Asset) -> bool:
        """A close shot of our own. A star cannot admit a guest's upload or a screen here."""
        heads = self._heads(asset.id)
        if heads.get("frame_kind") not in {"meaningful_record", "lone_everyday_object"}:
            return False
        if screen_flagged(heads) or heads.get("doc_docling") in SCREEN_DOCUMENT_LABELS:
            return False
        if asset.is_favorite and (
            not self._took_it(asset)
            or excluded_carrier_sources({asset.id: self._source.annotations[asset.id]})
        ):
            return False
        return self.nobody_on(asset)

    def nobody_on(self, asset: Asset) -> bool:
        """Whether everything read about the picture says that nobody is on it, seen from behind
        or far away either. Not when nobody looked."""
        return (
            self._heads(asset.id).get("people") == "none"
            and not asset.people
            and not asset.faces
            and not names_someone_alive(self._caption(asset.id))
        )

    def kind(self, asset: Asset) -> str:
        """What kind of picture it is, as it was read, and whether a face is on it; "" when nobody
        looked. The film's own shots have one too, and say what belongs beside them."""
        read = self._heads(asset.id).get("frame_kind", "")
        return f"{read} with a face" if read and (asset.people or asset.faces) else read

    def kinds(self, shots: Iterable[Asset]) -> Counter[str]:
        """How many of the film's shots are of each kind."""
        return Counter(kind for shot in shots if (kind := self.kind(shot)))

    def _heads(self, asset_id: str) -> dict[str, str]:
        record = self._source.audience_annotations.get(asset_id)
        return dict(record.heads) if record is not None else {}

    def _caption(self, asset_id: str) -> str:
        record = self._source.audience_annotations.get(asset_id)
        return str(getattr(record, "description", None) or "")

    def _not_ours_to_use(self, asset: Asset) -> str | None:
        if not_on_the_timeline(asset):
            return "timeline"
        if asset.id in self._never:
            return "owner"
        if self._excluded_people & {person.id for person in asset.people}:
            return "excluded person"
        if asset.id in self._documents:
            return "document"
        if is_forwarded_copy(asset, self._source.config):
            return "copy"
        return None if asset.is_favorite or self._took_it(asset) else "someone else's"

    def _took_it(self, asset: Asset) -> bool:
        """Whether a camera of this household took it, as far as the film's period tells."""
        camera, day = _camera(asset), asset.local_taken_at.date()
        if camera is None:
            return not self._names_cameras
        return self._cameras.is_own(camera, day)

    def _private(self, asset: Asset, heads: Mapping[str, str]) -> str | None:
        if heads.get("venue") in PRIVATE_VENUES:
            return "private room"
        source = self._source
        evidence = evidence_for_unit(
            {"asset_id": asset.id},
            source.audience_annotations,
            source.shareability_flags,
            source.annotations,
        )
        if private_finding(evidence):
            return "private"
        if _PLATE.search(self._caption(asset.id)):
            return "number plate"
        return None
