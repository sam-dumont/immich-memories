"""Which picture of a capture group is most entitled to carry the moment it shows.

Nothing here reads a caption or a model answer. The order is the product's: the owner's own
choice, then the frame that moves, then how clearly it shows its people,
then whether the pixels warn about it, then what the head saw, and only then the clock, with
the middle of a burst ahead of its ends, because the first frame of a burst is usually the one
taken before the thing happened.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from immich_memories.analysis.clips.budget import RESIDUAL_MIN
from immich_memories.analysis.facts.subject_framing import framing_visibility
from immich_memories.analysis.stories.shortlist import DepictedChoice

PIXEL_WARNINGS = ("SOFT (blurry)", "DARK", "BLOWN OUT", "OBSTRUCTED (edge)")
# quality_facts' hard filter predates the obstruction warning and must stay a hard filter
# only for the exposure problems it always was: an obstruction flag ranks a sibling ahead
# of a flagged shot (#2022) but never disqualifies the only candidate a sparse week has.
_DISQUALIFYING_PIXEL_WARNINGS = ("SOFT (blurry)", "DARK", "BLOWN OUT")
# A sharpness far above the library's p10 floor does not deserve an ever-growing lead:
# past this multiple of the floor, one more stop of sharpness stops mattering.
SPARSE_SHARPNESS_CAP = 4.0


@dataclass(frozen=True)
class PictureFacts:
    """What a CPU-only install knows about one picture, and where it sits in its group."""

    favourite: bool
    motion: bool
    clear: float
    subject_rung: int
    subject_share: float
    pixel_warning: bool
    people_in_frame: bool
    place: int
    of: int
    taken: str
    banked_lead: bool = False


def picture_facts(
    asset: Any,
    *,
    line: str,
    place: int,
    of: int,
    residual: float | None,
    banked_lead: bool = False,
    clear: float | None = None,
) -> PictureFacts:
    """Read one picture's facts off the asset, its annotation line and its motion residual.

    The line is the full one, flags and people included: the head labels a rules reader needs
    are rendered there and stripped from the line the story reader sees.

    ``clear`` is how clearly the picture shows its people beside the others of its moment
    (`facts.clearest_face.among`). Where nothing compared them, how many it names stands in.

    `banked_lead` is the one thing a rules reader cannot work out for itself: that a banked
    reading named it for its episode. On a library nothing has read it is false and the order is
    the one this reader has always produced.
    """
    visibility = framing_visibility(line)
    return PictureFacts(
        favourite=bool(asset.is_favorite),
        motion=bool(asset.is_video) or (residual is not None and residual >= RESIDUAL_MIN),
        clear=clear
        if clear is not None
        else float(len(asset.people or ()) or len(asset.faces or ())),
        subject_rung=visibility.rung,
        subject_share=visibility.share,
        pixel_warning=any(warning in line for warning in PIXEL_WARNINGS),
        people_in_frame="people=" in line and "people=none" not in line,
        place=place,
        of=of,
        taken=asset.local_taken_at.isoformat(),
        banked_lead=banked_lead,
    )


def representative_key(facts: PictureFacts) -> tuple:
    """Sort key, smallest first."""
    return (
        not facts.favourite,
        # A picture its episode's reading named carries the moment.
        not facts.banked_lead,
        not facts.motion,
        -facts.clear,
        # Hardly a difference in how clear they are: then where the named face stands, and how
        # much of the frame it is. Pictures naming nobody all read zero.
        -facts.subject_rung,
        -facts.subject_share,
        facts.pixel_warning,
        not facts.people_in_frame,
        # Distance from the middle of the burst, doubled so it stays whole.
        abs(2 * facts.place - (facts.of - 1)),
        facts.taken,
    )


def rule_representative_rank(
    assets: Mapping[str, Any],
    lines: Mapping[str, str],
    residuals: Mapping[str, Mapping[str, Any]],
    *,
    leads: Collection[str] = (),
):
    """The rank a no-model reader gives one picture of a group of ``of`` pictures.

    `leads` are the pictures a banked episode reading named: what earlier model answers about
    this library say. It is empty on a library nothing has read.
    """

    def rank(asset_id: str, place: int, of: int, clear: float | None = None) -> tuple:
        return representative_key(
            picture_facts(
                assets[asset_id],
                line=lines.get(asset_id, ""),
                place=place,
                of=of,
                residual=(residuals.get(asset_id) or {}).get("residual"),
                banked_lead=asset_id in leads,
                clear=clear,
            )
        )

    return rank


@dataclass(frozen=True)
class QualityFacts:
    """What a sparse week's best-picture pick needs to know about one candidate.

    This is a different question than `PictureFacts`: no reader has named a lead or
    weighed a burst here, there is no occasion to be representative of yet, so the
    hard filters below (never a screenshot, document, held-back, warned-about or
    under-sharp frame) stand in for the owner's own first pass over the week.
    """

    disqualified: bool
    faces_present: bool
    sharpness_ratio: float
    brightness: float
    distance_from_midweek: float
    taken: str


SOFT = "SOFT (blurry)"


def pixels_disqualify(line: str, *, soft: bool | None = None) -> bool:
    """A line the pixels warn about: soft, dark, blown out or lying on its side.

    Such a picture may still carry a moment nothing better shows; it is never chosen where
    the film can do without it. ``soft``, when given, replaces the line's own SOFT, which
    measures the whole frame and not its subject.
    """
    warned = {warning for warning in _DISQUALIFYING_PIXEL_WARNINGS if warning in line}
    if soft is not None:
        warned = warned - {SOFT} | ({SOFT} if soft else set())
    return bool(warned) or "rotated" in line.lower()


def quality_facts(
    asset: Any,
    *,
    line: str,
    heads: Mapping[str, str],
    standing: int,
    sharpness: float,
    sharpness_floor: float,
    brightness: float,
    distance_from_midweek: float,
    never_auto: bool,
) -> QualityFacts:
    """Read one candidate's hard filters and its sort facts for its week's best pick.

    `heads` are the raw detector labels (`"doc_docling"`, `"screen"`), the same
    vocabulary `RuleStructureReader.standing` reads them in, not the renamed ones an
    annotation line prints for a person.
    """
    screenshot = heads.get("screen", "no") != "no"
    document = heads.get("doc_docling", "photograph") != "photograph"
    disqualified = (
        pixels_disqualify(line)
        or standing < 1
        or sharpness < sharpness_floor
        or screenshot
        or document
        or never_auto
    )
    ratio = min(sharpness / sharpness_floor, SPARSE_SHARPNESS_CAP) if sharpness_floor > 0 else 0.0
    return QualityFacts(
        disqualified=disqualified,
        faces_present=bool(asset.people) or ("people=" in line and "people=none" not in line),
        sharpness_ratio=ratio,
        brightness=brightness,
        distance_from_midweek=distance_from_midweek,
        taken=asset.local_taken_at.isoformat(),
    )


def quality_key(facts: QualityFacts) -> tuple:
    """Sort key, smallest first; a disqualified candidate never wins its week."""
    return (
        facts.disqualified,  # False sorts first: a clean candidate always beats a hard filter
        not facts.faces_present,
        -facts.sharpness_ratio,
        abs(facts.brightness - 128),
        facts.distance_from_midweek,
        facts.taken,
    )


def promote_quality_choice(
    eligible: Sequence[DepictedChoice],
    asset_id: str | None,
    *,
    stands: Callable[[str], bool],
    free: Callable[[str], bool],
) -> list[DepictedChoice]:
    """Surface the picture `read_story` already chose as a sparse week's best picture.

    The moment that carries it is made primary by it and ordered first; every other
    moment of the story follows, unchanged. Nothing here asks a fresh question: the
    quality ranking already ran once, in `read_story`, over the week's whole pool.

    `read_story`'s own hard filters (sharpness, standing, never a screenshot) ran before
    the carrier-admission gate existed for this asset, so they can disagree with it (an
    owner-cleared NSFW hold, a context requirement the quality pass never saw). The chosen
    asset must still stand and be free here, or the week goes short rather than forcing a
    gate-failed member into the primary slot (#2048 review, point B).
    """
    if not asset_id or not (free(asset_id) and stands(asset_id)):
        return []
    surfaced, rest = [], []
    for choice in eligible:
        if asset_id not in choice.members:
            rest.append(choice)
            continue
        if choice.primary != asset_id:
            choice = replace(
                choice, primary=asset_id, alternatives=[a for a in choice.members if a != asset_id]
            )
        surfaced.append(choice)
    return [*surfaced, *rest] if surfaced else []
