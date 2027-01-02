"""A video its metadata calls an edited export is demoted, never refused (#2783).

A track day's film spent half its shots on two exports from a lap-timing app: a dash-cam frame
with a speedometer and a lap map burnt in, named by the app and naming no camera, at the 12-second
hold real footage grows to. On a real library 1665 of 3201 make-less videos carry a name no
camera writes, and a few dozen of those are genuine clips somebody renamed, so the metadata is a
suspicion: a suspect ranks last in its moment, holds a beat, never opens the film, and keeps its
slot only when nothing else can fill it. It never stands alone for a year a film promises to show.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from immich_memories.analysis.clips.budget import EDITED_EXPORT_HOLD_SECONDS
from immich_memories.analysis.clips.video_windows import grow_holds
from immich_memories.analysis.corpus.name_filter import edited_export_suspect
from immich_memories.analysis.film.intent import build_editorial_intent, voiced_era_of
from immich_memories.analysis.film.material import UnitBuilder
from immich_memories.analysis.structure.finishing import (
    EXPORT_NO_VOICE,
    EXPORT_REPLACED,
    EXPORT_WOULD_OPEN,
    PlanRun,
    demote_edited_exports,
)
from immich_memories.api.models import AssetType
from immich_memories.config.loader import Config
from immich_memories.processing.editorial_timing import build_editorial_timing_policy
from immich_memories.timeperiod import DateRange
from tests.conftest import make_asset
from tests.editorial_film_fixtures import SEASIDE, Day, film_source
from tests.picture_fake import PictureFake
from tests.test_editorial_depth_fill import _run

DAY = "2030-04-04"


def _video(name: str, *, make: str | None = None, starred: bool = False):
    return make_asset(
        "clip", original_file_name=name, exif_make=make, exif_model=None, is_favorite=starred
    )


@pytest.mark.parametrize(
    "name",
    [
        "01234567_CAR1_22222_20300404_130024.mp4",
        "lapapp.mp4",
        "Clip Ride 3 - 4K.mov",
        "1(2).mp4",
        "3f2a9c1e-5b7d-4e8f-a1b2-c3d4e5f60718.mp4",
        "MOVIE.m4v",
    ],
)
def test_a_make_less_video_with_an_app_name_is_a_suspect(name: str):
    assert edited_export_suspect(_video(name))


@pytest.mark.parametrize(
    "name",
    [
        "IMG_0229.MOV",
        "IMG_2222(1).MOV",
        "VID_20240616094327.mp4",
        "PXL_20240101_101010123.mp4",
        "MVI_7652.MP4",
        "GH010672.MP4",
        "GOPR0001.MP4",
        "DJI_0042.MP4",
        "20190407_111516.mp4",
        "2019_0419_095511_101.MP4",
        "trim.4F2A1C3E.MOV",
        "975A67EF-FF5D-4E5E-B043-D575A3618180.MOV",
    ],
)
def test_a_make_less_clip_with_a_camera_name_is_no_suspect(name: str):
    assert not edited_export_suspect(_video(name))


def test_a_star_or_a_camera_make_clears_the_suspicion():
    assert not edited_export_suspect(_video("lapapp.mp4", starred=True))
    assert not edited_export_suspect(_video("lapapp.mp4", make="Apple"))


def _builder(*assets) -> UnitBuilder:
    source = SimpleNamespace(
        assets={a.id: a for a in assets},
        motion_residuals={},
        clip_frames={},
        audience="family",
        companion_detectors={},
        speech_regions={},
        config=Config(),
        pixel_facts={a.id: (50.0, 118.0) for a in assets},
        annotations={},
    )
    wall = SimpleNamespace(
        event_assets={"F01": [a.id for a in assets]},
        moment_of_asset=dict.fromkeys((a.id for a in assets), "M01"),
    )
    # WHY: ports are the planner's boundary to motion and hashing; none is read here.
    ports = SimpleNamespace(
        resolve_motion=None, live_source_integrity=None, thumbnail_hash=lambda _a: None, rules=None
    )
    return UnitBuilder(source, ports, wall, renderings={}, never_auto=set(), document_sources={})


def _clip(asset_id: str, name: str) -> PictureFake:
    return PictureFake(
        id=asset_id,
        is_favorite=False,
        people=[],
        faces=[],
        duration_seconds=290.0,
        type=AssetType.VIDEO,
        original_file_name=name,
        exif_info=None,
        file_created_at=datetime(2030, 4, 4, 10, 0, tzinfo=UTC),
    )


def test_a_suspect_ranks_below_real_footage_and_holds_a_beat():
    builder = _builder(_clip("export", "lapapp.mp4"), _clip("phone", "IMG_0080.MOV"))

    assert builder.quality("export") < builder.quality("phone")
    units = {u["asset_id"]: u for u in builder.units_of("F01")}
    assert units["export"]["seconds"] == EDITED_EXPORT_HOLD_SECONDS
    assert units["export"]["hold_cap"] == EDITED_EXPORT_HOLD_SECONDS
    assert "hold_cap" not in units["phone"]


def test_a_spare_film_never_grows_a_suspect_past_its_beat():
    shots = [
        {
            "asset_id": "export",
            "kind": "video",
            "seconds": 3.5,
            "raw_seconds": 290.0,
            "taken": f"{DAY}T10:00:00",
            "hold_cap": EDITED_EXPORT_HOLD_SECONDS,
        },
        {
            "asset_id": "phone",
            "kind": "video",
            "seconds": 6.0,
            "raw_seconds": 30.0,
            "taken": f"{DAY}T10:10:00",
        },
    ]

    grown = {c["asset_id"]: c["seconds"] for c in grow_holds(shots, 30.0)}

    assert grown["export"] == EDITED_EXPORT_HOLD_SECONDS
    assert grown["phone"] == 12.0


def _shot(asset_id: str, minute: int, **extra) -> dict:
    return {
        "asset_id": asset_id,
        "taken": f"{DAY}T10:{minute:02d}:00+00:00",
        "kind": "video",
        "members": [asset_id],
        "seconds": 3.5,
        "story_episode": "S001",
        "moment": "M001",
    } | extra


EXPORT = {"edited_export": True, "hold_cap": EDITED_EXPORT_HOLD_SECONDS}
# WHY: ports are the planner's boundary to motion resolution, which no shot here needs.
PORTS = SimpleNamespace(resolve_motion=None, cached_preview=None)


def _demote(
    carriers: list[dict],
    offers: list[dict],
    *,
    era_of=None,
    final_content_cap=0.0,
    owner_required=(),
) -> PlanRun:
    run = PlanRun(carriers=carriers, final_content_cap=final_content_cap)
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [("moment", o) for o in offers],
        admits=lambda _row, _cut: True,
        era_of=era_of,
        owner_required=owner_required,
    )
    return run


def test_real_footage_of_its_moment_takes_a_suspects_slot():
    run = _demote(
        [_shot("opening", 0), _shot("export", 5, **EXPORT), _shot("closing", 9)],
        [_shot("phone", 6)],
    )

    assert [c["asset_id"] for c in run.carriers] == ["opening", "phone", "closing"]
    assert [(c["asset_id"], c["reason"]) for c in run.cut_carriers] == [("export", EXPORT_REPLACED)]


def test_a_suspect_is_never_traded_for_another_suspect():
    run = _demote(
        [_shot("opening", 0), _shot("export", 5, **EXPORT)],
        [_shot("other-export", 6, **EXPORT)],
    )

    assert [c["asset_id"] for c in run.carriers] == ["opening", "export"]


def test_a_suspect_never_opens_the_film():
    run = _demote([_shot("export", 0, **EXPORT), _shot("phone", 5)], [])

    assert [c["asset_id"] for c in run.carriers] == ["phone"]
    assert [(c["asset_id"], c["reason"]) for c in run.cut_carriers] == [
        ("export", EXPORT_WOULD_OPEN)
    ]


def test_an_included_export_keeps_its_place_whatever_else_is_on_offer():
    run = _demote(
        [_shot("opening", 0), _shot("export", 5, **EXPORT), _shot("closing", 9)],
        [_shot("phone", 6)],
        owner_required={"export"},
    )

    assert [c["asset_id"] for c in run.carriers] == ["opening", "export", "closing"]


def test_an_included_export_may_open_the_film():
    run = _demote([_shot("export", 0, **EXPORT), _shot("phone", 5)], [], owner_required={"export"})

    assert [c["asset_id"] for c in run.carriers] == ["export", "phone"]


def test_a_day_with_nothing_else_still_keeps_its_suspect():
    run = _demote([_shot("export", 0, **EXPORT)], [])

    assert [c["asset_id"] for c in run.carriers] == ["export"]


def test_a_starred_export_is_the_owners_answer():
    run = _demote(
        [_shot("export", 0, favourite=True, **EXPORT), _shot("phone", 5)], [_shot("other", 1)]
    )

    assert [c["asset_id"] for c in run.carriers] == ["export", "phone"]


# ── a film that promises its years keeps them ────────────────────────────


def _across_years(tmp_path, days, *, product="on_this_day", exports=()):
    """5 October and the days beside it in each year; the pictures of `exports` days are videos an
    app named."""
    days = sorted(days, key=lambda day: day.day)
    years = sorted({day.day.year for day in days})
    source = film_source(
        tmp_path,
        days,
        seconds=45,
        span=(date(years[0], 10, 4), date(years[-1], 10, 6)),
        product=product,
        pictures=1,
    )
    if product in ("on_this_day", "holiday"):
        ranges = tuple(
            DateRange(datetime(y, 10, 4, tzinfo=UTC), datetime(y, 10, 6, 23, 59, tzinfo=UTC))
            for y in years
        )
        source = replace(
            source,
            case=replace(source.case, ranges=ranges),
            intent=build_editorial_intent(product, ranges, brief=source.case.brief),
        )
    for asset in source.assets.values():
        if asset.file_created_at.date() in exports:
            asset.type = AssetType.VIDEO
            asset.duration_seconds = 20.0
            asset.original_file_name = "lapapp.mp4"
    return replace(
        source,
        render_timing=build_editorial_timing_policy(
            config=source.config, target_seconds=45, memory_type=product, transition="crossfade"
        ),
    )


YEARS = (2026, 2027, 2028, 2029, 2030)
SAVED = date(2028, 10, 5)


def _busy_years(*without: int) -> list[Day]:
    """Every year but `without` holds more moments on the day than the film can show."""
    return [
        Day(date(y, 10, 5), "Home day", moments=6, starred_moments=frozenset({0}))
        for y in YEARS
        if y not in without
    ]


def _of_year(plan, year: int) -> list[dict]:
    return [c for c in plan["carriers"] if c["taken"].startswith(str(year))]


def test_a_years_only_shot_is_swapped_for_another_moment_of_that_year(tmp_path):
    days = [*_busy_years(2028), Day(SAVED, "Home day"), Day(date(2028, 10, 6), "Next day")]

    plan = _run(_across_years(tmp_path, days, exports=(SAVED,)))

    assert [c["taken"][:10] for c in _of_year(plan, 2028)] == ["2028-10-06"]
    assert _of_year(plan, 2028)[0]["replaces_edited_export"]


def test_a_year_with_nothing_else_is_left_out_and_the_films_check_says_so(tmp_path):
    source = _across_years(tmp_path, [*_busy_years(2028), Day(SAVED, "Home day")], exports=(SAVED,))

    plan = _run(source)

    assert _of_year(plan, 2028) == []
    [removed] = [c for c in plan["cut_carriers"] if c["taken"].startswith("2028")]
    assert removed["reason"] == EXPORT_NO_VOICE
    check = _check(source)
    assert check["violations"] == []
    assert [(r["partition"], r["reason"]) for r in check["left_out"]] == [
        ("occurrence-3-2028-10-04", EXPORT_NO_VOICE)
    ]


def test_the_first_year_is_left_out_when_a_saved_clip_is_all_it_has(tmp_path):
    first = date(2026, 10, 5)

    plan = _run(
        _across_years(tmp_path, [*_busy_years(2026), Day(first, "Home day")], exports=(first,))
    )

    assert plan["carriers"][0]["taken"][:10] == "2027-10-05"


def test_a_clip_the_owner_asked_for_still_speaks_for_its_year(tmp_path):
    source = _across_years(tmp_path, [*_busy_years(2028), Day(SAVED, "Home day")], exports=(SAVED,))
    [clip] = [a.id for a in source.assets.values() if a.file_created_at.date() == SAVED]

    plan = _run(replace(source, owner_required_asset_ids=(clip,)))

    assert [c["asset_id"] for c in _of_year(plan, 2028)] == [clip]


CLIP_DAY, TWO_DAYS_LATER = date(2028, 10, 4), date(2028, 10, 6)


def _check(source) -> dict:
    return json.loads(
        (source.artifact_dir / "derived-decisions" / "cut-invariants.private.json").read_text()
    )


def _story_of(source, day: date) -> dict:
    record = source.artifact_dir / "derived-decisions" / "story-selection.private.json"
    [story] = [e for e in json.loads(record.read_text())["episodes"] if e["day"] == day.isoformat()]
    return story


def _showing(source, day: date, description: str, *heads: tuple[str, str], warning: str = ""):
    """The same film with that day's pictures showing something else."""
    lines = dict(source.audience_annotations)
    for asset in source.assets.values():
        if asset.file_created_at.date() == day:
            line = lines[asset.id]
            taken = line.text.split(" | ")[0]
            lines[asset.id] = replace(
                line,
                description=description,
                text=" | ".join(filter(None, (taken, description, warning))),
                heads=(*line.heads, *heads),
            )
    return replace(
        source,
        audience_annotations=lines,
        annotations={asset: line.text for asset, line in lines.items()},
    )


