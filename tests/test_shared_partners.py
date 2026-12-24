"""Shared slots from the whole period: the film grows, it never loses a picture.

Once the film is finished, a lone still of the canvas's other shape may share its screen
with another still of its occasion that selection left out. The partner takes no
page of its own: every shot, its order and its hold are what they were.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_BLURRED,
    FACE_SHARP,
    NO_FACE,
)
from immich_memories.analysis.selection.picture_admission import PictureAdmission
from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.analysis.selection.slot_repeats import SlotRepeats
from immich_memories.analysis.selection.standing import StandingGate
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure import planner as planner_module
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.analysis.structure.shared_partners import PARTNER_OF, join_partners
from immich_memories.processing.output_canvas import voting_clips
from immich_memories.processing.shot_layout import SHARED_PAGE_SHARE, FilmScreen
from tests.editorial_film_fixtures import Day, film_source, home_days

MAY = (date(2030, 5, 1), date(2030, 5, 31))
BEACH = (46.10, -1.40, "Beach Town", "Farland")
LANDSCAPE = FilmScreen((1920, 1080), "blur")
PORTRAIT = (1536, 2048)
WIDE = (2048, 1536)
RECORD = "shared-partners.private.json"


def _apart(asset_id):
    return hashlib.sha256(asset_id.encode()).hexdigest()[:16]


def _share(asset_id: str) -> float:
    return int(hashlib.sha256(asset_id.encode()).hexdigest()[:4], 16) / 0xFFFF


def _library(
    tmp_path, *, days=6, moments=6, pictures=8, seconds=60, portrait=0.4, screen=LANDSCAPE
):
    """Beach days whose pictures are portrait with probability ``portrait``."""
    library = [
        Day(date(2030, 5, day), f"Beach day {day}", BEACH, moments=moments)
        for day in range(10, 10 + days)
    ]
    source = film_source(
        tmp_path,
        library,
        seconds=seconds,
        span=MAY,
        pictures=pictures,
        picture_gap=timedelta(minutes=2),
    )
    for asset in source.assets.values():
        asset.width, asset.height = PORTRAIT if _share(asset.id) < portrait else WIDE
    return replace(source, film_screen=screen)


def _plan(source, **ports):
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        thumbnail_hash=_apart,
        rules=RuleStructureReader(source),
        **ports,
    )
    return plan_structure(source, ports).plan


def _without_partners(monkeypatch):
    monkeypatch.setattr(planner_module, "join_partners", lambda _cut, **_kwargs: {})


def _cuts(tmp_path, monkeypatch, make, **ports):
    """The cut without the pool (as before) and with it, from the same library."""
    with monkeypatch.context() as patch:
        _without_partners(patch)
        before = _plan(make(tmp_path / "before"), **ports)
    after = _plan(make(tmp_path / "after"), **ports)
    return before["carriers"], after["carriers"]


def _own(rows):
    return [row["asset_id"] for row in rows if not row.get(PARTNER_OF)]


def _partners(rows):
    return [row for row in rows if row.get(PARTNER_OF)]


def _slots(rows) -> int:
    return len({tuple(row["slot"]) for row in rows if len(row["slot"]) > 1})


CASES = [
    {"days": 6, "moments": 6, "pictures": 8, "seconds": 60, "portrait": 0.4},
    {"days": 6, "moments": 6, "pictures": 8, "seconds": 60, "portrait": 0.2},
    {"days": 3, "moments": 4, "pictures": 12, "seconds": 60, "portrait": 0.5},
    {"days": 8, "moments": 3, "pictures": 6, "seconds": 90, "portrait": 0.35},
    {"days": 4, "moments": 8, "pictures": 5, "seconds": 45, "portrait": 0.45},
    {"days": 10, "moments": 2, "pictures": 10, "seconds": 120, "portrait": 0.3},
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: "-".join(f"{v}" for v in c.values()))
def test_every_picture_the_cut_held_stays_in_the_film_in_its_order(tmp_path, monkeypatch, case):
    before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, **case))

    # Every picture of the cut as it was, in the same order; partners only add.
    assert _own(after) == [row["asset_id"] for row in before]
    assert not _partners(before)


@pytest.mark.parametrize("case", CASES, ids=lambda c: "-".join(f"{v}" for v in c.values()))
def test_a_partner_shares_its_lead_s_slot_within_the_cap(tmp_path, monkeypatch, case):
    _before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, **case))

    by_id = {row["asset_id"]: row for row in after}
    slots = {tuple(row["slot"]) for row in after if len(row["slot"]) > 1}
    pages = len(after) - sum(len(slot) - 1 for slot in slots)
    assert len(slots) <= pages * SHARED_PAGE_SHARE
    for partner in _partners(after):
        lead = by_id[partner[PARTNER_OF]]
        assert not lead.get(PARTNER_OF)
        assert sorted(partner["slot"]) == sorted([lead["asset_id"], partner["asset_id"]])
        assert lead["kind"] == partner["kind"] == "still"
        assert partner["seconds"] == lead["seconds"]


def test_a_lone_still_finds_a_partner_in_its_occasion(tmp_path, monkeypatch):
    before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, portrait=0.3))

    assert _partners(after)
    assert _slots(after) > _slots(before)
    record = json.loads(next((tmp_path / "after").rglob(RECORD)).read_text())
    assert record["joined"] == len(_partners(after)) <= record["room"]


def test_everything_that_made_the_film_is_the_same_with_and_without_partners(tmp_path, monkeypatch):
    _cuts(tmp_path, monkeypatch, lambda p: _library(p, portrait=0.3))

    def records(root):
        return {
            f.relative_to(root): f.read_bytes()
            for f in root.rglob("*.private.json")
            # The audience check's verdict on a partner is the only other thing written.
            if f.name not in {RECORD, "shareability.private.json"}
        }

    assert records(tmp_path / "after") == records(tmp_path / "before")


def test_a_draft_a_model_refines_takes_no_partner(tmp_path, monkeypatch):
    """The refinement reads the draft's shots: a partner there would change its questions."""
    seen = {}

    def refine(source, draft):
        seen["draft"] = list(draft.carriers)
        return source, StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=_apart,
            rules=RuleStructureReader(source),
            draft=draft,
        )

    after = _plan(_library(tmp_path, portrait=0.3), refine=refine)["carriers"]

    assert _partners(after)
    assert seen["draft"] and not _partners(seen["draft"])


