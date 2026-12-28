"""Which photos of the film's person are looked at, and which of their runs may be shown."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from immich_memories.analysis.structure.person_search import runs_of_the_person, the_person
from immich_memories.api.models import Asset, AssetType, Person
from immich_memories.operations.cut_progress import announcing_stages
from immich_memories.photos.body_outlines import Body

_CANVAS = (1080, 1920)
_ANNA = Person(id="anna", name="Anna")
_OTHER = Person(id="other", name="")
_OUTLINE = np.zeros((80, 112), bool)
_OUTLINE[:, 44:68] = True
_BODY = Body(0.4, 0.15, 0.6, 0.85, False, np.packbits(_OUTLINE).tobytes())


def _photo(number: int, people=(_ANNA,)) -> Asset:
    day = datetime(2025, 1, 1, 12, tzinfo=UTC) + timedelta(days=3 * number)
    return Asset(
        id=f"photo-{number:03}",
        type=AssetType.IMAGE,
        fileCreatedAt=day,
        fileModifiedAt=day,
        updatedAt=day,
        width=1200,
        height=1600,
        people=list(people),
    )


class _Bodies:
    """Everybody has room for a body, and these are the ones that have one."""

    def __init__(self, whole=(), *, there: bool = True) -> None:
        self.whole, self.there, self.read = set(whole), there, []

    def ready(self) -> bool:
        return self.there

    def face(self, _asset, _person):
        return (0.45, 0.2, 0.55, 0.3)

    def bodies(self, photos):
        self.read = [photo.asset_id for photo in photos]
        return {name: _BODY for name in self.read if name in self.whole}


def _runs(bodies, *, may_show=lambda _asset: True, photos=None):
    photos = photos if photos is not None else [_photo(n) for n in range(100)]
    found = runs_of_the_person(
        [_photo(500)], photos, _CANVAS, bodies, lambda _a, _b: False, may_show
    )
    return [[row.asset_id for row in run] for run in found]


def test_the_run_is_of_who_is_on_most_of_the_shots():
    shots = [_photo(1), _photo(2), _photo(3, [_OTHER]), _photo(4, [_OTHER]), _photo(5, [_OTHER])]
    assert the_person(shots, [_photo(n) for n in range(80)]) == "anna"


def test_somebody_with_few_photos_has_no_run_and_none_is_read():
    bodies = _Bodies({"photo-001", "photo-010", "photo-020"})
    assert _runs(bodies, photos=[_photo(n) for n in range(30)]) == []
    assert bodies.read == []


def test_photos_of_too_few_days_are_not_read_at_all(caplog):
    # A hundred photos of two stays, months apart: no three of them are a week from each other.
    photos = [
        _photo(n).model_copy(update={"file_created_at": _photo(60 * (n % 2)).file_created_at})
        for n in range(100)
    ]
    bodies = _Bodies({photo.id for photo in photos})
    with caplog.at_level("INFO"):
        assert _runs(bodies, photos=photos) == []
    assert bodies.read == []
    assert [r.message for r in caplog.records] == [
        "No run of one person: too few photos could show them whole"
    ]


def test_the_search_is_a_step_of_the_run_only_when_there_is_one():
    for bodies, told in ((_Bodies(), ["cut.one_person"]), (_Bodies(there=False), [])):
        stages = []
        with announcing_stages(stages.append):
            _runs(bodies)
        assert [str(stage.label) for stage in stages] == told


def test_without_the_model_nothing_is_read():
    bodies = _Bodies({"photo-001", "photo-010", "photo-020"}, there=False)
    assert _runs(bodies) == [] and bodies.read == []


def test_a_picture_the_film_may_not_show_is_never_in_a_run():
    whole = [f"photo-{n:03}" for n in (1, 10, 20, 30)]
    refused = "photo-010"
    assert _runs(_Bodies(whole), may_show=lambda asset: asset.id != refused) == [
        [name for name in whole if name != refused]
    ]


def test_two_left_after_the_checks_are_no_run():
    whole = [f"photo-{n:03}" for n in (1, 10, 20)]
    assert _runs(_Bodies(whole), may_show=lambda asset: asset.id != "photo-010") == []


def test_only_pictures_in_a_run_go_through_the_costly_checks():
    asked = []

    def may_show(asset):
        asked.append(asset.id)
        return True

    whole = [f"photo-{n:03}" for n in (1, 10, 20)]
    assert _runs(_Bodies(whole), may_show=may_show) == [whole]
    assert sorted(asked) == whole