@pytest.mark.parametrize("product", ["on_this_day", "holiday"])
def test_a_person_in_a_background_story_comes_before_a_saved_clip(tmp_path, product):
    """The clip's story is a glimpse, as a recorded video makes it, so it took the year's shot; the
    person's photo sits in a story of weight none, which no refill offered."""
    days = [
        *_busy_years(2028),
        Day(CLIP_DAY, "Home day"),
        Day(TWO_DAYS_LATER, "Family day", people=("Ada",)),
    ]
    source = _across_years(tmp_path, days, product=product, exports=(CLIP_DAY,))

    plan = _run(source)

    assert _story_of(source, CLIP_DAY)["weight"] == "glimpse"
    assert _story_of(source, TWO_DAYS_LATER)["weight"] == "none"
    assert [c["taken"][:10] for c in _of_year(plan, 2028)] == ["2028-10-06"]
    assert _check(source)["left_out"] == []


def test_a_person_film_still_leaves_a_background_story_out(tmp_path):
    days = [*_busy_years(2028), Day(CLIP_DAY, "Home day"), Day(TWO_DAYS_LATER, "Next day")]
    source = _across_years(tmp_path, days, product="person_spotlight", exports=(CLIP_DAY,))

    plan = _run(source)

    assert _story_of(source, TWO_DAYS_LATER)["weight"] == "none"
    assert _of_year(plan, 2028) == []


