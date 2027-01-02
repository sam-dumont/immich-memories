"""The passes a settled cut goes through, and the run they mutate.

Once the selection has produced carriers the film is still edited: motion and timing are
resolved over it, later contributions are observed, the family-viewing gate judges it, the
duplicate review reads it and the timing budget trims it. Every one of them mutates the same
run, which is why they sit together, and why the planner beside them keeps only the decisions
that build one.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from itertools import zip_longest
from operator import itemgetter
from pathlib import Path
from typing import Any

from immich_memories.analysis.audience import shareability as _share
from immich_memories.analysis.audience.verdicts import (
    AudienceGate,
    close_share_log,
    open_share_log,
)
from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.clips.unit_motion import measured_motion
from immich_memories.analysis.clips.video_windows import grow_holds, within_era_shares
from immich_memories.analysis.corpus.moment_grouping import (
    MOMENT_WINDOW_MINUTES,
    group_by_time_and_place,
)
from immich_memories.analysis.corpus.video_displays import videos_with_displays
from immich_memories.analysis.film.contract import (
    StructurePlannerPorts,
    StructurePlanningInput,
)
from immich_memories.analysis.film.intent import voiced_era_of
from immich_memories.analysis.film.intent_validation import MIN_CARRIERS
from immich_memories.analysis.film.material import Material, UnitBuilder, Wall
from immich_memories.analysis.selection.completion import (
    ACCEPTED_SHORTFALL_FRACTION,
    RetainedMotion,
)
from immich_memories.analysis.selection.final_hash_review import (
    Admits,
    Voices,
    review_cut_by_cached_hashes,
)
from immich_memories.analysis.selection.picture_admission import PictureAdmission
from immich_memories.analysis.selection.replacement_pool import alternatives_pool
from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.analysis.selection.slot_repeats import SlotRepeats
from immich_memories.analysis.selection.story_time import StoryTime
from immich_memories.analysis.selection.trim import sole_era_shots, trim_to_timing_budget
from immich_memories.analysis.structure.better_video import with_the_better_videos
from immich_memories.analysis.structure.carrier_projection import retire_unprojectable
from immich_memories.analysis.structure.freed_slots import refill_freed_slots
from immich_memories.analysis.structure.record import shave_content_duration
from immich_memories.analysis.structure.story_recuts import shorter_cuts
from immich_memories.analysis.structure.unvouched_filler import (
    FillerEvidence,
    drop_unvouched_filler,
    filler_evidence,
    owner_vouches_for,
)
from immich_memories.analysis.structure.video_parts import Gave, VideoParts
from immich_memories.operations.cut_progress import StageUpdate, announce_stage
from immich_memories.planning.distinct_shots import MIN_BEAT_GAP_SECONDS
from immich_memories.processing.output_canvas import orientation_of
from immich_memories.processing.slot_timing import slot_entrances
from immich_memories.progress_text import Stage
from immich_memories.security import write_secret_file


def announce_count(pictures: int, point: Stage) -> None:
    """The edit's own counts, said out loud instead of only written to a record."""
    announce_stage(StageUpdate(point, params={"pictures": pictures}))


def counted_verdicts(
    verdict_of: Callable[[Mapping[str, Any]], str | None],
    *,
    total: int,
    clock: Callable[[], float] = time.monotonic,
    every_seconds: float = 5.0,
) -> Callable[[Mapping[str, Any]], str | None]:
    """Wrap the family-viewing check so each picture it reads moves a counted stage.

    The check reads one picture at a time and can run for half an hour; without a count the
    run's log has nothing to say between its two stage lines (#2219).
    """
    checked = 0
    last = float("-inf")

    def counted(carrier: Mapping[str, Any]) -> str | None:
        nonlocal checked, last
        verdict = verdict_of(carrier)
        checked += 1
        now = clock()
        done = min(checked, total)
        if now - last >= every_seconds or checked == total:
            last = now
            announce_stage(StageUpdate(Stage.CUT_FAMILY_CHECK, done=done, total=total))
        return verdict

    return counted


