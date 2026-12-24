"""A video its metadata calls an edited export is demoted, never refused (#2783).

A track day's film spent half its shots on two exports from a lap-timing app: a dash-cam frame
with a speedometer and a lap map burnt in, named by the app and naming no camera, at the 12-second
hold real footage grows to. On a real library 1665 of 3201 make-less videos carry a name no
camera writes, and a few dozen of those are genuine clips somebody renamed, so the metadata is a
suspicion: a suspect ranks last in its moment, holds a beat, never opens the film, and keeps its
slot only when nothing else can fill it.
"""

from __future__ import annotations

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
from tests.editorial_film_fixtures import Day, film_source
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
PORTS = SimpleNamespace(resolve_motion=None)


def _demote(
    carriers: list[dict], offers: list[dict], *, era_of=None, final_content_cap=0.0
) -> PlanRun:
    run = PlanRun(carriers=carriers, final_content_cap=final_content_cap)
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [("moment", o) for o in offers],
        admits=lambda _row, _cut: True,
        era_of=era_of,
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
    if product == "on_this_day":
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


def test_a_year_with_nothing_else_keeps_its_saved_clip(tmp_path):
    days = [*_busy_years(2028), Day(SAVED, "Home day")]

    plan = _run(_across_years(tmp_path, days, exports=(SAVED,)))

    assert [c["taken"][:10] for c in _of_year(plan, 2028)] == ["2028-10-05"]


def test_the_first_year_keeps_its_only_clip_even_at_the_opening(tmp_path):
    first = date(2026, 10, 5)

    plan = _run(
        _across_years(tmp_path, [*_busy_years(2026), Day(first, "Home day")], exports=(first,))
    )

    assert plan["carriers"][0]["taken"][:10] == "2026-10-05"


def _yearly(carriers, offers, **run) -> PlanRun:
    return _demote(carriers, offers, era_of=lambda taken: taken[:4], **run)


def test_a_year_with_another_shot_still_gives_up_a_suspect_at_the_opening():
    run = _yearly([_shot("export", 0, **EXPORT), _shot("phone", 5)], [])

    assert [c["asset_id"] for c in run.carriers] == ["phone"]


def test_a_refill_the_film_cannot_hold_gives_the_year_its_clip_back():
    other_year = _shot("other", 0) | {"taken": "2029-04-04T10:00:00+00:00"}
    long = _shot("long", 6, seconds=7.0, speech_regions=[(0.5, 7.0)])

    run = _yearly([other_year, _shot("export", 5, **EXPORT)], [long], final_content_cap=7.0)

    assert [c["asset_id"] for c in run.carriers] == ["other", "export"]
    assert [c["asset_id"] for c in run.cut_carriers] == ["long"]


def test_a_film_that_promises_no_year_takes_the_first_offer_of_the_pool(tmp_path):
    """A trip's swap follows funding order wherever it leads, as before."""
    days = [*_busy_years(2028), Day(SAVED, "Home day")]
    source = _across_years(tmp_path, days, product="trip", exports=(SAVED,))

    assert voiced_era_of(source.intent) is None
    plan = _run(source)

    [swapped] = [c for c in plan["carriers"] if c.get("replaces_edited_export")]
    assert not swapped["taken"].startswith("2028")
