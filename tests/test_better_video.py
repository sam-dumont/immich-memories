"""Of the videos of one moment, the film takes the one that shows clearly more."""

from __future__ import annotations

from itertools import permutations

import pytest

from immich_memories.analysis.clips.happening import Moment
from immich_memories.analysis.structure.better_video import with_the_better_videos
from tests.conftest import make_asset

CARS, A_FEW, THE_BUNCH = 0.4, 0.45, 1.6


class Shown:
    def __init__(self, people, known=(), visible=(), heard=()):
        self._heard = heard
        self._visible = visible
        self._people, self._known = people, known

    def __call__(self, asset_id, _around):
        face = 0.1 if asset_id in self._visible else 0.0
        return [Moment(n / 2, 5.0, face, self._people[asset_id]) for n in range(40)]

    def speech(self, asset_id, hold):
        return [(1.0, hold)] if asset_id in self._heard else []

    def shows_somebody_known(self, asset_id):
        return asset_id in self._known


def _row(name, **more):
    return {
        "asset_id": name, "kind": "video", "seconds": 6.0, "raw_seconds": 20.0,
        "moment_alternatives": [],
    } | more  # fmt: skip


def _film(people, *, known=(), visible=(), heard=(), keep=(), refused=(), **shot):
    first, *others = people
    film, out = with_the_better_videos(
        [_row("before"), _row(first, moment_alternatives=others, **shot)],
        assets={name: make_asset(name) for name in people},
        moments=Shown(people, known, visible, heard),
        row_of=_row,
        refuses=lambda row, _rest: "no" if row["asset_id"] in refused else None,
        keep=keep,
    )
    return [row["asset_id"] for row in film], out


def test_the_bunch_takes_the_place_of_the_cars():
    film, [left_out] = _film({"cars": CARS, "few": A_FEW, "bunch": THE_BUNCH})
    assert film == ["before", "bunch"]
    assert left_out["asset_id"] == "cars" and left_out["reason"]


@pytest.mark.parametrize("extra", [{}, {"few": A_FEW}])
def test_a_known_person_keeps_the_place_they_won_whichever_video_is_read_next(extra):
    alternatives = {"family": CARS, "crowd": THE_BUNCH, **extra}
    for order in permutations(alternatives.items()):
        film, _ = _film(
            {"road": 0.0, **dict(order)}, known=("family",), visible=("family", "crowd")
        )
        assert film[-1] == "family", order


@pytest.mark.parametrize("blocked", ["refused", "speaking", "starred"])
def test_a_known_alternative_still_has_to_pass_the_same_checks(blocked):
    film, _ = _film(
        {"talk": CARS, "crowd": THE_BUNCH, "family": THE_BUNCH},
        known=("family",),
        visible=("talk", "family", "crowd"),
        refused=("family",) if blocked == "refused" else (),
        heard=("talk",) if blocked == "speaking" else (),
        favourite=blocked == "starred",
    )
    assert film[-1] == ("crowd" if blocked == "refused" else "talk")


def test_two_familiar_faces_count_the_same_when_both_are_replacements():
    film, _ = _film(
        {"road": 0.0, "another": A_FEW, "first": CARS},
        known=("first", "another"),
        visible=("first", "another"),
    )
    assert film[-1] == "another"


def test_hardly_more_is_no_reason():
    film, out = _film({"cars": CARS, "few": A_FEW})
    assert film == ["before", "cars"] and not out


@pytest.mark.parametrize(
    "why",
    [
        pytest.param({"known": ("cars",)}, id="somebody-the-library-knows"),
        pytest.param({"favourite": True}, id="a-star"),
        pytest.param({"keep": ("cars",)}, id="asked-for"),
        pytest.param({"start_time": 3.0}, id="a-part-the-owner-set"),
        pytest.param({"refused": ("bunch",)}, id="the-other-may-not-be-shown"),
        pytest.param({"kind": "still"}, id="a-photo"),
    ],
)
def test_what_matters_more_keeps_its_video(why):
    assert _film({"cars": CARS, "bunch": THE_BUNCH}, **why)[0] == ["before", "cars"]


@pytest.mark.parametrize("visible", [True, False])
def test_speech_keeps_the_video_only_when_a_speaker_is_in_view(visible):
    film, _ = _film(
        {"talk": CARS, "crowd": THE_BUNCH},
        visible=("talk", "crowd") if visible else (),
        speech_regions=[(1.0, 4.0)],
    )

    assert film[-1] == ("talk" if visible else "crowd")


@pytest.mark.parametrize("both", [True, False])
def test_speech_heard_on_the_first_run_breaks_a_tie_only_when_one_has_it(both):
    film, _ = _film(
        {"talk": CARS, "crowd": THE_BUNCH},
        visible=("talk", "crowd"),
        heard=("talk", "crowd") if both else ("talk",),
    )
    assert film[-1] == ("crowd" if both else "talk")
