"""Effects on, off or broken, a film has the shots and the timing it had before the step existed."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories import generate_dynamic, generate_groups
from immich_memories.analysis.dynamic import cost, step
from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, join_overlaps
from immich_memories.analysis.dynamic.rules import LOOKS_BACK
from immich_memories.analysis.dynamic.saved import (
    DYNAMIC_PLAN_FILE,
    keep_dynamic_plan,
    read_dynamic_plan,
)
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import (
    Need,
    Passage,
    Picture,
    Unit,
    plan_record,
)
from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.api.models import AssetType
from immich_memories.config.loader import Config
from immich_memories.generate_beat_redraws import BeatStills
from immich_memories.generate_dynamic import (
    CannotDraw,
    SourceMissing,
    planned_units,
    with_dynamic_units,
)
from immich_memories.generate_music_first import make_film_music, planned_film
from immich_memories.generate_saved_cut import CutRenderRequest
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.drawn_joins import DRAWN_JOINS, PUNCH, WHIP, DrawnJoin
from immich_memories.processing.editorial_timing import (
    bind_editorial_timeline,
    build_editorial_timing_policy,
)
from immich_memories.processing.film_timeline import lay_out, shots_shown
from immich_memories.processing.join_policy import clip_facts
from immich_memories.processing.join_spares import with_spare_pictures
from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
from immich_memories.processing.planned_clips import planned_clips
from immich_memories.processing.remote_render_plan import build_render_request, planned_cut
from immich_memories.processing.render_inputs import RENDER_INPUTS_FILE, write_render_inputs
from immich_memories.processing.render_worker_abilities import worker_abilities
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout
from immich_memories.processing.timeline_preview import cards_before, film_sequence
from immich_memories.processing.video_assembler import VideoAssembler
from tests.conftest import make_clip
from tests.render_workers import with_worker
from tests.test_dynamic_fit import day, faces, group, join
from tests.test_dynamic_plan import Maker, fails
from tests.test_editorial_owner_edits import original_params, timing_policy_for_params
from tests.test_editorial_selected_preparation import _film
from tests.test_editorial_source_route import photo
from tests.test_generate_saved_cut import _render
from tests.test_group_material import vetted

pytestmark = pytest.mark.usefixtures("effects_on")

LEVEL = "IMMICH_MEMORIES_EFFECTS__LEVEL"


# --- making a film -------------------------------------------------------------------------


def _library(every=1):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    pictures = [photo(f"picture-{n:02}", at=first + timedelta(days=n * every)) for n in range(24)]
    for picture in pictures:
        picture.is_favorite = True
    return pictures


def _made(directory, every=1, product="monthly_highlights", transition=None, **kept):
    """A no-model film of the library: its attempt folder."""
    timing = build_editorial_timing_policy(
        config=Config(), target_seconds=60, memory_type=product, transition=transition
    )
    _film(
        directory,
        _library(every),
        tier="basic",
        render_timing=timing,
        product=product,
        until=datetime(2024, 2, 29, 23, 59, tzinfo=UTC) + timedelta(days=24 * (every - 1)),
        **kept,
    )
    [inputs] = directory.glob(f"artifacts/**/{RENDER_INPUTS_FILE}")
    return inputs.parent


def _cut_of(attempt):
    """Everything the render reads of a cut, and the plan's own shots and lengths."""
    inputs = json.loads((attempt / RENDER_INPUTS_FILE).read_text())
    plan = json.loads((attempt / "plan.private.json").read_text())
    return inputs, [(row["asset_id"], row["seconds"], row["kind"]) for row in plan["carriers"]]


@pytest.fixture(scope="module")
def today(tmp_path_factory):
    """The film with effects off."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(LEVEL, "off")
        # WHY: `_film` points the process at its own store; the module fixture puts it back.
        patch.setenv("IMMICH_MEMORIES_DATABASE_URL", "")
        attempt = _made(tmp_path_factory.mktemp("today"))
    assert not (attempt / DYNAMIC_PLAN_FILE).exists()
    return _cut_of(attempt)


@pytest.fixture(scope="module")
def straight(tmp_path_factory):
    """The same film with effects on: its shots on straight cuts."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(LEVEL, "auto")
        # WHY: as above, for this one's own store.
        patch.setenv("IMMICH_MEMORIES_DATABASE_URL", "")
        return _cut_of(_made(tmp_path_factory.mktemp("straight")))


def test_the_film_these_tests_make_is_full(today):
    inputs, shots = today

    budget = inputs["binding"]["timeline"]["content_budget"]
    assert len(shots) >= 10
    assert sum(seconds for _, seconds, _ in shots) > 0.9 * budget


def test_effects_on_choose_the_same_shots_in_a_film_as_long(tmp_path, today, straight):
    attempt = _made(tmp_path)

    assert _cut_of(attempt) == straight
    recorded = json.loads((attempt / "plan.private.json").read_text())
    assert (
        recorded["content_seconds"] == recorded["duration_realization"]["selected_content_seconds"]
    )
    assert [row[0] for row in straight[1]] == [row[0] for row in today[1]]
    # What two shots had in common in a fade is gone from both: the film is as long as it was.
    long = [inputs["binding"]["timeline"]["target_duration"] for inputs, _ in (today, straight)]
    assert long[0] == long[1]
    assert all(cut[1] <= plain[1] for cut, plain in zip(straight[1], today[1], strict=True))
    assert today[0]["format"] == "editorial-render-inputs-v1"
    plan = read_dynamic_plan(attempt)
    # What the step makes of its own: joins between two shots, which take no time.
    assert {unit.kind for unit in plan.units} <= {"join"}
    assert plan.lengths == {}


@pytest.mark.parametrize("every", [1, 4])
@pytest.mark.parametrize("activity", ["playing", "sports", "eating-drinking"])
@pytest.mark.parametrize("product", ["monthly_highlights", "special_day", "trip", "year_in_review"])
def test_no_effect_drops_moves_or_swaps_a_shot(tmp_path, monkeypatch, product, activity, every):
    """The cut without effects is in the film with them: complete and in its order, whatever the
    film is about and however lively it is."""

    def shots(name, level):
        monkeypatch.setenv(LEVEL, level)
        activities = {picture.id: activity for picture in _library(every)}
        return _cut_of(_made(tmp_path / name, every, product, activities=activities))[1]

    without, with_effects = shots("without", "off"), shots("with", "auto")

    assert len(without) > 5
    assert [row[0] for row in with_effects] == [row[0] for row in without]