@dataclass
class PlanRun:
    """The mutable result of one planning run, before it is written down."""

    carriers: list[dict] = field(default_factory=list)
    cut_carriers: list[dict] = field(default_factory=list)
    selection_stages: dict = field(default_factory=dict)
    shaved: int = 0
    render_timeline: Any = None
    final_content_cap: float = 0.0
    motion_metrics: dict = field(default_factory=dict)
    final_duplicates: dict = field(
        default_factory=lambda: {
            "status": "unavailable",
            "reason": "the duplicate review has not run",
        }
    )
    # Binds a kept carrier's unmeasured Live stitch to its measurement (`measured_stitch`).
    bind_stitch: Callable[[dict], dict] | None = None
    # The shortest the fit may cut a still to; a longer photo duration raises it (#2131).
    still_floor: float = MIN_CARRIER_SECONDS
    # The cut's time on screen, its shared slots counted once (#2468).
    screen: ScreenTime = field(default_factory=ScreenTime)
    # Which way the finished cut's canvas is turned, before any partner joins it.
    orientation: str | None = None
    # Any picture of the period as a row, and why one may not share a kept shot's screen.
    row_of: Callable[[str], dict | None] = lambda _asset: None
    refuses_beside: Callable[..., Any] = lambda _row, _cut: None
    # Each story's share of the time, from the shots the settled selection gave it.
    stories: StoryTime | None = None
    # Chooses a video's part again when its length changes.
    parts: VideoParts = field(default_factory=VideoParts)
    # What each turn of the trim took, so a later trim can hand back what it makes needless.
    given: list[Gave] = field(default_factory=list)

    def screen_seconds(self, carriers: list[dict] | None = None) -> float:
        """Seconds the cut (``carriers``, else the run's own) takes on screen."""
        return self.screen.seconds(self.carriers if carriers is None else carriers)

    def shave(self) -> None:
        """Shorten holds until the cut's screen time fits the cap."""
        self.shaved += shave_content_duration(
            self.carriers,
            self.final_content_cap,
            floor_for_stills=self.still_floor,
            screen_seconds=self.screen.seconds,
            stories=self.stories,
            parts=self.parts,
            given=self.given,
        )


def record_slot_repeats(run: PlanRun, repeats: SlotRepeats, audit_dir: Path) -> None:
    """Mark on each kept shot the neighbours it repeats, so no slot puts two takes of one
    picture side by side (#2468), and the slot it shares (its own id alone for none): the
    render shows these slots as given, on the canvas they were decided on. Keep what was
    read for the audit."""
    readings = repeats.mark(run.carriers)
    layout = run.screen.layout(run.carriers)
    if layout is not None:
        run.orientation = orientation_of(layout.canvas)
        for row in run.carriers:
            slot = layout.slot_of(row["asset_id"])
            row["slot"] = list(slot.asset_ids) if slot else [row["asset_id"]]
    write_secret_file(
        audit_dir / "slot-repeats.private.json",
        json.dumps(
            {
                "readings": [
                    {
                        "shots": [read.first, read.second],
                        "hash_distance": read.hash_distance,
                        "scene_similarity": read.scene_similarity,
                        "repeat": repeats.alike(read.first, read.second),
                    }
                    for read in readings
                ],
                "slots": [list(slot.asset_ids) for slot in layout.slots] if layout else [],
                "entrances": list(slot_entrances(layout.slots)) if layout else [],
                "shots": len(run.carriers),
                "screen_seconds": round(run.screen_seconds(), 3),
                "seconds": round(sum(float(c["seconds"]) for c in run.carriers), 3),
                # Face reads sent to Immich to decide the slots, over the whole selection.
                "face_requests": run.screen.face_requests,
            },
            separators=(",", ":"),
        ),
    )


def resolve_motion_and_timing(
    run: PlanRun, source: StructurePlanningInput, ports: StructurePlannerPorts
) -> None:
    # Reviews must see the rendering that ordinary motion measurement resolved.
    # Completion reuses this instance for survivors and newly retained additions.
    retained_motion = RetainedMotion(ports.resolve_motion, run.bind_stitch)
    run.carriers = retained_motion(run.carriers)
    run.selection_stages["before_picture_review"] = len(run.carriers)
    announce_count(len(run.carriers), Stage.CUT_COUNT_PICTURE_REVIEW)
    # Audience-eligible funded pictures and completion additions reuse prior results.
    run.carriers = retained_motion(run.carriers)
    run.motion_metrics = retained_motion.metrics
    run.carriers = retire_unprojectable(run.carriers, source, run.cut_carriers)
    if ports.moments is not None:
        run.carriers, given_way = with_the_better_videos(
            run.carriers,
            assets=source.assets,
            moments=ports.moments,
            row_of=run.row_of,
            refuses=run.refuses_beside,
            keep=source.owner_required_asset_ids,
        )
        run.cut_carriers.extend(given_way)
    run.stories = StoryTime.of(run.carriers)
    if ports.resolve_windows is not None:
        run.carriers = _grown_holds(run.carriers, source, run.screen, run.stories)
    # The videos whose part is chosen again when their length changes: one an owner's edit
    # fixed is not.
    movable = frozenset(
        c["asset_id"] for c in run.carriers if c["kind"] == "video" and "start_time" not in c
    )
    if ports.resolve_windows is not None:
        run.carriers = ports.resolve_windows(run.carriers)
    asked = {c["asset_id"]: c["seconds"] for c in run.carriers if c["asset_id"] in movable}
    run.parts = VideoParts(movable, ports.resolve_windows, ports.resolve_speech, asked)
    if ports.resolve_speech is not None:
        chosen = {c["asset_id"]: float(c["seconds"]) for c in run.carriers}
        run.carriers = _spoken_within_shares(ports.resolve_speech(run.carriers), chosen, source)
    timing = source.render_timing
    if timing is None:
        return
    if (
        timing.target_seconds != source.case.target_seconds
        or timing.memory_type != source.case.product
    ):
        raise ValueError("Editorial render timing disagrees with the requested memory")

    def content_budget(cs: list[dict]) -> float:
        return timing.resolve(cs, source.assets, run.screen.seconds(cs)).content_budget

    fitted = partial(
        trim_to_timing_budget,
        content_budget_of=content_budget,
        min_seconds=MIN_CARRIER_SECONDS,
        protected=frozenset(source.owner_required_asset_ids),
        vouched=partial(owner_vouches_for, evidence=filler_evidence(source)),
        era_of=voiced_era_of(source.intent),
        floor_for_stills=run.still_floor,
        screen_seconds=run.screen.seconds,
    )
    shares = run.stories
    if ports.resolve_windows is not None and ports.resolve_speech is not None:
        run.carriers = shorter_cuts(
            run.carriers,
            run.parts,
            run.stories,
            content_budget=content_budget(run.carriers),
            screen_seconds=run.screen.seconds,
            floor_for_stills=run.still_floor,
            shots_kept=lambda cs: len(fitted(cs, stories=shares.copy())[0]),
        )
    run.carriers, dropped = fitted(run.carriers, stories=shares)
    run.cut_carriers.extend(dropped)
    run.render_timeline = timing.resolve(run.carriers, source.assets, run.screen_seconds())
    run.final_content_cap = run.render_timeline.content_budget
    run.shave()
    if run.screen_seconds() > run.final_content_cap:
        raise ValueError("Editorial minimum content cannot fit the production title budget")