@pytest.mark.parametrize("warning", ["SOFT (blurry)", "DARK", "BLOWN OUT"])
def test_a_partner_is_never_a_picture_the_quality_checks_warn_about(tmp_path, warning):
    """A film may carry a soft picture for want of a better one; nothing asks for a partner."""
    before = _plan(_library(tmp_path / "clean", portrait=0.3))["carriers"]
    joined = {row["asset_id"] for row in _partners(before)}
    assert joined

    source = _library(tmp_path / "warned", portrait=0.3)
    for asset in joined:
        source.annotations[asset] += f" | {warning}"
    after = _plan(source)["carriers"]

    assert not joined & {row["asset_id"] for row in _partners(after)}


def test_a_partner_is_judged_on_its_subject_not_on_its_frame(tmp_path):
    clean = _plan(_library(tmp_path / "clean", portrait=0.3))["carriers"]
    joined = {row["asset_id"] for row in _partners(clean)}
    assert joined

    def film(name, reading, marked=True):
        source = _library(tmp_path / name, portrait=0.3)
        for asset in joined if marked else ():
            source.annotations[asset] += " | SOFT (blurry)"
        plan = _plan(
            source, subject_reading=lambda asset: reading if asset.id in joined else FACE_SHARP
        )
        return {row["asset_id"] for row in _partners(plan["carriers"])}

    # A sharp face before a blurred background: the frame reads soft, the subject does not.
    assert film("portrait", FACE_SHARP) == joined
    # With no face nothing says it is sharp, and nobody asked for it.
    assert not joined & film("faceless", NO_FACE)
    # A blurred face in a sharp frame carries no mark: its preview tells.
    assert not joined & film("blurred", FACE_BLURRED, marked=False)


@pytest.mark.parametrize(
    ("score", "line", "good"),
    [(2, "A walk", True), (0, "A walk", False), (2, "A walk | SOFT (blurry)", False)],
)
def test_a_weak_picture_a_weighed_story_may_carry_is_no_partner(score, line, good):
    gate = StandingGate(
        lambda _asset: score,
        line_of=lambda _asset: line,
        life=lambda _asset: True,
        unit_by_asset={"p": ("m", {"asset_id": "p", "kind": "still"})},
        pictures_of={"s": 9},
    )
    checks = PictureAdmission(standing=gate, audience=None, thumbnail_hash=None)
    beside = {"asset_id": "p", "taken": "2030-05-10T10:01:00", "moment": "m"} | {
        "story_episode": "s",
        "story_weight": "major",
    }

    # The story's own shot stands either way: the gate only orders it.
    assert checks.admits(beside, cut=[], tier_of={}) is None
    refusal = checks.refuses_beside(beside, [])
    assert (refusal is None) is good
    assert good or refusal.rule == "quality"