class Middle(Maker):
    """A wall of the three shots in the middle of whatever cut it gets."""

    def units(self, cut):
        self.cuts.append(cut)
        half = len(cut.shots) // 2
        members = [shot.asset_id for shot in cut.shots[half - 1 : half + 2]]
        wall = group(*members, least=16, comfortable=22)
        yield replace(wall, pictures=tuple(replace(row, starred=True) for row in wall.pictures))


def test_a_group_leaves_the_cut_whole_and_the_same_library_gives_the_same_plan(
    tmp_path, monkeypatch, straight
):
    maker = Middle()
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: maker,))

    first, second = _made(tmp_path / "first"), _made(tmp_path / "second")

    assert _cut_of(first) == _cut_of(second) == straight
    kept = [(attempt / DYNAMIC_PLAN_FILE).read_bytes() for attempt in (first, second)]
    assert kept[0] == kept[1]
    assert [unit.kind for unit in read_dynamic_plan(first).units] == ["group"]
    # The maker saw the cut the render plays, with everything selection wrote about it.
    cut = maker.cuts[0]
    segments = straight[0]["segments"]
    assert {s.asset_id: s.seconds for s in cut.shots} == {
        key: end - start for key, (start, end) in segments.items()
    }
    assert all(shot.favourite and shot.facts["asset_id"] == shot.asset_id for shot in cut.shots)


def test_makers_see_the_dates_and_the_month_cards_of_the_cut(tmp_path, monkeypatch):
    maker = Middle()
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: maker,))

    _made(tmp_path, every=4, product="year_in_review")

    [cut] = maker.cuts
    months = [shot.taken_at.month for shot in cut.shots]
    assert len(set(months)) > 1
    # The title already opens the first month.
    opens = [n for n in range(1, len(months)) if months[n - 1] != months[n]]
    cards = {n: shot.card for n, shot in enumerate(cut.shots) if shot.card}
    assert cards == {n: f"month_divider_{months[n]:02}" for n in opens}
    assert cut.shortest_photo < cut.longest_photo


def _with_activities(directory, tier, activities):
    """The shots of a film whose pictures the small classifiers read this way."""
    timing = build_editorial_timing_policy(
        config=Config(), target_seconds=60, memory_type="monthly_highlights"
    )
    selected, _ = _film(
        directory, _library(), tier=tier, activities=activities, render_timing=timing
    )
    return selected


@pytest.mark.parametrize("tier", ["basic", "gpu", "full"])
def test_makers_see_what_goes_on_in_a_picture_on_every_tier(tmp_path, monkeypatch, tier):
    seen = {}

    class Reads(Maker):
        def units(self, cut):
            seen.update({shot.asset_id: cut.look(shot.asset_id).lively for shot in cut.shots})
            return ()

    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Reads(),))
    activities = {
        picture.id: "eating-drinking" if n % 2 else "playing"
        for n, picture in enumerate(_library())
    }

    selected = _with_activities(tmp_path, tier, activities)

    assert seen == {asset_id: activities[asset_id] == "playing" for asset_id in selected}
    assert set(seen.values()) == {True, False}


@pytest.mark.parametrize("tier", ["basic", "gpu", "full"])
def test_a_film_of_lively_shots_dives_or_swings_between_two_of_them(tmp_path, tier):
    _with_activities(tmp_path, tier, dict.fromkeys((p.id for p in _library()), "playing"))

    [plan] = tmp_path.glob(f"artifacts/**/{DYNAMIC_PLAN_FILE}")
    assert {unit.effect for unit in read_dynamic_plan(plan.parent).units} & {PUNCH, WHIP}


def test_makers_are_built_for_the_film_from_its_run_folder(tmp_path, monkeypatch, straight, caplog):
    films = []

    def reads_an_earlier_step(film):
        films.append(film)
        (film.artifact_dir / "routes.private.json").read_text()

    def middle(film):
        films.append(film)
        return Middle()

    builders = (reads_an_earlier_step, lambda _film: None, middle)
    monkeypatch.setattr(step, "_MAKERS", builders)

    attempt = _made(tmp_path)

    # The one whose file isn't there is skipped; the others and the cut don't notice.
    assert _cut_of(attempt) == straight
    assert [unit.kind for unit in read_dynamic_plan(attempt).units] == ["group"]
    assert len([r for r in caplog.records if "could not be prepared" in r.message]) == 1
    film = films[-1]
    assert film.artifact_dir == attempt
    assert film.date_ranges
    assert film.product
    with pytest.raises(AttributeError):
        film.product = "trip"


@pytest.mark.parametrize("where", ["maker", "step", "cut"])
def test_a_step_that_fails_costs_the_film_nothing(tmp_path, monkeypatch, straight, where):
    if where == "maker":
        monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(RuntimeError("a bug")),))
    elif where == "step":
        monkeypatch.setattr(
            "immich_memories.analysis.dynamic.step.film_seed", lambda *_args: fails()
        )
    else:
        monkeypatch.setattr(
            "immich_memories.analysis.runtime.cut_effects.settled_cut", lambda *_args: fails()
        )

    assert _cut_of(_made(tmp_path)) == straight


# --- rendering it --------------------------------------------------------------------------

COUNT = 14


@pytest.fixture
def cut(tmp_path):
    """A saved cut of fourteen 4 s photos, one a day, `chosen-3` a video; the 49 s asked for
    leave no room beside them."""
    params = original_params(tmp_path)
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    clips = [
        make_clip(f"chosen-{n}", duration=12, file_created_at=first + timedelta(days=n))
        for n in range(COUNT)
    ]
    for n, clip in enumerate(clips):
        if n != 3:
            clip.asset.type = AssetType.IMAGE
    params = replace(
        params,
        clips=clips,
        clip_segments={clip.asset.id: (0, 4) for clip in clips},
        editorial_selections=tuple(
            EditorialSelection(clip.asset.id, 0, 4, "motion" if n == 3 else "still", None)
            for n, clip in enumerate(clips)
        ),
        shot_layout=ShotLayout((1920, 1080)),
        target_duration_seconds=49,
        timeline_plan=None,
    )
    policy = timing_policy_for_params(params)
    timeline = policy.resolve(
        [{"asset_id": clip.asset.id, "seconds": 4} for clip in clips],
        {clip.asset.id: clip.asset for clip in clips},
    )
    ids = [clip.asset.id for clip in clips]
    params.editorial_render_timing = bind_editorial_timeline(policy, timeline, ids)
    params.timeline_plan = timeline
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    write_render_inputs(
        attempt,
        params.clips,
        params.editorial_selections,
        params.clip_segments,
        params.editorial_render_timing,
    )
    (attempt / "plan.private.json").write_text(
        json.dumps({"carriers": [{"asset_id": key} for key in ids]})
    )
    return replace(params, editorial_attempt_dir=attempt), attempt