def test_photos_with_nobody_in_them_do_not_speak_for_the_year_either(tmp_path):
    """The stronger story is asked first, and each of its photos fails the context rule, so the
    year's shot had gone to the clip's weaker story."""
    days = [
        *_busy_years(2028),
        Day(CLIP_DAY, "Home day"),
        Day(TWO_DAYS_LATER, "Day away", SEASIDE, moments=2),
    ]
    source = _across_years(tmp_path, days, exports=(CLIP_DAY,))
    source = _showing(
        source, TWO_DAYS_LATER, "A street under a grey sky.", ("frame_kind", "place_or_scenery")
    )

    plan = _run(source)

    assert _story_of(source, TWO_DAYS_LATER)["weight"] == "minor"
    assert _story_of(source, TWO_DAYS_LATER)["granted"] == 0
    assert _of_year(plan, 2028) == []
    assert [r["reason"] for r in _check(source)["left_out"]] == [EXPORT_NO_VOICE]


def test_a_blurry_photo_of_the_year_comes_before_a_saved_clip(tmp_path):
    days = [
        *_busy_years(2028),
        Day(CLIP_DAY, "Home day"),
        Day(TWO_DAYS_LATER, "Day away", SEASIDE),
    ]
    source = _across_years(tmp_path, days, exports=(CLIP_DAY,))
    source = _showing(
        source, TWO_DAYS_LATER, "A child at a table.", ("people", "one"), warning="SOFT (blurry)"
    )

    assert [c["taken"][:10] for c in _of_year(_run(source), 2028)] == ["2028-10-06"]


