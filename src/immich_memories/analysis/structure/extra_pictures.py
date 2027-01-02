"""Extra pictures: what the film left out that may stand beside its shots in a group.

This runs once the film is finished and written down, and only when something would use the
pictures. It never changes a shot. It asks the cheap questions of every picture the film could
have shown, then reads the rest a few at a time and returns every one that may be shown: how
many a group takes, and how long it lasts for it, is the group's business. Few or none is a
normal answer. Only a very large period is not read to its end; it is read from all over the
film's days, starred and better pictures first, and what was left is counted.
"""

from __future__ import annotations

import json
import logging
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from itertools import chain, zip_longest
from operator import itemgetter
from statistics import median
from typing import Any

import numpy as np

from immich_memories.analysis.audience.review_list import exposure_probabilities
from immich_memories.analysis.audience.shareability import allowed
from immich_memories.analysis.audience.verdicts import (
    AudienceBank,
    AudienceGate,
    BankWithoutHolds,
)
from immich_memories.analysis.clips import clip_facts
from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.facts.framing_target import picture_faces
from immich_memories.analysis.film.contract import StructurePlannerPorts, StructurePlanningInput
from immich_memories.analysis.film.material import Material, Wall
from immich_memories.analysis.film.straight_cuts import shot_facts
from immich_memories.analysis.preparation.detectors import MARQO_HEAD
from immich_memories.analysis.stories.shortlist import spread_evenly
from immich_memories.analysis.structure.extra_picture_rules import ExtraPictureRules
from immich_memories.analysis.structure.face_search import Eyes, FaceSearch, whose_time
from immich_memories.analysis.structure.face_series import FacePhoto
from immich_memories.analysis.structure.film_gate import film_gate
from immich_memories.analysis.structure.group_material import (
    STRANGERS,
    THEMES,
    Box,
    ExtraPicture,
    ExtraVideo,
    FacesInTime,
    FilmPhoto,
    GroupMaterial,
    GroupScreen,
    PersonRun,
    Theme,
    movable_photos,
    shape_of,
)
from immich_memories.analysis.structure.person_runs import Posed
from immich_memories.analysis.structure.person_search import Bodies, runs_of_the_person
from immich_memories.analysis.structure.picture_ties import picture_ties
from immich_memories.analysis.structure.pictures_shown import PicturesShown
from immich_memories.analysis.structure.theme_words import MOSTLY, subject_words
from immich_memories.analysis.structure.themes import Seen, ThemeSearch
from immich_memories.api.models import Asset
from immich_memories.planning.distinct_shots import MIN_BEAT_GAP_SECONDS
from immich_memories.planning.one_event import is_one_event
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import ONE_PERSON
from immich_memories.processing.group_person import shown_on
from immich_memories.processing.group_scene import ScenePicture
from immich_memories.processing.shot_layout import FilmScreen
from immich_memories.store.asset_annotations import (
    AssetAnnotationFactRepository,
    StoredAssetAnnotationFacts,
)
from immich_memories.store.cut_measurements import banked_motion_residuals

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
_BURST_GAP = timedelta(seconds=3)
_VIDEO_LOOKS = 24
_SHORTEST_PIECE = 0.6
_LONGEST_PIECE = 2.0
_RISE_DB = 8
_ACTIVITY_PEAK = 3

Rows = Sequence[Mapping[str, Any]]