def _planned(params, *makers, allowed=0.0, **card):
    """Keep a dynamic plan beside the saved cut, as making it would have; `card` before a shot."""
    shots = tuple(
        CutShot(
            key,
            end - start,
            moving=key == "chosen-3",
            taken_at=day(n),
            card=card.get(key.replace("-", "_")),
        )
        for n, (key, (start, end)) in enumerate(params.clip_segments.items())
    )
    extras = {key for maker in makers for unit in maker.proposed for key in unit.extra}
    keep_dynamic_plan(
        lambda: DynamicStep(7, makers, vetted(*extras)),
        lambda: SettledCut(shots, 5.0, allowed_seconds=allowed),
        params.editorial_attempt_dir,
    )
    assert read_dynamic_plan(params.editorial_attempt_dir).units


def wall(*numbers, least=16, comfortable=22, **fields):
    return group(*(f"chosen-{n}" for n in numbers), least=least, comfortable=comfortable, **fields)


class Drawer:
    """Draws any unit as one file, `late` seconds longer than asked; or fails."""

    def __init__(self, late: float = 0.0, breaks_on: str | None = None) -> None:
        self.late, self.breaks_on, self.asked = late, breaks_on, []

    def __call__(self, asked, clips, studio):
        self.asked.append(asked)
        if self.breaks_on in asked.unit.chosen:
            raise OSError("no such font")
        shown = clips[0] if clips else AssemblyClip(Path(), 1.0)
        return replace(shown, path=Path("wall.mp4"), duration=asked.seconds + self.late)


@pytest.fixture(autouse=True)
def drawn_files_play(request, monkeypatch):
    """A `Drawer` names a file it never writes; the tests with real files check them for real."""
    if "real_files" not in request.fixturenames:
        monkeypatch.setattr(generate_dynamic, "check_plays", lambda _path, _seconds: None)


@pytest.fixture(autouse=True)
def extra_pictures_are_there(monkeypatch):
    """WHY: these films are drawn without Immich; `test_generate_extra_pictures` asks a fake one."""
    monkeypatch.setattr(
        generate_dynamic, "picture_files", lambda _params, ids, _directory: dict.fromkeys(ids)
    )


class Stills:
    def __init__(self, can: bool = True) -> None:
        self.works = can

    def can(self, clip):
        return self.works and clip.is_photo

    def __call__(self, clip):
        return replace(clip, path=Path(f"{clip.asset_id}-again.mp4"))


@pytest.fixture
def drawer(monkeypatch):
    drawing = Drawer()
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": drawing})
    return drawing


def _clips(params):
    """The cut's prepared shots, before anything is drawn, as the render makes them: a photo's
    has no `captured_at` (`render_single_photo`)."""
    planned, request = planned_cut(params)
    clips = planned_clips(planned, request["plan"]["clips"], Path("sources"))
    return [replace(clip, captured_at=None) if clip.is_photo else clip for clip in clips]


def _settings():
    return AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(28))


def _shown(params, clips=None, stills=None, titles=None):
    clips = _clips(params) if clips is None else clips
    settings = _settings()
    settings.title_screens = titles
    made, extra = with_dynamic_units(
        params, clips, settings, params.editorial_attempt_dir / "run", stills or Stills()
    )
    return clips, made, extra


def _only_holds_longer(made, clips):
    """The cut's own shots, its photos with the time of the groups it lost and nothing else new."""
    for shown, own in zip(made, clips, strict=True):
        assert own.duration <= shown.duration <= (5 if own.is_photo else own.duration)
        assert replace(shown, duration=own.duration, path=own.path) == own


def _shots(clips):
    return [cell.asset_id for clip in clips for cell in (clip.cells or (clip,))]


ALL = [f"chosen-{n}" for n in range(COUNT)]


def test_a_cut_from_before_the_plan_renders_its_shots(cut, monkeypatch, caplog):
    params, attempt = cut

    handed = _render(params, attempt, monkeypatch, CutRenderRequest(llm_title=False))
    clips, made, extra = _shown(handed)

    assert made is clips
    assert extra == 0
    assert not [row for row in caplog.records if "effects" in row.message]


def test_a_saved_cut_replays_the_plan_it_kept(cut, monkeypatch, drawer):
    params, attempt = cut
    _planned(params, Maker(wall(6, 7, 8)))

    handed = _render(params, attempt, monkeypatch, CutRenderRequest(llm_title=False))
    clips, made, extra = _shown(handed)

    assert _shots(made) == ALL
    [one] = [clip for clip in made if clip.cells]
    assert one.asset_id == "chosen-6"
    assert one.duration == pytest.approx(22 * 0.6)
    lengths = read_dynamic_plan(attempt).lengths
    assert {c.asset_id: c.duration for c in made if c.path.name.endswith("again.mp4")} == lengths
    overlaps = 2 * 2 * params.transition_duration  # two joins between days went with the shots
    before, after = (sum(clip.duration for clip in film) for film in (clips, made))
    assert extra == pytest.approx(after - before + overlaps, abs=0.01)


def test_the_title_pass_checks_the_film_the_plan_made(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7, 8)))
    clips, settings = _clips(params), _settings()
    intervals = settings.certified_content_intervals
    intervals.update({clip.asset_id: (0.0, clip.duration) for clip in clips})

    made, _ = with_dynamic_units(
        params, clips, settings, params.editorial_attempt_dir / "run", Stills()
    )

    assert intervals == {clip.asset_id: (0.0, clip.duration) for clip in made}


def test_an_effect_this_version_cannot_draw_leaves_the_shots_as_they_are(cut, monkeypatch):
    params, _ = cut
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {})
    _planned(params, Maker(wall(6, 7, 8)))

    clips, made, extra = _shown(params)

    assert made is clips
    assert extra == 0