def test_the_years_picture_may_come_from_a_month_the_film_does_not_show(tmp_path):
    clip, photo = date(2028, 10, 5), date(2028, 3, 9)
    days = [*_busy_years(2028), Day(clip, "Home day"), Day(photo, "Spring day", SEASIDE)]
    source = _across_years(tmp_path, days, product="person_spotlight", exports=(clip,))
    # Too dark to be funded at the draft, and still a picture of the year.
    source = _showing(source, photo, "A child by the sea.", ("people", "one"), warning="DARK")

    assert [c["taken"][:10] for c in _of_year(_run(source), 2028)] == ["2028-03-09"]


def _yearly(carriers, offers, **run) -> PlanRun:
    return _demote(carriers, offers, era_of=lambda taken: taken[:4], **run)


def test_a_year_with_another_shot_still_gives_up_a_suspect_at_the_opening():
    run = _yearly([_shot("export", 0, **EXPORT), _shot("phone", 5)], [])

    assert [c["asset_id"] for c in run.carriers] == ["phone"]


def test_a_clip_does_not_come_back_when_the_film_cannot_hold_its_replacement():
    other_year = _shot("other", 0) | {"taken": "2029-04-04T10:00:00+00:00"}
    long = _shot("long", 6, seconds=7.0, speech_regions=[(0.5, 7.0)])

    run = _yearly([other_year, _shot("export", 5, **EXPORT)], [long], final_content_cap=7.0)

    assert [c["asset_id"] for c in run.carriers] == ["other"]
    assert [c["asset_id"] for c in run.cut_carriers] == ["export", "long"]