def _spoken_within_shares(
    carriers: list[dict], chosen: Mapping[str, float], source: StructurePlanningInput
) -> list[dict]:
    """A film about the dates keeps each occurrence's spoken clips within its share of time."""
    if not source.intent.occurrence_is_subject or source.render_timing is None:
        return carriers
    era_of = voiced_era_of(source.intent)
    if era_of is None:
        return carriers
    budget = source.render_timing.resolve(carriers, source.assets).content_budget
    return within_era_shares(carriers, chosen, budget, era_of)


def _grown_holds(
    carriers: list[dict], source: StructurePlanningInput, screen: ScreenTime, stories: StoryTime
) -> list[dict]:
    """The cut with its videos' holds grown into the content budget the film has left (#2090).

    Only a film short by at least one shot's minimum hold is short: anything less is the
    rounding of a full film, which the fit takes back anyway.
    """
    if source.render_timing is None:
        return carriers
    on_screen = screen.seconds(carriers)
    budget = source.render_timing.resolve(carriers, source.assets, on_screen).content_budget
    spare = budget - on_screen
    if spare < MIN_CARRIER_SECONDS:
        return carriers
    # A film about the dates grows each occurrence's videos within its even share of the time.
    era_of = voiced_era_of(source.intent) if source.intent.occurrence_is_subject else None
    return grow_holds(carriers, spare, era_of=era_of, story_room=stories.room(carriers, spare))


def admit_retained_originals(
    run: PlanRun, source: StructurePlanningInput, builder: UnitBuilder
) -> None:
    """Original-byte admission cannot acquire rejected candidates or replace pictures."""
    admitted = [builder.admit_original_motion(carrier) for carrier in run.carriers]
    changed = any(
        before["kind"] != after["kind"]
        for before, after in zip(run.carriers, admitted, strict=True)
    )
    run.carriers = admitted
    if not changed:
        return
    run.shave()
    if source.render_timing is not None:
        resolved = source.render_timing.resolve(run.carriers, source.assets, run.screen_seconds())
        run.final_content_cap = min(run.final_content_cap, resolved.content_budget)
        run.shave()
        run.render_timeline = source.render_timing.resolve(
            run.carriers, source.assets, run.screen_seconds()
        )
        run.final_content_cap = min(run.final_content_cap, run.render_timeline.content_budget)
    if run.screen_seconds() > run.final_content_cap:
        raise ValueError(
            "Original Live still disposition cannot fit without removing selected pictures"
        )