def test_a_heavy_effect_on_the_processor_makes_no_promise_about_speed(
    cut, drawer, monkeypatch, caplog
):
    params, _ = cut
    params.config.hardware.enabled = False
    # WHY: use the test drawer for a heavy effect without drawing a 4K wall.
    monkeypatch.setitem(cost.LEVELS, "wall", (Level.HEAVY, Level.HEAVY))
    _planned(params, Maker(wall(5, 6)))

    _, made, _ = _shown(params)

    assert any(clip.cells for clip in made)
    assert "Drawing heavy effects on the processor" in caplog.text
    assert "it takes long" not in caplog.text


@pytest.mark.parametrize(
    ("level", "left"),
    [
        ("off", []),
        ("light", ["chosen-9"]),
        ("medium", ["chosen-5", "chosen-9"]),
        ("auto", ["chosen-5", "chosen-9"]),
    ],
)
def test_what_takes_more_than_the_level_set_since_is_left_out(
    cut, drawer, monkeypatch, level, left
):
    params, _ = cut
    monkeypatch.setitem(cost.LEVELS, "wall", (Level.LIGHT, Level.LIGHT))
    monkeypatch.setitem(cost.LEVELS, "mosaic", (Level.MEDIUM, Level.HEAVY))
    monkeypatch.setitem(generate_dynamic._DRAWERS, "mosaic", generate_dynamic._DRAWERS["wall"])
    _planned(params, Maker(replace(wall(5, 6), effect="mosaic")), Maker(wall(9, 10)))
    assert len([clip for clip in _shown(params)[1] if clip.cells]) == 2
    params.config.effects.level = level

    clips, made, _ = _shown(params)

    assert [clip.asset_id for clip in made if clip.cells] == left
    assert _shots(made) == ALL
    if level == "off":
        assert made is clips


@pytest.mark.parametrize("damage", ["not json", "{}", "[]", "edited"])
def test_a_damaged_plan_renders_exactly_the_cut(cut, drawer, caplog, damage):
    params, attempt = cut
    _planned(params, Maker(wall(6, 7, 8)))
    kept = attempt / DYNAMIC_PLAN_FILE
    kept.write_text(
        kept.read_text().replace("chosen-6", "chosen-5") if damage == "edited" else damage
    )

    clips, made, extra = _shown(params)

    assert made is clips
    assert extra == 0
    assert [row.levelname for row in caplog.records] == ["WARNING"]


@pytest.mark.parametrize("fault", [{"breaks_on": "chosen-6"}, {"late": 0.5}])
def test_a_group_that_cannot_be_drawn_falls_back_alone(cut, monkeypatch, caplog, fault):
    params, _ = cut
    _planned(params, Maker(wall(5, 6), wall(9, 10)))
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": Drawer(**fault)})

    clips, made, _ = _shown(params)

    assert _shots(made) == ALL
    left = ["chosen-9"] if "breaks_on" in fault else []
    assert [clip.asset_id for clip in made if clip.cells] == left
    if not left:
        _only_holds_longer(made, clips)
    assert [row.levelname for row in caplog.records] == ["WARNING"] * (2 - len(left))


def test_a_group_whose_own_photo_is_gone_from_immich_plays_its_shots(cut, monkeypatch, caplog):
    params, _ = cut
    _planned(params, Maker(wall(5, 6)))
    asked = []

    class Gone:
        def download_asset(self, asset_id, _path, **_which):
            asked.append(asset_id)
            raise ImmichNotFoundError("gone", status_code=404)

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": generate_groups.draw_group})
    # WHY: a group needs an upright film and enough pictures, and this cut has neither.
    monkeypatch.setattr(generate_groups, "slot_canvas", lambda *_: (1080, 1920))
    monkeypatch.setattr(generate_groups, "_with_a_place", lambda asked, *_: asked)

    clips, made, _ = _shown(replace(params, client=Gone()))

    assert asked
    _only_holds_longer(made, clips)
    assert [row.levelname for row in caplog.records] == ["WARNING"]


def test_photos_that_cannot_be_shortened_give_up_the_effects_that_need_them(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7, least=26, comfortable=29)))

    assert [clip for clip in _shown(params)[1] if clip.cells]
    clips, made, extra = _shown(params, stills=Stills(can=False))

    assert made is clips
    assert extra == 0


@pytest.mark.parametrize("change", ["removed", "replaced"])
def test_an_owner_s_edit_drops_only_the_group_it_touches(cut, drawer, change):
    params, _ = cut
    _planned(params, Maker(wall(5, 6), wall(9, 10)))
    clips = _clips(params)
    if change == "removed":
        del clips[6]
    else:
        clips[6] = replace(clips[6], asset_id="sibling")

    _, made, _ = _shown(params, clips)

    assert _shots(made) == [clip.asset_id for clip in clips]
    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-9"]


@pytest.mark.parametrize("variant", [False, True])
def test_a_missing_source_leaves_the_rest_of_the_group(cut, drawer, variant):
    params, _ = cut
    fewer = (Need(2, 8, 10),) if variant else ()
    _planned(params, Maker(wall(6, 7, 8, variants=fewer)))
    clips = _clips(params)
    del clips[7]

    _, made, _ = _shown(replace(params, departed_sources=("chosen-7",)), clips)

    assert _shots(made) == [key for key in ALL if key != "chosen-7"]
    assert [clip.duration for clip in made if clip.cells] == ([6.0] if variant else [])


def test_a_pair_merged_at_the_group_s_border_is_never_cut_in_two(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7), wall(10, 11)))
    clips = _clips(params)
    pair = replace(clips[7], cells=tuple(clips[7:9]))
    clips[7:9] = [pair]

    _, made, _ = _shown(params, clips)

    assert pair in made
    assert _shots(made) == ALL
    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-7", "chosen-10"]


def test_a_group_can_take_a_whole_pair(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7, 8)))
    clips = _clips(params)
    clips[7:9] = [replace(clips[7], cells=tuple(clips[7:9]))]

    _, made, _ = _shown(params, clips)

    assert _shots(made) == ALL
    assert [len(clip.cells) for clip in made if clip.cells] == [3]