def group_material(
    cut: Rows,
    source: StructurePlanningInput,
    ports: StructurePlannerPorts,
    material: Material,
    wall: Wall,
    library: AudienceBank,
    story_of: Mapping[str, str],
) -> GroupMaterial:
    """What groups can be made of: this cut's photos, and every usable picture beside it.
    `story_of` is the story selection put each picture in."""
    moment_of = wall.moment_of_asset
    try:
        rules = ExtraPictureRules(source, ports, material, cut)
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

        photos = tuple(
            replace(row, empty=rules.nobody_on(source.assets[row.asset_id]))
            for row in movable_photos(cut, source.assets, moment_of)
        )
        bursts = search.bursts(photos)
        offered = chain(search.found, search.of_themes, *bursts.values())
        dark = search.dark([asset.id for asset in offered])

        def extra(asset: Asset) -> ExtraPicture:
            found = _extra(asset, shots, moment_of, rules.who(asset) or "", quality(asset.id))
            return replace(found, kind=rules.kind(asset), dark=dark.get(asset.id, 0.0))

        extras = list(map(extra, search.found))
        if search.one_event:
            strangers = _strangers(shots, search.found)
            extras = [
                replace(
                    row,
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
            bursts={key: tuple(map(extra, frames)) for key, frames in bursts.items()},
            person_runs=tuple(
                PersonRun(
                    tuple(extra(source.assets[row.asset_id]) for row in run),
                    tuple(row.body.box for row in run),
                )
                for run in runs
            ),
            themes=search.themes,
            of_themes=tuple(map(extra, search.of_themes)),
            alike=search.look_alikes(),
            kinds=rules.kinds(shots),
            likeness=search.likeness,
            ties=picture_ties(
                shots,
                (*search.found, *search.of_themes),
                story_of,
                one_event=search.one_event,
            ),
            heads={} if faces else search.heads(shots, photos, ports.eyes),
            screen=_screen(source, ports),
            faces=FacesInTime(
                tuple(extra(source.assets[face.asset_id]) for face in faces[:-1]),
                faces[-1].asset_id,
                {face.asset_id: face.on_the_screen for face in faces},
            )
            if faces
            else None,
            videos=search.videos(shots, moment_of),
        ).with_people_at_places(chain(shots, search.found))
    except Exception:  # WHY: extra pictures never cost a film; its shots stand without them
        logger.warning("Extra pictures could not be chosen; the film is made without them")
        logger.debug("Choosing extra pictures failed", exc_info=True)
        return GroupMaterial()


def _screen(source: StructurePlanningInput, ports: StructurePlannerPorts) -> GroupScreen | None:
    """How a group's pictures look on the film's screen, by the faces the render frames them by."""
    if source.film_screen is None or ports.with_faces is None:
        return None
    screen, with_faces = source.film_screen, ports.with_faces

    def picture(asset_id: str, box: tuple[int, int]) -> ScenePicture:
        asset = source.assets[asset_id]
        faces = picture_faces(with_faces(asset), screen.subjects)
        width, height = asset.width, asset.height
        if min(width, height) <= 0:
            return ScenePicture(
                1.0, faces.faces, faces.subject_ids, asset_id, scale_mode=screen.look
            )
        pixels = width * min(1.0, box[0] / width, box[1] / height)
        return ScenePicture(
            width / height, faces.faces, faces.subject_ids, asset_id, pixels, scale_mode=screen.look
        )

    return GroupScreen(screen.canvas, picture)


def _place(
    asset: Asset, shots: Sequence[Asset], moment_of: Mapping[str, str]
) -> tuple[int, str, bool]:
    taken, moment = asset.local_taken_at, moment_of.get(asset.id, "")
    same = [shot for shot in shots if moment and moment_of.get(shot.id) == moment]
    beside = min(same or shots, key=lambda shot: (abs(shot.local_taken_at - taken), shot.id))
    return sum(shot.local_taken_at <= taken for shot in shots), beside.id, bool(same)


def _extra(
    asset: Asset,
    shots: Sequence[Asset],
    moment_of: Mapping[str, str],
    who: str,
    quality: float,
) -> ExtraPicture:
    after, beside, same = _place(asset, shots, moment_of)
    return ExtraPicture(
        asset.id,
        asset.local_taken_at,
        moment_of.get(asset.id, ""),
        after=after,
        beside=beside,
        purpose="moment" if same else "period",
        who=who,
        starred=asset.is_favorite,
        quality=quality,
        shape=shape_of(asset),
        place=shot_facts(asset).place,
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


def _camera(asset: Asset) -> tuple[str, str] | None:
    exif = asset.exif_info
    return (exif.make, exif.model) if exif and exif.make and exif.model else None


def _around(taken: datetime, pictures: Sequence[Asset]) -> Sequence[Asset]:
    """Follow the chain both ways from the film's photo, which isn't among the candidates."""
    start = end = bisect_left(pictures, taken, key=lambda a: a.local_taken_at)
    first = last = taken
    while start and first - pictures[start - 1].local_taken_at <= _BURST_GAP:
        start -= 1
        first = pictures[start].local_taken_at
    while end < len(pictures) and pictures[end].local_taken_at - last <= _BURST_GAP:
        last = pictures[end].local_taken_at
        end += 1
    return pictures[start:end]


def _peaks(facts: clip_facts.WindowFacts) -> Iterator[tuple[float, bool]]:
    for sound, bins in ((True, facts.loudness), (False, facts.activity)):
        if not bins:
            continue
        middle = median(value for _, value in bins)
        threshold = middle + _RISE_DB if sound else middle * _ACTIVITY_PEAK
        for peak, value in sorted(bins, key=itemgetter(1), reverse=True):
            if value < threshold or value <= middle:
                break
            yield peak, sound


def _piece(
    asset: Asset, facts: clip_facts.WindowFacts, spoken: Sequence[tuple[float, float]] | None
) -> tuple[float, float, float, bool] | None:
    """Prefer a sound. Keep the whole half-second it was heard in, clear of speech."""
    duration = asset.duration_seconds or 0.0
    if facts.heard is None and facts.loudness and spoken is None:
        # A soundtrack with no speech reading is no proof of silence.
        return None
    first, last = facts.heard or (0.0, duration)
    words = (*facts.speech, *(spoken or ()))
    for peak, sound in _peaks(facts):
        span = _around_peak(peak, first, min(last, duration), words)
        if span:
            return *span, peak, sound
    return None


def _around_peak(
    peak: float, first: float, last: float, words: Sequence[tuple[float, float]]
) -> tuple[float, float] | None:
    end = round(peak + clip_facts.LOUDNESS_BIN_SECONDS, 3)
    if peak < first or end > last:
        return None
    for start, stop in words:
        if stop <= peak:
            first = max(first, stop)
        elif start >= end:
            last = min(last, start)
        else:
            return None
    if round(last - first, 3) < _SHORTEST_PIECE:
        return None
    begins = max(first, min((peak + end - _LONGEST_PIECE) / 2, last - _LONGEST_PIECE))
    return begins, min(last, begins + _LONGEST_PIECE)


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
        self._cut = cut
        self._in_film = tuple(dict.fromkeys(a for row in cut for a in _pictures(row)))
        self._candidates = rules.candidates(frozenset(self._in_film))
        self._offered = frozenset(source.extra_pictures or ())
        self.one_event = is_one_event(
            source.case.product, {asset.local_taken_at.date() for asset in source.assets.values()}
        )
        self._wants_themes = THEMES in source.looks_for and not self.one_event
        self._shown = PicturesShown(ports.thumbnail_hash, ports.scene_print)
        self.found: list[Asset] = []
        self.of_themes: list[Asset] = []
        self.refused: dict[str, set[str]] = defaultdict(set)
        self.left: list[str] = []
        self._waiting: list[Asset] = []
        self.themes: tuple[Theme, ...] = ()

    def run(self) -> None:
        waiting = []
        for asset in self._candidates:
            if reason := self._rules.refusal(asset):
                self.refused[reason].add(asset.id)
            else:
                waiting.append(asset)
        queue = self._in_turns(waiting)
        if queue:
            for asset_id in self._in_film:
                self._shown.add(asset_id)
            if self.one_event:
                self._shown.tell_apart(
                    [tuple(_pictures(row)) for row in self._cut], self._same_beat
                )
        self._waiting = waiting
        in_mind = sum(asset.id in self._offered for asset in queue)
        looked_at = queue[: max(_MOST_LOOKS, in_mind)]
        for start in range(0, len(looked_at), _ROUND):
            for asset in self._passing(looked_at[start : start + _ROUND], self._shown.repeats):
                self.found.append(asset)
                self._shown.add(asset.id)
        self.left = [asset.id for asset in queue[len(looked_at) :]]
        if self._wants_themes:
            self._find_themes(queue)

    def _same_beat(self, one: str, other: str) -> bool:
        first, second = self._source.assets.get(one), self._source.assets.get(other)
        if first is None or second is None:
            return True
        return (
            abs((first.file_created_at - second.file_created_at).total_seconds())
            < MIN_BEAT_GAP_SECONDS
        )

    def _find_themes(self, waiting: Sequence[Asset]) -> None:
        """Find what the film can stop at, once it is known what its other groups may show.

        What is stored about the period names the themes; only the pictures one would show are
        looked at. Where some may not be shown, the next best are, until nothing changes."""
        search = self._subjects([asset.id for asset in waiting])
        shots = {row["asset_id"] for row in self._cut}
        # What looks like something of the film may still be another day of a theme.
        never = set[str]().union(*(ids for why, ids in self.refused.items() if why != "repeat"))
        unasked = {asset.id: asset for asset in waiting if asset.id not in never}
        chosen: dict[str, Asset] = {}
        prints: dict[str, np.ndarray] = {}
        while True:
            # Only what was looked at has a scene print: nothing is opened for this.
            read = {key: self._shown.print_of(key) for key in {*shots, *chosen} - prints.keys()}
            prints |= {key: seen for key, seen in read.items() if seen is not None}
            self.themes = search.themes(prints, never)
            asked = set[str]()
            for theme, about in zip(self.themes, search.about, strict=True):
                asked |= self._ask_for(theme, about, unasked, chosen)
            if not asked:
                break
            never |= asked - chosen.keys()
        found = {asset.id for asset in self.found}
        self.of_themes = [asset for key, asset in chosen.items() if key not in found]
        self.refused.get("repeat", set[str]()).difference_update(found, chosen)
        self.left = [asset_id for asset_id in self.left if asset_id in unasked]

    def _ask_for(
        self,
        theme: Theme,
        about: Collection[str],
        unasked: dict[str, Asset],
        chosen: dict[str, Asset],
    ) -> set[str]:
        """Look at the pictures this theme would show that no theme asked for yet, and say which."""
        offered = dict.fromkeys(chain.from_iterable(place.extras for place in theme.places))
        pictures = [unasked.pop(key) for key in offered if key in unasked]
        repeats = partial(self._repeats_in_theme, about, chosen)
        for start in range(0, len(pictures), _ROUND):
            for asset in self._passing(pictures[start : start + _ROUND], repeats):
                chosen[asset.id] = asset
        return {asset.id for asset in pictures}

    def _repeats_in_theme(
        self, about: Collection[str], chosen: Collection[str], asset_id: str
    ) -> bool:
        """Whether a picture of this theme repeats a shot of the film or one chosen for the theme.
        Two of the theme taken on different days do only when they are copies; all others by the
        rule for any picture."""
        film = {a: row["asset_id"] in about for row in self._cut for a in _pictures(row)}
        day = self._taken(asset_id).date()
        return any(
            self._shown.one_picture(asset_id, other)
            if of_theme and self._taken(other).date() != day
            else self._shown.alike(asset_id, other)
            for other, of_theme in (film | {key: True for key in chosen if key in about}).items()
            if self._shown.readable(other)
        )

    def look_alikes(self) -> dict[str, tuple[str, ...]]:
        """What each picture kept for a theme repeats among the others on offer, by the rule for
        any picture."""
        offered = [asset.id for asset in (*self.found, *self.of_themes)]
        found = {
            one.id: tuple(o for o in offered if o != one.id and self._shown.alike(one.id, o))
            for one in self.of_themes
        }
        return {asset_id: others for asset_id, others in found.items() if others}

    def dark(self, asset_ids: Sequence[str]) -> dict[str, float]:
        """The share of each picture that is black, as preparation measured it."""
        if not asset_ids:
            return {}
        return {
            key: fact.pixel.dark_fraction or 0.0
            for key, fact in self._facts(asset_ids).items()
            if fact.pixel is not None
        }

    def likeness(self, one: str, other: str) -> float | None:
        seen, there = self._shown.print_of(one), self._shown.print_of(other)
        return None if seen is None or there is None else float(seen @ there)

    def _subjects(self, left: Collection[str]) -> ThemeSearch:
        """What the captions and labels of the film's shots and of these pictures speak of."""
        shots = {row["asset_id"]: n for n, row in enumerate(self._cut)}
        facts = self._facts([*shots, *left])
        written = {key: _texts(facts.get(key)) for key in [*shots, *left]}
        described = sum(map(bool, written.values()))
        if left and described < MOSTLY * len(written):
            logger.info(
                "Only %d of the period's %d pictures are described: "
                "the film may have no subject to stop at, and runs by date",
                described,
                len(written),
            )
        words = subject_words(written)
        return ThemeSearch(
            Seen(
                key,
                self._taken(key),
                words[key],
                dict(facts[key].heads) if key in facts else {},
                self._source.gps.get(key),
                shot=key in shots,
                stays=key in shots and self._stays(shots[key]),
            )
            for key in (*shots, *left)
        )

    def _stays(self, place: int) -> bool:
        return not place or len(self._cut[place].get("slot") or ()) > 1

    def _facts(self, asset_ids: Sequence[str]) -> dict[str, StoredAssetAnnotationFacts]:
        """What preparation stored about these pictures; nothing is read anew."""
        editorial = self._source.config.editorial
        bank = AssetAnnotationFactRepository(
            self._source.bank_store,
            description_model=editorial.description_model,
            head_versions=editorial.active_head_versions,
            pixel_producer_key=editorial.pixel_producer_key,
        )
        return {fact.asset_id: fact for fact in bank.facts_for(tuple(asset_ids)).facts}

    def _taken(self, asset_id: str) -> datetime:
        return self._source.assets[asset_id].local_taken_at.replace(tzinfo=None)

    def _screen_for(self, run: str) -> FilmScreen | None:
        """The film's screen, when it may show this run through time; one event is no time
        passing."""
        screen = self._source.film_screen
        if self.one_event or run not in self._source.looks_for:
            return None
        return screen if screen is not None and shown_on(screen.canvas) else None

    def person_runs(self, shots: Sequence[Asset], bodies: Bodies | None) -> list[list[Posed]]:
        """The runs of the film's person. Nothing here keeps a picture from another group."""
        screen = self._screen_for(ONE_PERSON)
        if bodies is None or screen is None:
            return []

        try:
            return runs_of_the_person(
                shots, self._waiting, screen.canvas, bodies, self._shown.copies, self._may_show
            )
        except Exception:  # WHY: a run is one group less, never the others
            logger.warning("Runs of one person could not be looked for; the film goes without")
            logger.debug("Looking for runs of one person failed", exc_info=True)
            return []

    def videos(
        self, shots: Sequence[Asset], moment_of: Mapping[str, str]
    ) -> tuple[ExtraVideo, ...]:
        """Only windows another cut already measured. Never open a clip to find one."""
        if not self._source.config.effects.enabled or not shots:
            return ()
        try:
            return self._video_pieces(shots, moment_of)
        except Exception:  # WHY: a failed video lookup must leave the stills alone
            logger.debug("Looking for extra videos failed", exc_info=True)
            return ()

    def _video_pieces(
        self, shots: Sequence[Asset], moment_of: Mapping[str, str]
    ) -> tuple[ExtraVideo, ...]:
        source = self._source
        days = {shot.local_taken_at.date() for shot in shots}
        left = (
            a
            for a in source.assets.values()
            if a.is_video
            and a.id not in self._in_film
            and any(span.contains(a.local_taken_at) for span in source.case.ranges)
        )

        def priority(a: Asset) -> tuple:
            taken = a.local_taken_at
            return taken.date() not in days, not a.is_favorite, taken, a.id

        candidates = sorted(left, key=priority)[:_VIDEO_LOOKS]
        if not candidates:
            return ()
        speech = source.config.speech
        settings = json.dumps(speech.model_dump(), sort_keys=True)
        producer = clip_facts.facts_producer(settings if speech.enabled else "no-speech")
        digests = {a.id: source_metadata_digest(a) for a in candidates}
        bank = banked_motion_residuals(source.bank_store, digests, producer)
        found = []
        seen = list(self._in_film)
        for asset in candidates:
            key, taken = asset.id, asset.local_taken_at
            row = bank.get(key)
            if not row or self._rules.refusal(asset) not in (None, "weak"):
                continue
            try:
                part = _piece(asset, clip_facts.WindowFacts(**row), source.speech_regions.get(key))
            except (TypeError, ValueError):  # An incomplete window says nothing about this clip.
                continue
            if part and self._clear(asset, seen, burst=True):
                after, beside, _ = _place(asset, shots, moment_of)
                found.append(ExtraVideo(key, taken, *part, after, beside, asset.is_favorite))
                seen.append(key)
        return tuple(found)

    def bursts(self, photos: Sequence[FilmPhoto]) -> dict[str, list[Asset]]:
        """Other frames from the same camera, in capture order, for each photo of the film."""
        cameras: dict[tuple[str, str], list[Asset]] = defaultdict(list)
        for asset in self._candidates:
            if camera := _camera(asset):
                cameras[camera].append(asset)
        found = {}
        for photo in photos:
            camera = _camera(self._source.assets[photo.asset_id])
            if camera is None:
                continue
            kept = self._frames(photo, _around(photo.taken, cameras[camera]))
            if len(kept) >= 3:
                found[photo.asset_id] = spread_evenly(kept, 5)
        return found

    def _frames(self, photo: FilmPhoto, nearby: Sequence[Asset]) -> list[Asset]:
        if len(nearby) < 3 or not self._shown.readable(photo.asset_id):
            return []
        seen = [photo.asset_id]
        kept = []
        for asset in nearby:
            if self._rules.refusal(asset) not in (None, "weak"):
                continue
            if self._clear(asset, seen, burst=True):
                kept.append(asset)
                seen.append(asset.id)
        return kept

    def _may_show(self, asset: Asset) -> bool:
        """Every check on a picture but the one on repeats, of which only a copy is refused."""
        return self._clear(asset, self._in_film)

    def _clear(self, asset: Asset, seen: Sequence[str], *, burst: bool = False) -> bool:
        if not self._shown.readable(asset.id) or any(
            self._shown.copies(asset.id, key) for key in seen
        ):
            return False
        if self._rules.blurred(asset) or not self._reads([asset]):
            return False
        # A burst frame or a short piece of video needn't stand alone. Privacy still applies.
        reason = self._rules.refusal_once_prepared(asset, self._exposure([asset.id]))
        return (reason is None or (burst and reason == "weak")) and self._allowed(asset)

    def faces(
        self, shots: Sequence[Asset], photos: Sequence[FilmPhoto], eyes: Eyes | None
    ) -> list[FacePhoto]:
        """The run of the person's faces, the last on a photo of the film; none for most films."""
        screen = self._screen_for(FACE_RUN)
        if eyes is None or screen is None:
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
            self._shown.copies,
        )
        try:
            return search.found(*whose)
        except Exception:  # WHY: a run is one group less, never the others
            logger.warning("A run of faces could not be looked for; the film goes without")
            logger.debug("Looking for a run of faces failed", exc_info=True)
            return []

    def heads(
        self, shots: Sequence[Asset], photos: Sequence[FilmPhoto], eyes: Eyes | None
    ) -> dict[str, Box]:
        """Where the face of whoever is on most shots is, on the pictures on offer and the film's
        own photos."""
        seen = Counter(person for shot in shots for person in {row.id for row in shot.people})
        if eyes is None or self.one_event or self._source.film_screen is None or not seen:
            return {}
        movable = {photo.asset_id for photo in photos}
        width, height = self._source.film_screen.canvas
        search = FaceSearch(
            [shot for shot in shots if shot.id in movable],
            self.found,
            (round(width), round(height)),
            eyes,
            self._may_show,
            self._shown.copies,
        )
        days = sorted(self._taken(shot.id) for shot in shots)
        try:
            return search.clear(min(seen, key=lambda one: (-seen[one], one)), days[0], days[-1])
        except Exception:  # WHY: a wall is one group less, never the others
            logger.warning("A wall of faces could not be looked for; the film goes without")
            logger.debug("Looking for faces for a wall failed", exc_info=True)
            return {}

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

    def _passing(self, batch: Sequence[Asset], repeats: Callable[[str], bool]) -> Iterator[Asset]:
        """Those of a round that may be shown, one at a time: each is asked about once the ones
        before it have joined."""
        # A repeat or a blurred picture is out before anything is spent on describing it.
        clear = [
            asset for asset in batch if self._keep(asset, self._refused_on_sight(asset, repeats))
        ]
        prepared = self._prepared(clear)
        exposure = self._exposure([asset.id for asset in prepared])
        for asset in prepared:
            if self._keep(asset, self._refused_once_read(asset, exposure, repeats)):
                yield asset

    def _keep(self, asset: Asset, reason: str | None) -> bool:
        if reason is not None:
            self.refused[reason].add(asset.id)
        return reason is None

    def _refused_on_sight(self, asset: Asset, repeats: Callable[[str], bool]) -> str | None:
        if not self._shown.readable(asset.id):
            return "preview"
        if repeats(asset.id):
            return "repeat"
        return "blurred" if self._rules.blurred(asset) else None

    def _refused_once_read(
        self, asset: Asset, exposure: Mapping[str, float], repeats: Callable[[str], bool]
    ) -> str | None:
        if reason := self._rules.refusal_once_prepared(asset, exposure):
            return reason
        # Again: a picture of this round may have joined since.
        if repeats(asset.id):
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


def _pictures(row: Mapping[str, Any]) -> Iterable[str]:
    """What a shot of the film shows: its picture, and the others that play in it."""
    return (row["asset_id"], *(row.get("members") or ()))


def _texts(facts: StoredAssetAnnotationFacts | None) -> list[str]:
    """What was written about a picture. "Insufficient evidence" is no setting."""
    written = (facts.description, facts.setting) if facts else ()
    return [text for text in written if text and "insufficient" not in text.lower()]


def _unit(asset: Asset) -> dict[str, Any]:
    """The picture as the gate reads a shot. A Live Photo contributes its still alone."""
    kind = "video" if asset.is_video else "still"
    return {"asset_id": asset.id, "kind": kind, "favourite": asset.is_favorite}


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