def test_a_film_of_one_shape_is_the_cut_it_was(tmp_path, monkeypatch):
    before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, portrait=0.0))

    assert after == before


def test_no_partner_whose_crop_would_cut_a_face(tmp_path, monkeypatch):
    def faces(_asset):
        # A face in opposite corners: no cell's crop keeps both.
        return ((0.02, 0.02, 0.08, 0.08), (0.92, 0.92, 0.98, 0.98))

    before, after = _cuts(
        tmp_path, monkeypatch, lambda p: _library(p, portrait=0.4), face_boxes=faces
    )

    assert not _partners(after)
    assert [row["asset_id"] for row in after] == [row["asset_id"] for row in before]


def test_without_a_film_screen_nothing_pairs(tmp_path, monkeypatch):
    before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, screen=None))

    assert after == before


def test_a_month_without_beach_days_keeps_its_cut(tmp_path, monkeypatch):
    def make(path):
        source = film_source(
            path, home_days(date(2030, 5, 1), 12, step=2), seconds=60, span=MAY, pictures=4
        )
        for asset in source.assets.values():
            asset.width, asset.height = PORTRAIT if _share(asset.id) < 0.4 else WIDE
        return replace(source, film_screen=LANDSCAPE)

    before, after = _cuts(tmp_path, monkeypatch, make)

    assert _own(after) == [row["asset_id"] for row in before]


# -- which still joins ------------------------------------------------------------------------


class _Exif:
    latitude, longitude = BEACH[0], BEACH[1]


class _Asset:
    def __init__(self, asset_id, size):
        self.id = asset_id
        self.width, self.height = size
        self.exif_info = _Exif()
        self.people = ()


def _rows(*specs):
    rows, assets = [], {}
    for index, (asset_id, size, extra) in enumerate(specs):
        rows.append(
            {
                "asset_id": asset_id,
                "taken": f"2030-05-10T10:{index:02d}:00",
                "seconds": 4.0,
                "kind": "still",
            }
            | extra
        )
        assets[asset_id] = _Asset(asset_id, size)
    return rows, assets


def _film(*pool, wide=6, lead=("lead", PORTRAIT, {})):
    """Landscape shots, then a lone portrait one; ``pool`` stills are left out of the film."""
    rows, assets = _rows(*((f"k{i}", WIDE, {}) for i in range(wide)), lead, *pool)
    names = {spec[0] for spec in pool}
    cut = [row for row in rows if row["asset_id"] not in names]
    return cut, assets, [row for row in rows if row["asset_id"] in names]


def _join(film, *, screen=LANDSCAPE, alike=(), faces=None, refuses=lambda _row, _cut: None):
    cut, assets, pool = film
    repeats = SlotRepeats(lambda asset: "0" * 16 if asset in alike else _apart(asset), None)
    return join_partners(
        cut,
        pool=pool,
        screen=ScreenTime(screen, assets, repeats, faces),
        repeats=repeats,
        row_of={row["asset_id"]: row for row in pool}.get,
        refuses=refuses,
        quality=lambda asset: float(asset == "best"),
    )


def test_the_better_picture_joins_and_a_starred_one_first():
    film = _film(("plain", PORTRAIT, {}), ("best", PORTRAIT, {}))
    _join(film)
    assert [row["asset_id"] for row in _partners(film[0])] == ["best"]

    film = _film(("star", PORTRAIT, {"favourite": True}), ("best", PORTRAIT, {}))
    _join(film)
    lead, partner = film[0][-2:]
    assert (partner["asset_id"], partner[PARTNER_OF], partner["seconds"]) == ("star", "lead", 4.0)
    assert lead["slot"] == partner["slot"] == ["lead", "star"]


def test_a_partner_taken_before_its_lead_comes_first_on_the_screen():
    film = _film(("early", PORTRAIT, {"taken": "2030-05-10T10:05:30"}))
    _join(film)
    assert [row["asset_id"] for row in film[0][-2:]] == ["early", "lead"]
    assert film[0][-1]["slot"] == ["early", "lead"]