def test_a_join_is_drawn_by_the_assembler_from_the_clip_before_it(cut, drawer, monkeypatch):
    params, _ = cut
    monkeypatch.setattr(generate_dynamic, "_JOINS", frozenset({"swipe"}))
    _planned(
        params, Maker(wall(6, 7), join("chosen-7", "chosen-8"), join("chosen-10", "chosen-11"))
    )

    _, made, _ = _shown(params)

    joined = {clip.asset_id: clip.drawn_join.into for clip in made if clip.drawn_join is not None}
    assert joined == {"chosen-6": "chosen-8", "chosen-10": "chosen-11"}
    # How long the two overlap stays the join policy's to say.
    assert {clip.outgoing_transition for clip in made} == {None}


@pytest.mark.parametrize("effect", ["wall", "mosaic"])
@pytest.mark.parametrize("join_effect", sorted(DRAWN_JOINS))
@pytest.mark.parametrize("side", ["leaves", "enters"])
def test_every_layout_beside_every_join_is_what_the_film_plays(
    cut, monkeypatch, caplog, effect, join_effect, side
):
    params, _ = cut
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {effect: Drawer()})
    _planned(params, Maker(replace(wall(6, 7), effect=effect)))
    settings = _settings()
    made, _ = with_dynamic_units(
        params, _clips(params), settings, params.editorial_attempt_dir / "run", Stills()
    )
    at = next(n for n, clip in enumerate(made) if clip.moments is not None)
    # The map before or after it says itself how its neighbour goes into it; so does a join.
    first = at if side == "leaves" else at - 1
    into = DrawnJoin(join_effect, made[first + 1].asset_id, {"seed": 1})
    made[first] = replace(made[first], drawn_join=into)
    monkeypatch.setattr(BeatStills, "__call__", lambda _self, clip: replace(clip, path=Path("x")))
    stills = BeatStills(params, made, params.editorial_attempt_dir, settings)

    film = with_spare_pictures(made, ["cut"] * (len(made) - 1), 30, 15, stills)

    assert film[at].path == made[at].path
    assert settings.unit_lengths.not_shown(film) == 0
    film[at] = replace(film[at], path=Path("one photo of it.mp4"))
    assert settings.unit_lengths.not_shown(film) == 1


@pytest.mark.parametrize(("lost", "undrawn", "said"), [(0, 0, 0), (2, 0, 1), (1, 1, 0)])
def test_the_run_says_when_a_planned_effect_is_not_in_the_film(caplog, lost, undrawn, said):
    """One whose file gave no frame is in `undrawn`, and was told of already."""
    settings = _settings()
    settings.unit_lengths = SimpleNamespace(not_shown=lambda _clips: lost)
    settings.undrawn = {f"unit-{n}": () for n in range(undrawn)}

    VideoAssembler(settings).engine._report_units_not_shown([])

    told = [row.getMessage() for row in caplog.records if row.levelname == "WARNING"]
    assert len(told) == said
    assert all(message.startswith(f"{lost} of the film's planned effects") for message in told)


def test_a_group_s_pictures_come_in_at_their_planned_moments(cut, drawer):
    params, _ = cut
    unit = wall(6, 7, 8)
    moments = [replace(row, enters=n * 4.0) for n, row in enumerate(unit.pictures)]
    _planned(params, Maker(replace(unit, pictures=tuple(moments), leaves=20.0)))

    _shown(params)

    [asked] = drawer.asked
    assert asked.enters == pytest.approx((0, 2.4, 4.8))
    assert asked.leaves == pytest.approx(12.0)


def test_a_drawn_unit_keeps_the_shots_it_stands_for_and_what_its_video_has_left(cut, drawer):
    params, _ = cut
    slow = Unit("shot", (Picture("chosen-3"),), "wall", seconds=4.0, speed=0.5)
    _planned(params, Maker(wall(6, 7), slow))
    clips = _clips(params)
    clips[3].tail_reach = 0.3

    _, made, _ = _shown(params, clips)

    drawn = {clip.asset_id: clip for clip in made if clip.instead}
    assert {key: clip.instead for key, clip in drawn.items()} == {
        "chosen-3": (clips[3],),
        "chosen-6": (clips[6], clips[7]),
    }
    # At half speed 0.3 s of the source plays for 0.6 s.
    assert drawn["chosen-3"].tail_reach == pytest.approx(0.6)


def _playing(params, *numbers, speech=()):
    """These photos as Live Photos that play for the 4 s they had; somebody speaks in them for
    `speech`, None when nobody could check."""
    names = {f"chosen-{n}" for n in numbers}
    for clip in params.clips:
        if clip.asset.id not in names:
            continue
        companion = f"{clip.asset.id}-motion"
        clip.asset.live_photo_video_id = companion
        material = LiveRenderMaterial((LiveSourceEntry(clip.asset.id, companion, 0, 0, 12),))
        clip.live_burst_still_ids = list(material.still_ids)
        clip.live_burst_video_ids = list(material.video_ids)
        clip.live_burst_trim_points = list(material.trim_points)
        clip.live_burst_shutter_timestamps = list(material.shutter_timestamps)
        clip.live_burst_material = material.as_dict()
        clip.editorial_live_manifest = {
            "version": "editorial-live-render-v1",
            "material": material.as_dict(),
            "selected_interval": [0, 4],
        }
    record = params.editorial_attempt_dir / "plan.private.json"
    cut = json.loads(record.read_text())
    heard = {} if speech is None else {"speech_regions": list(speech)}
    for row in cut["carriers"]:
        row |= {"kind": "live-motion", **heard} if row["asset_id"] in names else {}
    record.write_text(json.dumps(cut))
    return replace(
        params,
        editorial_selections=tuple(
            replace(row, render_mode="motion", has_music=True) if row.asset_id in names else row
            for row in params.editorial_selections
        ),
    )


def _with_sound(clips):
    """The prepared shots, those that play with sound and a little picture past their end."""
    more = {"has_music": True, "tail_reach": 0.3, "sound_margins": Path("sound.wav")}
    return [clip if clip.is_photo else replace(clip, **more) for clip in clips]


def test_a_group_shows_the_photo_of_a_live_photo_that_plays_and_none_of_its_sound(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7)))
    params = _playing(params, 6, 7)
    clips = _with_sound(_clips(params))
    assert not clips[6].is_photo

    _, made, _ = _shown(params, clips)

    [drawn] = [clip for clip in made if clip.instead]
    assert drawn.instead == (clips[6], clips[7])
    for shown in (drawn, *drawn.cells):
        assert shown.is_photo
        assert (shown.has_music, shown.tail_reach, shown.sound_margins) == (False, 0.0, None)