def test_two_saved_clips_do_not_speak_for_a_year_together():
    other_year = _shot("other", 0) | {"taken": "2029-04-04T10:00:00+00:00"}

    run = _yearly([other_year, _shot("export", 5, **EXPORT), _shot("export-2", 9, **EXPORT)], [])

    assert [c["asset_id"] for c in run.carriers] == ["other"]


def test_a_film_that_promises_no_year_takes_the_first_offer_of_the_pool(tmp_path):
    """A trip's swap follows funding order wherever it leads, as before."""
    days = [*_busy_years(2028), Day(SAVED, "Home day")]
    source = _across_years(tmp_path, days, product="trip", exports=(SAVED,))

    assert voiced_era_of(source.intent) is None
    plan = _run(source)

    [swapped] = [c for c in plan["carriers"] if c.get("replaces_edited_export")]
    assert not swapped["taken"].startswith("2028")


def _instrument_video(number, *, graphics=True, same_scene=False, portrait=False):
    """The camera moves behind two readouts, one with a sweep of ticks."""
    import cv2
    import numpy as np

    width, height = (360, 640) if portrait else (640, 360)
    rng = np.random.default_rng(0 if same_scene else number)
    scene = rng.integers(10, 175, (12, 16, 3), dtype=np.uint8)
    image = cv2.resize(scene, (width, height))
    if graphics:
        for x, y in ((65, 66), (width - 72, height - 79)):
            for angle in np.linspace(-2.6, 2.6, 25):
                tick = (round(x + 43 * np.sin(angle)), round(y - 43 * np.cos(angle)))
                cv2.circle(image, tick, 2, (255, 255, 255), -1)
            cv2.putText(image, str(20 + number), (x - 24, y + 9), 0, 1, (255, 255, 255), 2)
    return cv2.imencode(".jpg", image)[1].tobytes()


