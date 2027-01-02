"""Which faces a film about somebody runs through, and the photo of the film they end on."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from operator import eq
from random import Random

import pytest

from immich_memories.analysis.audience.shareability import FlagRow
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.face_passage import FacePassage
from immich_memories.analysis.reading.case import Case
from immich_memories.analysis.structure.face_search import FaceSearch, whose_time
from immich_memories.api.models import Asset, AssetType, Person
from immich_memories.api.person_expression import PersonExpression
from immich_memories.photos.face_eyes import SeenEyes
from immich_memories.processing.shot_layout import FilmScreen
from immich_memories.timeperiod import DateRange
from tests.test_editorial_depth_fill import _apart
from tests.test_extra_pictures import heads, library, on_a_nas, searched

_BORN = datetime(2024, 3, 1, tzinfo=UTC)
_UNTIL = _BORN + timedelta(days=365)
_SINCE_LOCAL, _UNTIL_LOCAL = _BORN.replace(tzinfo=None), _UNTIL.replace(tzinfo=None)
_KIT = Person(id="kit", name="Kit", birthDate=_BORN)
_PARENT = Person(id="a-parent", name="Robin")
_CLEAR = SeenEyes(
    left=(0.4, 0.4),
    right=(0.6, 0.4),
    settled=True,
    apart=80,
    dark=0.7,
    open=0.6,
    with_lights=(0.7, 0.6),
    turned=0.02,
    leans=1.0,
    light=0.55,
    burnt=0.0,
    tint=(8.0, 12.0),
)


def _photo(day: float, name: str = "", people=(_KIT,), starred: bool = False) -> Asset:
    taken = _BORN + timedelta(days=day, hours=12)
    return Asset(
        id=name or f"day-{round(10 * day):04}",
        type=AssetType.IMAGE,
        fileCreatedAt=taken,
        fileModifiedAt=taken,
        updatedAt=taken,
        width=1500,
        height=2000,
        isFavorite=starred,
        people=list(people),
    )


class _Eyes:
    """Everybody's face is in the middle, with clear eyes unless said otherwise."""

    def __init__(self, seen=None, *, there: bool = True) -> None:
        self.seen, self.there, self.read = seen or {}, there, []

    def ready(self) -> bool:
        return self.there

    def face(self, asset, person):
        return (0.3, 0.2, 0.7, 0.6) if any(row.id == person for row in asset.people) else None

    def eyes(self, asset, _face):
        self.read.append(asset.id)
        return self.seen.get(asset.id, _CLEAR)


_YEAR = [_photo(day + part / 10) for day in range(1, 360) for part in range(3)]
_SHOTS = [_photo(day, f"shot-{day}") for day in (20, 180, 300, 355, 363)]


_CHOSEN = (
    "0050 0111 0121 0202 0240 0351 0371 0471 0502 0591 0651 0700 0742 0791 0851 0952 0961 1071 "
    "1100 1140 1221 1281 1352 1380 1440 1520 1580 1662 1700 1731 1802 1851 1910 1971 2031 2090 "
    "2150 2250 2292 2331 2391 2450 2561 2592 2652 2701 2770 2850 2892 2941 3012 3072 3121 3192 "
    "3252 3312 3351 3421 3521 3531 shot-363"
)


def _found(eyes, photos=_YEAR, shots=_SHOTS, may_show=lambda _asset: True) -> list[str]:
    search = FaceSearch(shots, photos, (1080, 1920), eyes, may_show, eq)
    return [face.asset_id for face in search.found("kit", _SINCE_LOCAL, _UNTIL_LOCAL)]


def test_a_year_of_faces_ends_on_the_films_last_clear_one():
    dim = {"shot-363": replace(_CLEAR, light=0.1)}
    eyes = _Eyes(dim)
    found = _found(eyes)
    assert found[-1] == "shot-355"
    assert not any(name.startswith("shot") for name in found[:-1])
    assert 50 <= len(found) <= 61
    assert found[:-1] == sorted(found[:-1])
    # A few of every few days are read, not a whole year of photos.
    assert len(eyes.read) < 400 < len(_YEAR)