def test_the_film_laid_out_for_its_song_has_the_group_as_a_photo_without_sound(cut, tmp_path):
    params, _ = cut
    _planned(params, Maker(wall(6, 7)))
    params = _playing(params, 6, 7)

    laid_out = planned_units(params, build_render_request(params), tmp_path)["plan"]["clips"]

    [group_row] = [row for row in laid_out if "members" in row]
    assert (group_row["render_mode"], group_row["has_music"]) == ("still", False)
    assert [row["render_mode"] for row in group_row["members"]] == ["motion", "motion"]


@pytest.mark.parametrize("speech", [[[0.5, 2.0]], None])
def test_a_live_photo_somebody_may_speak_in_plays_on_its_own(cut, drawer, speech):
    params, _ = cut
    _planned(params, Maker(wall(6, 7)))
    params = _playing(params, 6, speech=speech)
    clips = _with_sound(_clips(params))

    _, made, _ = _shown(params, clips)

    assert made == clips


def test_a_live_photo_that_plays_ends_earlier_to_make_room_for_a_group(cut, drawer):
    params, _ = cut
    others = [n for n in range(COUNT) if n not in {3, 6, 7}]
    _planned(params, Maker(wall(6, 7)))
    params = _playing(params, *others)
    clips = _with_sound(_clips(params))

    _, made, _ = _shown(params, clips)

    assert [clip for clip in made if clip.instead]
    was = {clip.asset_id: clip for clip in clips}
    shorter = [clip for clip in made if not clip.instead and clip.duration < 4]
    assert shorter
    for clip in shorter:
        before = was[clip.asset_id]
        assert (clip.path, clip.is_photo, clip.sound_margins) == (before.path, False, None)
        # What it doesn't show any more is past its end now.
        assert clip.duration + clip.tail_reach == pytest.approx(4.3)


def test_the_shortest_photo_at_render_follows_the_configured_length(cut, drawer):
    params, _ = cut
    params.config.photos.duration = 4.4
    _planned(params, Maker(wall(6, 7, least=16, comfortable=17)))

    _, made, _ = _shown(params)

    # Two photos free 8 s and leave 1 s of joins; the group takes 9.6 to 10.2 s.
    assert [clip for clip in made if clip.cells]
    assert min(clip.duration for clip in made if clip.is_photo) >= 3.9


# --- the cards between its shots, and the units without any shot ----------------------------


def _cards(**changed):
    return TitleScreenSettings(show_month_dividers=True, **changed)


def _moved_to_march(clips, first):
    """The shots from `first` on taken a month later."""
    later = timedelta(days=29)
    moved = [
        replace(clip, date=at.isoformat(), captured_at=clip.captured_at and at.isoformat())
        for clip in clips[first:]
        for at in [datetime.fromisoformat(clip.date) + later]
    ]
    return clips[:first] + moved


def test_a_card_the_plan_did_not_know_still_splits_no_group(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7, 8), wall(10, 11)))
    clips = _moved_to_march(_clips(params), 7)

    _, made, _ = _shown(params, clips, titles=_cards())

    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-10"]
    assert cards_before(made, _cards()) == cards_before(clips, _cards())
    assert list(cards_before(made, _cards())) == ["chosen-7"]


def test_a_month_s_only_pictures_keep_their_card_when_they_move_into_a_group(cut, drawer):
    params, _ = cut
    _planned(params, Maker(wall(7, 8)))
    clips = _moved_to_march(_clips(params), 7)
    clips = _moved_to_march(clips, 9)

    _, made, _ = _shown(params, clips, titles=_cards())

    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-7"]
    assert list(cards_before(made, _cards()).items()) == [
        ("chosen-7", "month_divider_03"),
        ("chosen-9", "month_divider_04"),
    ]


def test_a_group_that_would_move_a_place_card_falls_back(cut, drawer):
    params, _ = cut
    trip = _cards(memory_type="trip")
    # One day on the road: a card for A, then two hops of 20 km, each too short for its own.
    # A group of A and B that has A's place would make them one hop of 40.
    road = {9: (45.0, "A"), 10: (45.0, "A"), 11: (45.2, "B")}
    clips = [
        replace(
            clip,
            latitude=road.get(n, (44.0, "Z") if n < 9 else (45.4, "C"))[0],
            longitude=7.0,
            location_name=road.get(n, (44.0, "Z") if n < 9 else (45.4, "C"))[1],
            captured_at=day(min(n, 9) + n / 100).isoformat(),
            date=day(min(n, 9)).date().isoformat(),
        )
        for n, clip in enumerate(_clips(params))
    ]
    before = cards_before(clips, trip)
    assert before["chosen-9"] == "location_A"
    assert "chosen-12" not in before
    _planned(params, Maker(wall(5, 6), wall(10, 11)))

    _, made, _ = _shown(params, clips, titles=trip)

    assert cards_before(made, trip) == before
    assert _shots(made) == ALL
    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-5"]


def test_a_shared_screen_from_two_towns_costs_the_film_none_of_its_effects(cut, drawer):
    """The card planner sees one clip there, with the place of its first photo. Counted one by
    one, the second photo's town asked for a card the film doesn't have."""
    params, _ = cut
    trip = _cards(memory_type="trip")
    clips = [
        replace(
            clip,
            latitude=45.0 if n == 5 else 44.0,
            longitude=7.0,
            location_name="B" if n == 5 else "A",
        )
        for n, clip in enumerate(_clips(params))
    ]
    clips[4:6] = [replace(clips[4], cells=tuple(clips[4:6]))]
    before = cards_before(clips, trip)
    _planned(params, Maker(wall(8, 9), wall(10, 11)))

    _, made, _ = _shown(params, clips, titles=trip)

    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-4", "chosen-8", "chosen-10"]
    assert cards_before(made, trip) == before


def test_a_passage_plays_its_shots_together_beside_a_group_of_extra_pictures(
    cut, tmp_path, monkeypatch, drawer
):
    """The shots keep the whole screen: the group beside them holds none of them."""
    params, attempt = cut
    extras = faces("before", "chosen-9", taken=day(8.9).isoformat())
    looks_back = replace(extras, kind="group", options={LOOKS_BACK: day(5).isoformat()})
    _planned(params, Maker(looks_back))
    plan = replace(read_dynamic_plan(attempt), passages=(Passage(("chosen-5", "chosen-9")),))
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))
    together = ["chosen-8", "chosen-5", "unit-x0", "chosen-9", "chosen-10"]

    _, made, _ = _shown(params)
    asked = _music_request(params, tmp_path, monkeypatch)["assembly_clips"]

    for played in ([clip.asset_id for clip in clips] for clips in (made, asked)):
        assert played[played.index("chosen-8") :][:5] == together