def test_a_repeated_display_is_read_from_the_picture_with_no_file_metadata():
    from immich_memories.analysis.corpus.video_displays import videos_with_displays

    frames = {str(n): _instrument_video(n, graphics=n != 2) for n in range(4)}
    assert videos_with_displays(list(frames), frames.get) == {"0", "1", "3"}


@pytest.mark.parametrize("portrait", [True, False])
def test_an_unmoving_scene_or_a_repeated_picture_is_not_an_overlay(portrait):
    from immich_memories.analysis.corpus.video_displays import videos_with_displays

    frames = {str(n): _instrument_video(n, same_scene=True, portrait=portrait) for n in range(3)}
    assert not videos_with_displays(list(frames), frames.get)
    frames.update({"none": None, "corrupt": b"broken"})
    assert not videos_with_displays(["0", "1", "1", "none", "corrupt"], frames.get)


def _display_cut(carriers, offers=(), *, owner_required=(), admits=True):
    # WHY: the cache supplies a different scene from each video, with the same instruments.
    frames = {str(n): _instrument_video(n) for n in range(6)}
    run = PlanRun(carriers=carriers)
    demote_edited_exports(
        run,
        SimpleNamespace(resolve_motion=None, cached_preview=frames.get),
        replacements_for=lambda _c: offers,
        admits=lambda _row, _cut: admits,
        owner_required=owner_required,
    )
    return [c["asset_id"] for c in run.carriers]


def test_an_outside_photo_already_in_the_cut_covers_the_moment_of_two_displays():
    assert _display_cut(
        [
            _shot("0", 0, moment="first", **EXPORT),
            _shot("1", 1, **EXPORT),
            _shot("outside", 2, kind="still"),
            _shot("2", 3),
        ]
    ) == ["0", "outside"]


@pytest.mark.parametrize("allowed", [True, False])
def test_an_instrument_view_gives_way_only_to_an_admitted_picture_of_its_moment(allowed):
    result = _display_cut(
        [
            _shot("0", 0, moment="first", **EXPORT),
            _shot("1", 1),
            _shot("2", 3, moment="last"),
        ],
        [
            ("story", _shot("another", 4, kind="still", moment="last")),
            ("moment", _shot("outside", 2, kind="still")),
        ],
        admits=allowed,
    )
    assert result == ["0", "outside" if allowed else "1", "2"]


def test_a_single_video_can_show_a_fixed_display_across_its_own_samples(tmp_path):
    from immich_memories.analysis.clips.video_motion import measure_frame_motion

    samples = [tmp_path / f"picture-{n}.jpg" for n in range(5)]
    for n, path in enumerate(samples):
        path.write_bytes(_instrument_video(n, portrait=True))
    facts = measure_frame_motion(samples)
    assert facts.get("fixed_display") is True
    run = PlanRun(carriers=[_shot("clip", 1), _shot("still", 2, kind="live-still")])
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [],
        admits=lambda _row, _cut: True,
        motion_residuals={"clip": facts},
    )
    assert [c["asset_id"] for c in run.carriers] == ["still"]


@pytest.mark.parametrize("axis", [0, 1])
def test_bright_texture_that_moves_with_the_camera_is_not_a_display(axis):
    import numpy as np

    from immich_memories.analysis.corpus.video_displays import fixed_display

    rng = np.random.default_rng(42)
    scene = rng.integers(30, 160, (324, 576), dtype=np.uint8)
    for x in (100, 300):
        flecks = rng.random((32, 32)) < 0.4
        scene[100:196, x : x + 96][flecks.repeat(3, 0).repeat(3, 1)] = 235

    assert not fixed_display([np.roll(scene, step, axis) for step in range(3)])