def test_more_photos_of_the_days_without_a_clear_face_are_read():
    turned = {photo.id: replace(_CLEAR, turned=0.8) for photo in _YEAR[87:105]}
    del turned[_YEAR[104].id]
    assert _YEAR[104].id in _found(_Eyes(turned))


def test_a_film_reads_450_photos_at_most_however_many_there_are():
    crowded = [_photo(day + part / 20) for day in range(1, 360) for part in range(9)]
    closed = replace(_CLEAR, settled=False)
    eyes = _Eyes({photo.id: closed for photo in crowded})
    assert not _found(eyes, crowded, [_photo(363, "shot-363")])
    # And the last shot of the film, which the run would end on.
    assert len(eyes.read) == 451


def _all_sorts(photos) -> dict[str, SeenEyes]:
    """Faces as a library has them: turned, dim, half asleep, with a window in their eyes."""
    random = Random(7)
    seen = {}
    for photo in photos:
        dark, opened = random.uniform(0.45, 0.8), random.uniform(0.2, 0.8)
        window = random.random() < 0.3
        seen[photo.id] = replace(
            _CLEAR,
            dark=dark,
            open=opened,
            with_lights=(dark * 0.7, opened * 0.6) if window else (dark, opened),
            turned=random.uniform(-0.45, 0.45),
            leans=random.uniform(-26, 26),
            light=random.uniform(0.28, 0.7),
        )
    return seen


def test_the_same_photos_always_give_the_same_faces():
    """The maintainer approved a run face by face. A change that reads fewer photos, or weighs them
    another way, takes other ones: then the new run has to be looked at again."""
    eyes = _Eyes(_all_sorts(_YEAR))
    assert " ".join(name.removeprefix("day-") for name in _found(eyes)) == _CHOSEN


def test_a_photo_that_may_not_be_shown_gives_way_to_another_of_its_days():
    asked = []

    def may_show(asset: Asset) -> bool:
        asked.append(asset.id)
        return len(asked) > 20

    found = _found(_Eyes(), may_show=may_show)
    assert len(found) >= 40 and not set(found) & set(asked[:20])
    assert len(asked) == len(set(asked))


@pytest.mark.parametrize(
    ("eyes", "photos", "shots", "said"),
    [
        (_Eyes(there=False), _YEAR, _SHOTS, ""),
        (_Eyes(), _YEAR[:450] + _YEAR[700:], _SHOTS, "too much of the time"),
        (_Eyes(), _YEAR, [_photo(355, "nobody", [_PARENT])], "no photo of the film"),
        # The year isn't over where the film last shows them.
        (_Eyes(), _YEAR, _SHOTS[:2], "too much of the time"),
        (_Eyes(), [], _SHOTS, "too much of the time"),
    ],
    ids=["no-detector", "months-missing", "nobody-to-end-on", "ends-too-soon", "no-photos"],
)
def test_without_what_it_needs_there_is_no_run_and_one_line_says_why(
    eyes, photos, shots, said, caplog
):
    with caplog.at_level("INFO"):
        assert _found(eyes, photos, shots) == []
    lines = [row.message for row in caplog.records if "No run of faces" in row.message]
    # The reader says itself that it can't be used.
    assert len(lines) == (1 if said else 0) and all(said in line for line in lines)


def _case(start=_BORN, *, birthday=None, product="person_spotlight", people=("Kit",), person="kit"):
    return Case(
        "key",
        "label",
        product,
        (DateRange(start, _UNTIL),),
        60.0,
        "",
        people=people,
        celebrated_birthday=birthday,
        resolved_person_condition=PersonExpression("person", value=person),
    )


def test_a_life_so_far_and_a_year_to_a_birthday_have_a_run_and_nothing_else_does():
    together = [_photo(day, people=[_KIT, _PARENT]) for day in range(300)]
    later = _BORN + timedelta(days=90)

    def who(case):
        found = whose_time(case, together, together)
        return found and found[0]

    assert who(_case()) == "kit"
    assert who(_case(later, birthday="03-01")) == "kit"
    assert who(_case(later)) is None
    assert who(_case(product="year_in_review")) is None
    assert who(_case(people=("Kit", "Robin"))) is None
    # A parent is on every photo as well: the film is still about who was asked for.
    assert who(_case(birthday="03-01", person="a-parent")) == "a-parent"