def test_only_the_shots_of_a_passage_have_no_day_written_on_them(cut, drawer):
    params, attempt = cut
    extras = faces("before", "chosen-9", taken=day(8.9).isoformat())
    looks_back = replace(extras, kind="group", options={LOOKS_BACK: day(5).isoformat()})
    _planned(params, Maker(looks_back))
    plan = replace(read_dynamic_plan(attempt), passages=(Passage(("chosen-5", "chosen-9")),))
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))

    _, made, _ = _shown(params)

    assert {clip.asset_id for clip in made if clip.undated} == {"chosen-5", "chosen-9"}


@pytest.mark.parametrize(
    ("places", "hidden"),
    [(("Shore", "Shore"), False), (("Shore", "Town"), True), (("Shore", None), True)],
)
def test_a_passage_names_its_place_when_all_its_shots_are_from_there(cut, drawer, places, hidden):
    params, attempt = cut
    extras = faces("before", "chosen-9", taken=day(8.9).isoformat())
    looks_back = replace(extras, kind="group", options={LOOKS_BACK: day(5).isoformat()})
    _planned(params, Maker(looks_back))
    plan = replace(read_dynamic_plan(attempt), passages=(Passage(("chosen-5", "chosen-9")),))
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))
    at = dict(zip(("chosen-5", "chosen-9"), places, strict=True))
    clips = [replace(c, location_name=at.get(c.asset_id, "Home")) for c in _clips(params)]

    _, made, _ = _shown(params, clips)

    assert {clip.asset_id for clip in made if clip.unplaced} == (set(at) if hidden else set())


def test_a_passage_without_its_group_goes_back_to_the_dates_and_says_so(cut, monkeypatch, caplog):
    params, attempt = cut
    extras = faces("before", "chosen-9", taken=day(8.9).isoformat())
    looks_back = replace(extras, kind="group", options={LOOKS_BACK: day(5).isoformat()})
    _planned(params, Maker(looks_back))
    plan = replace(read_dynamic_plan(attempt), passages=(Passage(("chosen-5", "chosen-9")),))
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))

    def fails_to_draw(_asked, _clips, _studio):
        raise CannotDraw("no such font")

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": fails_to_draw})
    _, made, _ = _shown(params)

    assert _shots(made) == ALL
    assert "1 of the film's 1 themed moments are left out" in caplog.text


def test_an_opening_stands_after_the_title_and_an_ending_before_its_card(cut, drawer):
    params, _ = cut
    opening, ending = faces("opening"), faces("ending")
    ending = replace(
        ending, pictures=tuple(replace(p, asset_id=f"y{n}") for n, p in enumerate(ending.pictures))
    )
    _planned(params, Maker(opening, ending))
    titles = _cards()

    clips, made, extra = _shown(params, titles=titles)

    assert [made[0].asset_id, made[-1].asset_id] == ["unit-x0", "unit-y0"]
    assert (made[0].extra, made[0].captured_at) == (True, clips[0].captured_at)
    assert shots_shown(made) == COUNT
    assert _shots(made[1:-1]) == ALL
    order = [clip.asset_id for clip in film_sequence(made, titles)]
    assert order[:3] == ["title_screen", "unit-x0", "chosen-0"]
    assert order[-3:] == ["chosen-13", "unit-y0", "ending_screen"]
    assert extra <= sum(clip.duration for clip in clips) * 0.08
    times, _ = lay_out(made, ["cut"] * COUNT, 0.0)
    assert list(times) == ALL


def test_an_extra_picture_that_cannot_be_fetched_leaves_the_smaller_layout(cut, monkeypatch):
    params, _ = cut
    asked = []

    def draws(ask, clips, _studio):
        asked.append(ask.unit.extra)
        if "gone" in ask.unit.extra:
            raise SourceMissing("gone")
        return replace(clips[0], path=Path("wall.mp4"), duration=ask.seconds)

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": draws})
    smaller = wall(9, 10, extra=["y", "gone"], variants=(Need(3, 10, 12),))
    smaller = replace(
        smaller,
        pictures=tuple(
            replace(p, asset_id="gone2" if p.asset_id == "gone" else p.asset_id)
            for p in smaller.pictures
        ),
    )
    _planned(params, Maker(wall(6, 7, extra=["x", "gone"], variants=(Need(3, 10, 12),)), smaller))

    _, made, _ = _shown(params)

    assert _shots(made) == ALL
    assert {c.asset_id: c.duration for c in made if c.cells} == pytest.approx(
        {"chosen-6": 7.2, "chosen-9": 10.8}
    )
    # What could be drawn is not drawn again.
    assert asked == [("x", "gone"), ("y", "gone2"), ("x",)]


def _film_seconds(params, clips):
    """How long they play with the overlaps of their joins."""
    policy = params.editorial_render_timing["policy"]
    fades = join_overlaps(
        [clip_facts(clip) for clip in clips], policy["transition"], policy["transition_duration"]
    )
    return sum(clip.duration for clip in clips) - sum(fades)


def _warnings(caplog):
    return [row.getMessage() for row in caplog.records if row.levelname == "WARNING"]