class _Held:
    rule = "audience"


@pytest.mark.parametrize(
    ("still", "why"),
    [
        (("p", PORTRAIT, {"taken": "2030-05-11T10:00:00"}), "occasion"),
        (("same", PORTRAIT, {}), "repeat"),
        (("face", PORTRAIT, {}), "faces"),
        (("held", PORTRAIT, {}), "audience"),
    ],
)
def test_a_still_that_breaks_a_rule_never_joins(still, why):
    film = _film(still)
    record = _join(
        film,
        alike=("lead", "same"),
        # Two faces in opposite corners: no cell keeps both.
        faces=lambda a: ((0, 0, 0.1, 0.02), (0.9, 0.98, 1, 1)) if a.id == "face" else (),
        refuses=lambda row, _cut: _Held if row["asset_id"] == "held" else None,
    )

    assert not _partners(film[0])
    assert record["asked"] == [{why: 1}]


def test_a_partner_never_repeats_one_that_already_joined():
    def film():
        rows, assets = _rows(
            *((f"k{i}", WIDE, {}) for i in range(10)),
            ("lead", PORTRAIT, {}),
            ("p", PORTRAIT, {}),
            ("between", WIDE, {}),
            ("b", PORTRAIT, {}),
            ("twin", PORTRAIT, {}),
        )
        pool = [row for row in rows if row["asset_id"] in {"p", "twin"}]
        return [row for row in rows if row not in pool], assets, pool

    assert _join(film())["joined"] == 2
    # Each lead has a still of its own, but the two stills are one picture.
    assert _join(film(), alike=("p", "twin"))["asked"] == [{"joined": 1}, {"repeat": 1}]


def _two_leads(early, late, *, wide):
    """A lone portrait early and one late, each with one still of its own left out."""
    return _pool_film(
        *((f"k{i}", WIDE, {}) for i in range(wide)),
        ("lead-1", PORTRAIT, {}),
        ("early", PORTRAIT, early),
        ("between", WIDE, {}),
        ("lead-2", PORTRAIT, {}),
        ("late", PORTRAIT, late),
    )


def _pool_film(*specs):
    rows, assets = _rows(*specs)
    pool = [row for row in rows if row["asset_id"] in {"early", "late"}]
    return [row for row in rows if row not in pool], assets, pool


STAR = {"favourite": True}


@pytest.mark.parametrize(
    ("early", "late", "seated"),
    [
        ({}, STAR, "late"),
        # Among equals the film's own order decides, as with no star at all.
        ({}, {}, "early"),
        (STAR, {}, "early"),
        (STAR, STAR, "early"),
    ],
)
def test_one_seat_goes_to_the_lead_whose_partner_is_starred(early, late, seated):
    film = _two_leads(early, late, wide=4)
    record = _join(film)

    assert (record["room"], record["joined"]) == (1, 1)
    assert [row["asset_id"] for row in _partners(film[0])] == [seated]


def test_a_starred_still_that_cannot_join_leaves_the_seat_to_the_first_lead():
    film = _two_leads({}, STAR, wide=4)
    record = _join(film, refuses=lambda row, _cut: _Held if row["asset_id"] == "late" else None)

    assert [row["asset_id"] for row in _partners(film[0])] == ["early"]
    assert record["asked"] == [{"joined": 1}, {"audience": 1}]


def test_with_a_seat_for_every_lead_a_star_changes_nothing():
    starred, plain = _two_leads({}, STAR, wide=10), _two_leads({}, {}, wide=10)

    assert _join(starred) == _join(plain)
    assert [row["asset_id"] for row in starred[0]] == [row["asset_id"] for row in plain[0]]


def test_a_partner_never_sits_past_another_shot():
    film = _film(("early", PORTRAIT, {"taken": "2030-05-10T09:59:00"}))
    assert _join(film)["asked"] == [{}]


def test_only_stills_of_the_other_shape_pair():
    assert _join(_film(("wide", WIDE, {})))["stills"] == 0
    assert _join(_film(("live", PORTRAIT, {"kind": "live-motion"})))["stills"] == 0
    video = ("lead", PORTRAIT, {"kind": "video"})
    assert _join(_film(("p", PORTRAIT, {}), lead=video))["leads"] == 0