def _clear(eyes, photos, shots=_SHOTS):
    search = FaceSearch(shots, photos, (1920, 1080), eyes, lambda _asset: True, eq)
    return search.clear("kit", _SINCE_LOCAL, _UNTIL_LOCAL)


def test_a_wall_of_faces_takes_every_one_whichever_way_it_looks():
    photos = [_photo(day) for day in range(10, 350, 20)]
    looks = {
        photos[1].id: replace(_CLEAR, turned=0.8, settled=False),
        photos[2].id: replace(_CLEAR, dark=0.1, open=0.1, with_lights=(0.1, 0.1)),
        photos[3].id: replace(_CLEAR, burnt=0.4),
    }
    found = _clear(_Eyes(looks), photos)
    assert found.keys() == {row.id for row in (*photos, *_SHOTS)} - {photos[3].id}
    assert set(found.values()) == {(0.3, 0.2, 0.7, 0.6)}


@pytest.mark.parametrize("usual", [0.2, 0.35, 0.7])
def test_a_face_in_the_dark_stays_out_beside_that_person_s_others(usual):
    """The same share of what is usual for them, whether their skin is dark or light."""
    photos = [_photo(day) for day in range(10, 350, 20)]
    seen = {row.id: replace(_CLEAR, light=usual) for row in (*photos, *_SHOTS)}
    seen[photos[5].id] = replace(_CLEAR, light=usual * 0.4)
    assert {row.id for row in photos} - _clear(_Eyes(seen), photos).keys() == {photos[5].id}


def test_a_wall_of_faces_shows_nobody_beside_them():
    together = _photo(50, "together", people=(_KIT, _PARENT))
    assert "together" not in _clear(_Eyes(), [_photo(40), together])


def test_without_a_detector_there_are_no_faces():
    assert _clear(_Eyes(there=False), [_photo(40)]) == {}


def _month_of_faces(tmp_path):
    source = library(tmp_path, days=31, product="person_spotlight")
    for asset in source.assets.values():
        asset.people = [_KIT]
        asset.width, asset.height = 1500, 2000
    case = replace(
        source.case,
        people=("Kit",),
        celebrated_birthday="05-31",
        resolved_person_condition=PersonExpression("person", value="kit"),
    )
    return replace(source, case=case, film_screen=FilmScreen((1080, 1920), "blur"))


def _passage(source, preview=_apart):
    # A settled film with a few photos each week, including one on the last day.
    keys = [f"d{day:03d}-m0-p0" for day in range(0, 31, 3)]
    cut = [{"asset_id": key, "kind": "still", "seconds": 4.0} for key in keys]
    material = searched(source, cut, eyes=_Eyes(), thumbnail_hash=preview)
    shots = tuple(CutShot(key, 4.0, taken_at=source.assets[key].local_taken_at) for key in keys)
    return next(FacePassage().units(SettledCut(shots, 6.5, material=material)))


def test_a_face_does_not_show_the_same_photo_on_two_days(tmp_path):
    source = _month_of_faces(tmp_path)
    before = _passage(source)
    first, later = before.extra[3], before.extra[-3]

    # Different IDs and dates for two copies of the very same photo.
    def preview(key):
        return _apart(first if key == later else key)

    after = _passage(source, preview)
    assert len({preview(key) for key in after.extra}) == len(after.extra)
    assert len(after.extra) == len(before.extra)
    assert after.chosen == before.chosen


def test_faces_replacing_a_copy_still_have_to_pass_the_films_checks(tmp_path):
    source = on_a_nas(_month_of_faces(tmp_path), audience="shareable")
    before = _passage(source)
    early, later = before.extra[3], before.extra[-3]

    def preview(key):
        return _apart(early if key == later else key)

    after = _passage(source, preview)
    [replacement] = set(after.extra) - set(before.extra)
    hidden, private, blurred = before.extra[6:9]
    source.assets[hidden].visibility = "hidden"
    heads(source, private, venue="bedroom")
    source.annotations[blurred] += " | SOFT (blurry)"
    source.shareability_flags[replacement] = (FlagRow(replacement, "review", "", "owner"),)

    shared = _passage(source, preview)
    assert not {hidden, private, blurred, replacement, later}.intersection(shared.extra)
    assert shared.chosen == before.chosen