@pytest.mark.parametrize(
    ("fault", "why"),
    [
        (lambda ask: SourceMissing(*ask.unit.extra, why="is too small for its place"), "too small"),
        (
            lambda _ask: CannotDraw("The group's pictures are not in one colour"),
            "not in one colour",
        ),
        # Someone else's words can hold a file's name: only what kind of fault it was is said.
        (lambda _ask: OSError("/photos/private-name.jpg"), "OSError"),
    ],
)
@pytest.mark.parametrize("extras_only", [True, False])
def test_a_group_left_out_says_which_and_why_and_gives_its_time_back(
    cut, monkeypatch, caplog, fault, why, extras_only
):
    params, _ = cut
    other = wall(10, 11, least=14, comfortable=16)
    lost = faces("opening") if extras_only else wall(6, 7, least=16, extra=["x"], comfortable=18)

    def draws(ask, clips, _studio):
        if ask.unit.extra:
            raise fault(ask)
        return replace(clips[0], path=Path("wall.mp4"), duration=ask.seconds)

    _planned(params, Maker(lost, other))
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": Drawer(), "faces": Drawer()})
    _, _, planned = _shown(params)
    caplog.clear()
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": draws})

    clips, made, extra = _shown(params)

    # Every shot plays, and the photos have the time of the group: the film ends when the song
    # that was made for it does.
    assert _shots(made) == ALL
    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-10"]
    assert planned > 0.5
    assert extra == pytest.approx(planned, abs=0.1)
    played = _film_seconds(params, made) - _film_seconds(params, clips)
    assert played == pytest.approx(planned, abs=0.1)
    assert max(clip.duration for clip in made if clip.is_photo and not clip.cells) <= 5
    [said] = _warnings(caplog)
    assert lost.effect in said
    assert why in said
    assert not any(name in said for name in ("private-name", "chosen-", "x0", "unit-"))


def test_every_group_the_film_refuses_says_why(cut, drawer, caplog):
    params, _ = cut
    _planned(params, Maker(wall(5, 6), wall(9, 10)))
    clips = _clips(params)
    del clips[6]

    _shown(params, clips)

    assert _warnings(caplog) == [
        "The film's wall effect is left out: A group misses one of its shots"
    ]


# --- its files -----------------------------------------------------------------------------


@pytest.fixture
def real_files(tmp_path, monkeypatch):
    """A drawer that writes what each unit's `file` option says: a clip, or a broken one."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")

    def draws(ask, clips, studio):
        path = studio.directory / f"{ask.unit.key}.mp4"
        kind = ask.unit.options["file"]
        if kind == "garbage":
            path.write_bytes(b"not a film" * 1000)
        elif kind != "none":
            seconds = 0.5 if kind == "short" else ask.seconds
            source = f"color=red:size=64x36:rate=10:duration={seconds}"
            command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, str(path)]
            subprocess.run(command, check=True)  # noqa: S603
        return replace(clips[0], path=path, duration=ask.seconds)

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": draws})


@pytest.mark.usefixtures("real_files")
@pytest.mark.parametrize("broken", ["none", "garbage", "short"])
def test_a_drawn_file_that_does_not_play_leaves_the_shots(cut, caplog, broken):
    params, _ = cut
    _planned(
        params, Maker(wall(6, 7, options={"file": broken}), wall(9, 10, options={"file": "clip"}))
    )

    _, made, _ = _shown(params)

    assert _shots(made) == ALL
    assert [clip.asset_id for clip in made if clip.cells] == ["chosen-9"]
    assert [row.levelname for row in caplog.records] == ["WARNING"]


# --- its music and its worker --------------------------------------------------------------


def _music_request(params, tmp_path, monkeypatch):
    asked = {}

    def resolve(**given):
        asked.update(given)
        raise RuntimeError("stop at the music")

    # WHY: making music is the device boundary; what it is asked for is what is checked.
    monkeypatch.setattr("immich_memories.generate_music.resolve_music", resolve)
    with pytest.raises(RuntimeError, match="stop at the music"):
        make_film_music(params, tmp_path)
    return asked


def test_the_music_is_asked_for_the_length_the_plan_gives_the_film(
    cut, tmp_path, monkeypatch, drawer
):
    params, _ = cut
    without = _music_request(params, tmp_path, monkeypatch)
    # Three shots become 18 s: the photos around give what they can, and the film grows.
    _planned(params, Maker(wall(6, 7, 8, least=30, comfortable=32)))

    request = _music_request(params, tmp_path, monkeypatch)

    _, made, extra = _shown(params)
    assert extra > 1
    # The room past the film is a share of its length, so it grows with it.
    assert request["video_duration"] - without["video_duration"] == pytest.approx(extra, rel=0.05)
    asked = {clip.asset_id: clip.duration for clip in request["assembly_clips"]}
    assert asked == pytest.approx({clip.asset_id: clip.duration for clip in made})
    # What reads the film for its music can still tell the shots inside the group.
    [group_clip] = [clip for clip in request["assembly_clips"] if clip.instead]
    assert [shot.asset_id for shot in group_clip.instead] == ["chosen-6", "chosen-7", "chosen-8"]


def test_the_music_is_laid_out_with_the_units_that_have_no_shot(cut, tmp_path, monkeypatch, drawer):
    params, _ = cut
    _planned(
        params, Maker(faces("opening"), faces("after", "chosen-9", taken=day(9.5).isoformat()))
    )

    request = _music_request(params, tmp_path, monkeypatch)

    _, made, _ = _shown(params)
    assert made[0].extra
    asked = [(clip.asset_id, clip.duration, clip.extra) for clip in request["assembly_clips"]]
    assert asked == [(clip.asset_id, pytest.approx(clip.duration), clip.extra) for clip in made]


def test_a_shared_screen_that_moved_into_a_group_is_not_laid_out_twice(cut, tmp_path, drawer):
    params, _ = cut
    _planned(params, Maker(wall(6, 7, 8)))
    pair, other = ("chosen-7", "chosen-8"), ("chosen-10", "chosen-11")
    slots = tuple(SharedSlot.of((key, 4.0, False) for key in slot) for slot in (pair, other))
    params = replace(params, shot_layout=ShotLayout((1920, 1080), slots))
    params, request = planned_cut(params)
    request = request | {"plan": request["plan"] | {"shared_slots": [pair, other]}}

    laid_out = planned_units(params, request, tmp_path)["plan"]

    assert laid_out["shared_slots"] == [other]
    assert len(laid_out["clips"]) == COUNT - 2


def test_a_worker_without_effects_gets_the_cut_and_music_for_the_cut(cut, tmp_path, drawer):
    params, _ = cut
    without, plain = build_render_request(params), planned_film(params, tmp_path)
    _planned(params, Maker(wall(6, 7, 8)))
    assert planned_film(params, tmp_path) != plain
    with_worker(params.config)

    # Each request names its own attempt; everything else is what a worker draws.
    request = build_render_request(params, worker_abilities(params.config.render))
    assert request | {"render_attempt": ""} == without | {"render_attempt": ""}
    assert planned_film(params, tmp_path) == plain
    clips, made, _ = _shown(params)
    assert made is clips