def test_a_film_with_no_shared_screen_left_takes_no_partner():
    film = _film(("p", PORTRAIT, {}), wide=4)
    assert _join(film)["room"] == 0
    assert not _partners(film[0])


def test_the_canvas_is_the_film_s_own_vote():
    # Six portrait shots turn the film portrait: its lone landscape one is the lead.
    rows, assets = _rows(
        *((f"k{i}", PORTRAIT, {}) for i in range(6)), ("lead", WIDE, {}), ("p", WIDE, {})
    )
    film = (rows[:-1], assets, rows[-1:])

    _join(film, screen=FilmScreen((1920, 1080), "blur", turns="landscape"))

    assert [row["slot"] for row in _partners(film[0])] == [["lead", "p"]]


def test_the_plan_records_the_canvas_its_slots_were_decided_on(tmp_path):
    turning = FilmScreen((1920, 1080), "blur", turns="landscape")

    tall = _plan(_library(tmp_path / "tall", portrait=0.9, screen=turning))
    wide = _plan(_library(tmp_path / "wide", portrait=0.1, screen=turning))
    fixed = _plan(_library(tmp_path / "fixed", portrait=0.9))

    assert (tall["orientation"], wide["orientation"]) == ("portrait", "landscape")
    assert fixed["orientation"] == "landscape"


class _Stands:
    def ensure(self, _assets, _needs=None):
        return None

    def needs(self, *_args):
        return 0

    def stands(self, *_args):
        return True

    def stands_unaided(self, _asset):
        return True


def test_pictures_minutes_apart_may_share_a_screen_they_could_not_follow():
    checks = PictureAdmission(standing=_Stands(), audience=None, thumbnail_hash=None)
    lead = {"asset_id": "lead", "taken": "2030-05-10T10:00:00", "moment": "m"}
    beside = {"asset_id": "p", "taken": "2030-05-10T10:01:00", "moment": "m"}

    # Spacing keeps one moment from taking two screens; these two take one.
    assert checks.admits(beside, cut=[lead], tier_of={}).rule == "capture spacing"
    assert checks.refuses_beside(beside, [lead]) is None


def test_the_render_s_canvas_vote_leaves_partners_out():
    class Clip:
        def __init__(self, asset_id):
            self.asset_id = asset_id

    class Pick:
        def __init__(self, asset_id, partner_of=None):
            self.asset_id, self.partner_of = asset_id, partner_of

    clips = [Clip("a"), Clip("pa"), Clip("b")]
    picks = (Pick("a"), Pick("pa", "a"), Pick("b"))

    assert [clip.asset_id for clip in voting_clips(clips, picks)] == ["a", "b"]
    assert voting_clips(clips, ()) == clips


# -- the cut keeps its own time ----------------------------------------------

FPS = 30


def _frames(seconds: float) -> int:
    return round(seconds * FPS)


@pytest.mark.parametrize("case", CASES, ids=lambda c: "-".join(f"{v}" for v in c.values()))
def test_the_film_s_content_is_as_long_as_before_to_the_frame(tmp_path, monkeypatch, case):
    with monkeypatch.context() as patch:
        _without_partners(patch)
        before = _plan(_library(tmp_path / "before", **case))
    after = _plan(_library(tmp_path / "after", **case))

    # Every shot of the cut keeps its own time, so every boundary outside a shared slot
    # stays where it was; a partner plays inside its lead's time.
    own = {row["asset_id"]: row["seconds"] for row in after["carriers"] if not row.get(PARTNER_OF)}
    assert [_frames(own[row["asset_id"]]) for row in before["carriers"]] == [
        _frames(row["seconds"]) for row in before["carriers"]
    ]
    assert _frames(after["duration_realization"]["selected_content_seconds"]) == _frames(
        before["duration_realization"]["selected_content_seconds"]
    )


def test_the_cut_s_own_shared_slots_stay_as_they_were(tmp_path, monkeypatch):
    # The cut's own neighbours already share their slots, and selection already spent the
    # pages they free on more of the period; the pool keeps those slots as they are.
    before, after = _cuts(tmp_path, monkeypatch, lambda p: _library(p, portrait=0.4))

    own_slots = {tuple(row["slot"]) for row in before if len(row["slot"]) > 1}
    assert own_slots
    assert own_slots <= {tuple(row["slot"]) for row in after}