def test_a_star_and_an_include_keep_their_own_views_beside_an_outside_photo():
    assert _display_cut(
        [
            _shot("0", 0, favourite=True),
            _shot("1", 1, **EXPORT),
            _shot("2", 2),
            _shot("outside", 3, kind="still"),
            _shot("other", 4, **EXPORT),
        ],
        owner_required={"1"},
    ) == ["0", "1", "outside", "other"]


def test_without_a_photo_the_primary_display_covers_its_moment_even_if_it_comes_last():
    assert _display_cut(
        [
            _shot("0", 0, depth=True),
            _shot("other", 1),
            _shot("1", 2),
            _shot("2", 3, moment="another"),
        ]
    ) == ["other", "1", "2"]


def test_owner_picks_cover_a_moment_even_when_both_are_extra_views_with_gauges():
    assert _display_cut(
        [
            _shot("0", 0),
            _shot("1", 1, depth=True, favourite=True),
            _shot("2", 2, depth=True),
        ],
        owner_required={"2"},
    ) == ["1", "2"]


def test_refinement_still_recognises_a_display_when_it_swaps_out_the_other_views():
    frames = {str(n): _instrument_video(n) for n in range(4)}
    ports = SimpleNamespace(resolve_motion=None, cached_preview=frames.get)
    outside = _shot("outside", 4, kind="still")
    returned = _shot("0", 0)
    others = [_shot("1", 1, moment="first"), _shot("2", 2, moment="last")]
    draft = PlanRun(carriers=[returned, *others, outside])
    demote_edited_exports(
        draft, ports, replacements_for=lambda _c: [], admits=lambda _row, _cut: True
    )
    assert returned not in draft.carriers

    # The polish picks the discarded video and a new one, then removes its two references.
    alone = _shot("3", 3, moment="first")
    refined = PlanRun(
        carriers=[returned, alone, outside],
        cut_carriers=[*draft.cut_carriers, *others],
    )
    demote_edited_exports(
        refined, ports, replacements_for=lambda _c: [], admits=lambda _row, _cut: True
    )
    assert refined.carriers == [alone, outside]
    assert [c["asset_id"] for c in refined.cut_carriers].count("0") == 1
    # Keep the evidence for the final cut, including views removed before this pass.
    assert {
        c["asset_id"] for c in refined.carriers + refined.cut_carriers if c.get("fixed_display")
    } == {"0", "1", "2", "3"}


def test_a_caption_and_a_station_logo_over_a_moving_picture_are_not_gauges():
    import cv2
    import numpy as np

    from immich_memories.analysis.corpus.video_displays import fixed_display

    samples = []
    for n in range(4):
        image = cv2.imdecode(np.frombuffer(_instrument_video(n, graphics=False), np.uint8), 0)
        cv2.putText(image, "NEWS", (37, 49), 0, 1.4, 255, 3)
        cv2.putText(image, "LIVE FROM THE STADIUM", (35, 324), 0, 1.3, 255, 3)
        samples.append(image)
    assert not fixed_display(samples)


def test_an_evicted_preview_never_blocks_the_film():
    from immich_memories.analysis.corpus.video_displays import videos_with_displays

    def missing_preview(_key):
        raise FileNotFoundError

    assert not videos_with_displays(["a", "b", "c"], missing_preview)


def test_an_outside_photo_that_cannot_fit_never_costs_the_only_view():
    run = PlanRun(carriers=[_shot("clip", 3, seconds=0.6)], final_content_cap=0.6)
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [("moment", _shot("outside", 4, kind="still"))],
        admits=lambda _row, _cut: True,
        motion_residuals={"clip": {"fixed_display": True}},
    )
    assert [c["asset_id"] for c in run.carriers] == ["clip"]


def test_movement_between_two_fixed_wheels_does_not_turn_them_into_instruments():
    import cv2
    import numpy as np

    from immich_memories.analysis.corpus.video_displays import fixed_display

    samples = []
    for n in range(3):
        image = np.full((360, 640), 40, np.uint8)
        for x in (74, 568):
            cv2.circle(image, (x, 180), 45, 230, 3)
        image[:, 160:480] = 50 + n * 70
        samples.append(image)
    assert not fixed_display(samples)