def replacement_offers(pool_for: Callable[[Mapping[str, Any]], Sequence[Mapping[str, Any]]]):
    """Label the audience gate's own pool by where each offer comes from.

    The pool a held carrier draws on is already the moment's other pictures first, in the
    order the quality key ranked them, then the story's unshown moments, and then, once a
    story's own material runs out, other stories' moments that never got a slot. Naming the
    three rungs is all the duplicate review needs to say which one refilled a slot.
    """

    def offers(carrier: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
        moment = set(carrier.get("moment_alternatives") or ())
        own_story = carrier.get("story_episode")
        return [
            (
                "moment"
                if unit.get("asset_id") in moment
                else "story"
                if unit.get("story_episode") == own_story
                else "elsewhere",
                unit,
            )
            for unit in pool_for(carrier)
        ]

    return offers


def _settle_replacements(
    run: PlanRun,
    ports: StructurePlannerPorts,
    added: Mapping[str, dict | None],
    *,
    stage: str,
    era_of: Callable[[str], str | None] | None,
    restore: Collection[str] = (),
) -> set[str]:
    """A refilled slot arrives after motion was resolved and the budget settled.

    Its picture is resolved like any other retained unit, and the film is fitted to the cap
    it was already fitted to, so a replacement cannot buy the film length the trim refused.

    `added` maps each new shot to the one `stage` took out for it, None for one that took
    nobody's place. A partition the film promises a voice to (`era_of`) never pays for a refill
    that does not fit: the shot it replaced comes back when the partition has no other. The
    ids of the shots that came back are returned.
    """
    back: set[str] = set()
    if not added:
        return back
    retained = RetainedMotion(ports.resolve_motion, run.bind_stitch)
    resolved = {
        c["asset_id"]: c for c in retained([c for c in run.carriers if c["asset_id"] in added])
    }
    run.carriers = [resolved.get(c["asset_id"], c) for c in run.carriers]
    if run.final_content_cap <= 0:
        return back
    run.shave()
    # A refill whose own minimum hold (a sentence it cannot cut) runs past the room its slot
    # left does not come in: the removal stands and the slot stays empty, latest refill first.
    for asset, replaced in reversed(list(added.items())):
        if run.screen_seconds() <= run.final_content_cap:
            break
        refill = next((c for c in run.carriers if c["asset_id"] == asset), None)
        if refill is None:
            continue
        run.carriers.remove(refill)
        run.cut_carriers.append(
            refill
            | {
                "reason": "A refill the settled length cannot hold",
                "review_stage": "final-duplicates",
            }
        )
        if replaced is not None and (
            replaced["asset_id"] in restore or _was_the_only_voice(replaced, run.carriers, era_of)
        ):
            back.add(replaced["asset_id"])
            run.carriers = sorted([*run.carriers, replaced], key=itemgetter("taken"))
        run.shave()
    run.cut_carriers = [
        c for c in run.cut_carriers if c["asset_id"] not in back or c.get("review_stage") != stage
    ]
    return back


def _was_the_only_voice(
    shot: dict, rest: Sequence[dict], era_of: Callable[[str], str | None] | None
) -> bool:
    return shot["asset_id"] in sole_era_shots([*rest, shot], era_of)


def final_duplicate_review(
    run: PlanRun,
    ports: StructurePlannerPorts,
    *,
    prior,
    prior_assets: set[str],
    owner_required: Sequence[str] = (),
    replacements_for: Callable[[Mapping[str, Any]], Sequence[tuple[str, Mapping[str, Any]]]]
    | None = None,
    close_family_of: Callable[[str], Collection[str]] = lambda _asset: (),
    admits: Admits,
    prepare: Callable[[Sequence[Mapping[str, Any]]], object] | None = None,
    frame_quality: Callable[[str], tuple[int, float] | None] = lambda _asset: None,
    requested_seconds: float = 0.0,
    voices: Voices | None = None,
) -> None:
    """Audit the completed film, including later contributions and the actual
    resolved render kinds. A removed duplicate never comes back; `refill_after_the_review`
    may give its slot to a frame that shows something new.

    A close family member's only shot never leaves: the review keeps it ahead of its
    look-alike. Every refill passes shared candidate admission against the actual cut,
    including fresh standing and audience facts. A refusal leaves the next offer its turn.

    Nor does the only shot of a partition the film promises a voice to (`voices`), unless
    another picture of that partition takes its place and the film can hold it."""
    protected = sorted(
        (prior_assets - set(prior.get("review_proposed_assets", [])) if prior else set())
        | set(owner_required)
    )
    before_duplicates = run.carriers.copy()
    earlier_collapses = run.final_duplicates.get("collapsed_favourites", ())
    # The preview hashes the burst pass already cached and the scene prints ingest banked ask
    # the repetition question over the whole finished cut, whatever the reader is. No tier
    # sends the pair's pixels to a model: pictures are read once, at ingest.
    run.carriers, run.final_duplicates = review_cut_by_cached_hashes(
        run.carriers,
        thumbnail_hash=ports.thumbnail_hash,
        protected_asset_ids=protected,
        replacements_for=replacements_for,
        scene_print=ports.scene_print,
        close_family_of=close_family_of,
        admits=admits,
        prepare=prepare,
        frame_quality=frame_quality,
        # Folding starred twins never takes a film under the floor where it abstains.
        film_floor=(MIN_CARRIERS, 0.0),
        # Requested duration is a ceiling. A repeated scene cannot earn its place just
        # because distinct replacements ran out; the intent check reports the shortfall.
        content_floor=0.0,
        voices=voices,
    )
    # Refinement must retain the draft's explicit starred-twin history. The
    # invariant checker still requires its keeper to survive in the final cut.
    run.final_duplicates["collapsed_favourites"] = [
        *earlier_collapses,
        *run.final_duplicates["collapsed_favourites"],
    ]
    known = {carrier["asset_id"] for carrier in before_duplicates}
    refilled = [c for c in run.carriers if c["asset_id"] not in known]
    run.final_duplicates["status"] = (
        "incomplete" if run.final_duplicates["incomplete"] else "complete"
    )
    removed = {row["asset_id"]: row for row in run.final_duplicates["removals"]}
    run.cut_carriers.extend(
        carrier
        | {
            "reason": "Final visual duplicate of retained source "
            + removed[carrier["asset_id"]]["keeper"],
            "review_stage": "final-duplicates",
        }
        for carrier in (*before_duplicates, *refilled)
        if carrier["asset_id"] in removed
    )
    by_asset = {carrier["asset_id"]: carrier for carrier in before_duplicates}
    back = _settle_replacements(
        run,
        ports,
        {
            row["replacement"]: by_asset[asset]
            for asset, row in removed.items()
            if "replacement" in row
        },
        stage="final-duplicates",
        era_of=voices.era_of if voices else None,
    )
    for name in ("removals", "collapsed_favourites") if back else ():
        run.final_duplicates[name] = [
            row for row in run.final_duplicates[name] if row["asset_id"] not in back
        ]


STILL_VIDEO_STAGE = "measured-motion"


def refuse_still_videos(
    run: PlanRun,
    gates: PictureAdmission,
    residuals: Mapping[str, dict[str, Any]],
    *,
    protected: Collection[str] = (),
) -> None:
    """Put the draft's videos to the standing gate again, now that their frames are measured.

    The draft takes a video as moving by what it is. One in which nothing moves has only its
    picture to stand on, and leaves its place to the passes that fill the film.
    """
    still = [
        carrier
        for carrier in run.carriers
        if carrier.get("kind") == "video"
        and carrier["asset_id"] not in protected
        and not measured_motion(residuals.get(carrier["asset_id"], {}) | {"kind": "video"})
    ]
    gates.settle(still, {})
    refused = {carrier["asset_id"] for carrier in still if not gates.stands_alone(carrier, {})}
    run.cut_carriers.extend(
        carrier
        | {
            "reason": "a video in which nothing moves, and its picture doesn't stand alone",
            "review_stage": STILL_VIDEO_STAGE,
        }
        for carrier in run.carriers
        if carrier["asset_id"] in refused
    )
    run.carriers = [c for c in run.carriers if c["asset_id"] not in refused]


def refill_after_the_review(
    run: PlanRun,
    ports: StructurePlannerPorts,
    *,
    frames_for: Callable[[Mapping[str, Any]], Sequence[dict]],
    admits: Admits,
    one_event: bool,
) -> None:
    """Offer the slots the review and the still videos emptied, once, to further frames of the
    stories that lost them (`structure.freed_slots`). A picture any pass took out stays out, and
    so does one with no cached preview: nothing could say whether it repeats the film."""
    gone = {row["asset_id"] for row in run.cut_carriers}
    removals = {row["asset_id"]: row for row in run.final_duplicates.get("removals", ())}
    freed = [
        carrier
        for carrier in run.cut_carriers
        if carrier.get("review_stage") == STILL_VIDEO_STAGE
        or (carrier["asset_id"] in removals and "replacement" not in removals[carrier["asset_id"]])
    ]
    seated = refill_freed_slots(
        run.carriers,
        freed,
        frames_for=lambda lost: [
            row
            for row in frames_for(lost)
            if row["asset_id"] not in gone and ports.thumbnail_hash(row["asset_id"])
        ],
        admits=admits,
        seconds_of=run.screen.seconds,
        budget=run.final_content_cap,
        # As the selection fills it (`story_planner`): an event's film goes up to its length.
        tolerance=0.0 if one_event else ACCEPTED_SHORTFALL_FRACTION,
    )
    if not seated:
        return
    run.carriers = sorted([*run.carriers, *seated.values()], key=itemgetter("taken"))
    _settle_replacements(
        run,
        ports,
        {row["asset_id"]: None for row in seated.values()},
        stage="final-duplicates",
        era_of=None,
    )
    shown = {carrier["asset_id"] for carrier in run.carriers}
    for lost, row in seated.items():
        if row["asset_id"] in shown and lost in removals:
            removals[lost]["replacement"] = row["asset_id"]


EXPORT_REPLACED = (
    "a suspected edited export (no camera make, a name no camera writes): "
    "footage of its moment took its place"
)
EXPORT_NO_VOICE = (
    "a suspected edited export, the only shot its year had: no other picture of the year could "
    "take its place, and a saved clip never speaks for a year"
)
EXPORT_WOULD_OPEN = "a suspected edited export, and the film would open on it"
EDITED_EXPORTS_STAGE = "edited-exports"


def _record_display_cut(run: PlanRun, shot: dict, reason: str) -> None:
    run.cut_carriers.append(shot | {"reason": reason, "review_stage": EDITED_EXPORTS_STAGE})


def _outside_photo(row: Mapping[str, Any], displays: Collection[str]) -> bool:
    return (
        row["kind"] in {"still", "live-still", "live-motion"}
        and row["asset_id"] not in displays
        and not any(key in displays for key in row.get("video_ids", ()))
    )


def _covers_recording(shot: dict, photo: Mapping[str, Any], assets: Mapping[str, Any]) -> bool:
    # A long recording can straddle capture groups. Compare with the whole source,
    # even when the editor only uses a few seconds near the beginning.
    if any(not shot.get(k) or shot[k] != photo.get(k) for k in ("event", "story_episode")):
        return False
    try:
        length = float(shot.get("raw_seconds") or 0)
        gap = datetime.fromisoformat(photo["taken"]) - datetime.fromisoformat(shot["taken"])
    except (ValueError, TypeError):
        return False
    if length <= 0:
        return False
    pair = [assets.get(row["asset_id"]) for row in (shot, photo)]
    if None in pair:
        return -MIN_BEAT_GAP_SECONDS < gap.total_seconds() < length + MIN_BEAT_GAP_SECONDS
    # The editor may split one capture group into several pictured moments. Recheck
    # just this pair, so a chain of intermediate frames cannot bridge distant views.
    window = MOMENT_WINDOW_MINUTES + (length / 60 if gap.total_seconds() >= 0 else 0)
    return len(group_by_time_and_place(pair, window)) == 1


def _demote_displays(
    run: PlanRun,
    displays: Collection[str],
    required: Collection[str],
    replacements_for: Callable[[Mapping[str, Any]], Sequence[tuple[str, Mapping[str, Any]]]],
    admits: Admits,
    assets: Mapping[str, Any],
) -> dict[str, dict]:
    """Prefer a photo of the moment or an already chosen view of the same stretch."""
    replaced: dict[str, dict] = {}
    outside = [c for c in run.carriers if c.get("moment") and _outside_photo(c, displays)]
    covered = {c["moment"] for c in outside}
    for shot in run.carriers.copy():
        if (
            not shot.get("moment")
            or shot["asset_id"] not in displays
            or shot["asset_id"] in required
        ):
            continue
        if shot["moment"] in covered or any(_covers_recording(shot, c, assets) for c in outside):
            run.carriers.remove(shot)
        else:
            offers = [
                unit
                for rung, unit in replacements_for(shot)
                if _outside_photo(unit, displays)
                and (
                    (rung == "moment" and unit.get("moment") == shot["moment"])
                    or _covers_recording(shot, unit, assets)
                )
            ]
            rest = [c for c in run.carriers if c is not shot]
            row = _footage_for(shot, offers, rest, admits)
            if row is None:
                continue
            run.carriers[run.carriers.index(shot)] = row
            replaced[row["asset_id"]] = shot
            covered.add(shot.get("moment"))
        _record_display_cut(run, shot, "A photo shows this moment without the gauges")
    return replaced


def _displays_in_cut(
    run: PlanRun,
    ports: StructurePlannerPorts,
    motion_residuals: Mapping[str, Mapping[str, Any]] | None,
) -> set[str]:
    # Refinement can bring a video back and remove all the views that showed its gauges.
    # Keep those views as visual evidence only, near their peers in the bounded comparison.
    videos = [c for c in run.carriers if c["kind"] == "video"]
    references = [c for c in run.cut_carriers if c.get("kind") == "video"]
    ordered = sorted([*videos, *references], key=itemgetter("taken"))
    displays = videos_with_displays(
        [c["asset_id"] for c in ordered], ports.cached_preview, motion_residuals
    )
    displays.update(row["asset_id"] for row in ordered if row.get("fixed_display"))
    for row in ordered:
        if row["asset_id"] in displays:
            row["fixed_display"] = True
    selected = displays.intersection(c["asset_id"] for c in videos)
    # Discard the draft verdict before judging a returned view, even if it stays.
    run.cut_carriers = [
        c
        for c in run.cut_carriers
        if c.get("review_stage") != EDITED_EXPORTS_STAGE or c["asset_id"] not in selected
    ]
    return selected


def _drop_repeat_displays(
    run: PlanRun, displays: Collection[str], required: Collection[str]
) -> None:
    views = [c for c in run.carriers if c.get("moment") and c["asset_id"] in displays]
    covered = {c["moment"] for c in views if c["asset_id"] in required}
    # The planner's extra view can precede its primary view in capture order.
    for shot in sorted(views, key=lambda c: bool(c.get("depth"))):
        if shot["asset_id"] in required or shot["moment"] not in covered:
            covered.add(shot["moment"])
            continue
        run.carriers.remove(shot)
        _record_display_cut(run, shot, "Another video with gauges already shows this moment")


def demote_edited_exports(
    run: PlanRun,
    ports: StructurePlannerPorts,
    *,
    replacements_for: Callable[[Mapping[str, Any]], Sequence[tuple[str, Mapping[str, Any]]]],
    admits: Admits,
    era_of: Callable[[str], str | None] | None = None,
    pictures_of_era: Callable[[Mapping[str, Any]], Sequence[Mapping[str, Any]]] = lambda _c: (),
    owner_required: Collection[str] = (),
    motion_residuals: Mapping[str, Mapping[str, Any]] | None = None,
    assets: Mapping[str, Any] | None = None,
) -> dict[str, dict]:
    """A suspected edited export keeps its slot only when nothing else can fill it (#2783).

    Its metadata says an app made it (`corpus.name_filter.edited_export_suspect`), which is a
    suspicion, never a verdict: a genuine clip somebody renamed looks the same. So it is never
    refused; the first offer of the duplicate review's own pool that the film admits and that is
    no suspect itself takes its place, and when nothing does, it stays at its short hold. A film
    never opens on one. A shot the owner starred or asked for (`owner_required`) is their answer
    and stays.

    `era_of` is the partition the film promises a voice to (`film.intent.voiced_era_of`), None
    when it promises none. A suspect is never a partition's voice: nothing the app reads tells a
    recorded video game from a clip a relative sent. Any admitted picture of the partition
    (`pictures_of_era`) comes before it, and with none the partition is left out. Those
    partitions are returned with the suspect each one lost.
    """
    voices: dict[str, dict] = {}
    displays = _displays_in_cut(run, ports, motion_residuals)
    chosen = set(owner_required) | {c["asset_id"] for c in run.carriers if c.get("favourite")}
    replaced = _demote_displays(run, displays, chosen, replacements_for, admits, assets or {})
    # A display without a view from outside keeps its moment, even if its file looks edited.
    owner_required = set(owner_required) | displays
    for carrier in [c for c in run.carriers if _suspect(c, owner_required)]:
        rest = [c for c in run.carriers if c is not carrier]
        era = _voiced_by_a_suspect(carrier, rest, era_of, owner_required)
        offers = [unit for _rung, unit in replacements_for(carrier)]
        if era is not None:
            offers.extend(pictures_of_era(carrier))
        row = _footage_for(
            carrier, [o for o in offers if o["asset_id"] not in displays], rest, admits
        )
        if row is not None:
            run.carriers[run.carriers.index(carrier)] = row
            replaced[row["asset_id"]] = carrier
        elif era is None:
            continue
        else:
            run.carriers.remove(carrier)
        if era is not None:
            voices[era] = carrier
        reason = EXPORT_REPLACED if row is not None else EXPORT_NO_VOICE
        run.cut_carriers.append(carrier | {"reason": reason, "review_stage": EDITED_EXPORTS_STAGE})
    run.carriers.sort(key=itemgetter("taken"))
    _drop_suspects_at_the_opening(run, era_of, owner_required)
    # A view with gauges is real coverage. Keep it if the photo cannot fit.
    _settle_replacements(
        run, ports, replaced, stage=EDITED_EXPORTS_STAGE, era_of=None, restore=displays
    )
    _drop_repeat_displays(run, displays, chosen)
    return _missing_voices(voices, run.carriers, era_of)


def _missing_voices(
    voices: dict[str, dict], carriers: Sequence[dict], era_of: Callable[[str], str | None] | None
) -> dict[str, dict]:
    """An era remains represented if another shot survived the final cut."""
    shown = {era_of(str(c["taken"])) for c in carriers} if era_of else set()
    return {era: carrier for era, carrier in voices.items() if era not in shown}


def _suspect(carrier: Mapping[str, Any], owner_required: Collection[str]) -> bool:
    chosen = carrier.get("favourite") or carrier["asset_id"] in owner_required
    return bool(carrier.get("edited_export")) and not chosen


def _voiced_by_a_suspect(
    carrier: Mapping[str, Any],
    rest: Sequence[Mapping[str, Any]],
    era_of: Callable[[str], str | None] | None,
    owner_required: Collection[str],
) -> str | None:
    """The promised partition that has nothing but suspects in the cut, this one among them."""
    if era_of is None or (era := era_of(str(carrier["taken"]))) is None:
        return None
    real = any(not _suspect(c, owner_required) and era_of(str(c["taken"])) == era for c in rest)
    return None if real else era


def _footage_for(
    carrier: Mapping[str, Any],
    offers: Sequence[Mapping[str, Any]],
    rest: Sequence[Mapping[str, Any]],
    admits: Admits,
) -> dict[str, Any] | None:
    """The first offer that is no suspect and that the film admits in this suspect's place."""
    seen = {c["asset_id"] for c in (*rest, carrier)}
    for unit in offers:
        if unit.get("asset_id") in seen or unit.get("edited_export"):
            continue
        seen.add(unit["asset_id"])
        row = (
            {key: carrier[key] for key in _share.STORY_CONTEXT_KEYS if key in carrier}
            | dict(unit)
            | {"replaces_edited_export": carrier["asset_id"]}
        )
        if admits(row, rest):
            return row
    return None


def _drop_suspects_at_the_opening(
    run: PlanRun, era_of: Callable[[str], str | None] | None, owner_required: Collection[str]
) -> None:
    while (
        run.carriers
        and _suspect(run.carriers[0], owner_required)
        and any(not c.get("edited_export") for c in run.carriers)
        and run.carriers[0]["asset_id"] not in sole_era_shots(run.carriers, era_of)
    ):
        run.cut_carriers.append(
            run.carriers.pop(0)
            | {"reason": EXPORT_WOULD_OPEN, "review_stage": EDITED_EXPORTS_STAGE}
        )


def frame_quality_of(source) -> Callable[[str], tuple[int, float] | None]:
    """How many faces Immich found on a picture and how sharp it is, for starred twins."""

    def quality(asset_id: str) -> tuple[int, float] | None:
        asset = source.assets.get(asset_id)
        if asset is None:
            return None
        faces = max(len(asset.people or ()), len(getattr(asset, "faces", None) or ()))
        sharpness = (source.pixel_facts.get(asset_id) or (None, None))[0]
        return faces, float(sharpness or 0.0)

    return quality


def seat_again_after_review(
    run: PlanRun,
    ports: StructurePlannerPorts,
    seat: Callable[[list[dict]], list[dict]],
    *,
    era_of: Callable[[str], str | None] | None = None,
) -> None:
    """Seat a close family member again when a pass after the seat took their only shot.

    The seat runs on the draft; the audience gate, the timing trim and the duplicate reviews
    all come after it and can each remove a frame. The finished film is checked once more, a
    frame that gives up its place is on the cut record, and a new seat is resolved and fitted
    like any refilled slot. When the film can't hold it, a partition the film promises a voice
    to (`era_of`) gets the only shot it gave up back.
    """
    before = run.carriers
    seated = seat(before)
    known = {c["asset_id"] for c in before}
    kept = {c["asset_id"] for c in seated}
    run.cut_carriers.extend(
        carrier
        | {
            "reason": "Gave its place to a close family member's only shot",
            "review_stage": "family-seat",
        }
        for carrier in before
        if carrier["asset_id"] not in kept
    )
    run.carriers = sorted(seated, key=lambda c: str(c.get("taken", "")))
    # A seat takes the position of the frame that gave up its place; the others are appended.
    _settle_replacements(
        run,
        ports,
        {
            new["asset_id"]: old
            for old, new in zip_longest(before, seated)
            if new["asset_id"] not in known
        },
        stage="family-seat",
        era_of=era_of,
    )


def trim_to_timing(
    run: PlanRun, source, record, *, protected: frozenset[str] = frozenset()
) -> None:
    """The production title budget depends on what was selected (a divider per month shown):
    a memory across ten years holds ten dividers. Fit the minimum content to that budget now,
    dropping from the least weighed stories, rather than dying in the tail's guard."""
    if source.render_timing is None:
        return
    run.carriers, dropped = trim_to_timing_budget(
        run.carriers,
        lambda cs: (
            source.render_timing.resolve(cs, source.assets, run.screen.seconds(cs)).content_budget
        ),
        MIN_CARRIER_SECONDS,
        protected=protected,
        vouched=partial(owner_vouches_for, evidence=filler_evidence(source)),
        era_of=voiced_era_of(source.intent),
        floor_for_stills=run.still_floor,
        screen_seconds=run.screen.seconds,
    )
    run.cut_carriers.extend(dropped)
    record("timing-trim", {"dropped": [c["asset_id"] for c in dropped], "kept": len(run.carriers)})


def apply_audience_gate(
    run: PlanRun, gate: AudienceGate, selection, material: Material, wall: Wall, *, admits: Admits
) -> dict:
    before_privacy = run.carriers.copy()
    run.carriers, share_log = _share.apply_gate(
        # Same temporal family does not establish editorial equivalence. Let the
        # existing bounded assembly decision judge a new contribution after privacy.
        run.carriers,
        verdict_of=counted_verdicts(gate.verdict_of, total=len(run.carriers)),
        # Story-first has no ladder to fall back on: the moment's own other pictures are
        # the only replacements a held carrier can have.
        pool_for=alternatives_pool(selection, material.units, wall.anchor_label),
        audience=gate.audience,
        admits=admits,
        prepare=gate.read_ahead,
    )
    open_share_log(share_log, funded_acquisition={})
    run.selection_stages["after_shareability"] = len(run.carriers)
    close_share_log(
        share_log,
        gate,
        never_auto_excluded=material.builder.never_auto_excluded,
        anchor_label=wall.anchor_label,
        ineligible=material.ineligible,
    )
    gate.exclude_refused_members(before_privacy)
    return share_log


def drop_filler_nothing_vouches_for(run: PlanRun, evidence: FillerEvidence, record) -> None:
    """Every rules-drafted film's last pass: filler that shows nothing leaves, and no pass refills it."""
    run.carriers, dropped = drop_unvouched_filler(run.carriers, evidence)
    run.cut_carriers.extend(
        carrier
        | {
            "reason": "Filler with no indicator that the frame head reads as showing nothing",
            "review_stage": "unvouched-filler",
        }
        for carrier in dropped
    )
    run.selection_stages["after_unvouched_filler"] = len(run.carriers)
    record(
        "unvouched-filler",
        {
            "dropped": [
                {"asset_id": c["asset_id"], "frame_kind": evidence.frame_kind_of(c["asset_id"])}
                for c in dropped
            ],
            "kept": len(run.carriers),
        },
    )
