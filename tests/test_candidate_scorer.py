"""Which film automation makes tonight: the one that has its day, then the fullest one waiting."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from immich_memories.automation.candidate_scorer import score_and_rank
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.reasons import because

TODAY = date(2026, 8, 24)
_TYPE = {
    CandidateCategory.MONTHLY_REVIEW: "monthly_highlights",
    CandidateCategory.BIRTHDAY: "person_spotlight",
    CandidateCategory.EMERGENT_DAY: "special_day",
    CandidateCategory.BACKFILL: "monthly_backfill",
}


def film(
    category: CandidateCategory,
    *,
    score: float = 0.55,
    pictures: int = 200,
    days: int = 8,
    ago: int = 20,
    name: str = "",
) -> MemoryCandidate:
    end = TODAY - timedelta(days=ago)
    return MemoryCandidate(
        memory_type=_TYPE.get(category, category.value),
        category=category,
        date_range_start=end - timedelta(days=days - 1),
        date_range_end=end,
        person_names=[],
        memory_key=f"{category}:{name}:{end}:{pictures}",
        score=score,
        reason=because("{count} assets across the year, never generated", count=pictures),
        asset_count=pictures,
    )


def order(*films: MemoryCandidate) -> list[CandidateCategory]:
    return [c.category for c in score_and_rank(list(films), TODAY)]


@pytest.mark.parametrize("category", [CandidateCategory.TRIP, CandidateCategory.ALBUM])
def test_a_film_never_made_loses_nothing_by_its_age(category):
    (new,) = score_and_rank([film(category, ago=20)], TODAY)
    (old,) = score_and_rank([film(category, ago=4000)], TODAY)

    assert old.score == new.score


def test_what_is_tied_to_a_date_fades_as_the_date_passes():
    fresh = film(CandidateCategory.HOLIDAY, ago=5, pictures=300, name="fresh")
    late = film(CandidateCategory.HOLIDAY, ago=90, pictures=300, name="late")
    score_and_rank([fresh], TODAY), score_and_rank([late], TODAY)

    assert late.score < fresh.score


def test_last_month_a_birthday_and_the_season_come_before_anything_that_can_wait():
    waiting = film(CandidateCategory.TRIP, score=0.75, days=14, pictures=900)

    for category in (
        CandidateCategory.MONTHLY_REVIEW,
        CandidateCategory.BIRTHDAY,
        CandidateCategory.SEASON,
    ):
        assert order(waiting, film(category, score=0.1, days=30))[0] is category


def test_on_this_day_has_its_own_place_when_its_turn_has_come():
    ranked = order(
        film(CandidateCategory.TRIP, score=0.75, days=14, pictures=900),
        film(CandidateCategory.ON_THIS_DAY, score=0.35, days=1, pictures=20, ago=0),
        film(CandidateCategory.BIRTHDAY, score=0.2, days=365),
    )

    assert ranked == [
        CandidateCategory.BIRTHDAY,
        CandidateCategory.ON_THIS_DAY,
        CandidateCategory.TRIP,
    ]


@pytest.mark.parametrize("category", [CandidateCategory.EMERGENT_DAY, CandidateCategory.HOLIDAY])
def test_what_can_only_come_now_goes_before_what_can_wait(category):
    ranked = order(
        film(CandidateCategory.YEAR_IN_REVIEW, score=0.8, days=365, pictures=6000),
        film(CandidateCategory.ON_THIS_DAY, score=0.35, days=1, pictures=20, ago=0),
        film(category, score=0.48, days=1 if category == "emergent_day" else 9000, pictures=63),
        film(CandidateCategory.BIRTHDAY, score=0.2, days=365),
    )

    assert ranked == [
        CandidateCategory.BIRTHDAY,
        category,
        CandidateCategory.ON_THIS_DAY,
        CandidateCategory.YEAR_IN_REVIEW,
    ]


def test_a_special_day_of_a_few_pictures_waits_like_any_short_film():
    assert order(
        film(CandidateCategory.EMERGENT_DAY, score=0.8, days=1, pictures=30, ago=0),
        film(CandidateCategory.TRIP, score=0.1),
    ) == [CandidateCategory.TRIP, CandidateCategory.EMERGENT_DAY]


def test_a_missed_month_of_the_last_year_comes_newest_first_then_the_fullest():
    months = [
        film(CandidateCategory.BACKFILL, days=30, ago=ago, pictures=pictures)
        for ago, pictures in ((60, 80), (200, 900), (400, 90), (430, 600))
    ]

    def made(months):
        return score_and_rank(months, TODAY)[0].asset_count

    assert made(months) == 80
    assert made(months[2:]) == 600


def test_a_short_film_waits_for_a_night_with_nothing_bigger():
    ranked = order(
        film(CandidateCategory.ALBUM, score=0.9, days=1, pictures=25),
        film(CandidateCategory.TRIP, score=0.1, days=8, pictures=200),
    )

    assert ranked == [CandidateCategory.TRIP, CandidateCategory.ALBUM]


def test_the_fuller_film_comes_first():
    thin, full = (
        film(CandidateCategory.TRIP, pictures=45, name="thin"),
        film(CandidateCategory.TRIP, pictures=300, name="full"),
    )

    assert [c.asset_count for c in score_and_rank([thin, full], TODAY)] == [300, 45]


def test_a_year_of_a_few_pictures_comes_after_a_full_trip():
    assert order(
        film(CandidateCategory.YEAR_IN_REVIEW, score=0.8, days=365, pictures=60),
        film(CandidateCategory.TRIP, score=0.55),
    ) == [CandidateCategory.TRIP, CandidateCategory.YEAR_IN_REVIEW]


def test_the_score_says_the_order_and_stays_between_zero_and_one():
    ranked = score_and_rank(
        [film(category, score=1.0, name=str(category)) for category in CandidateCategory], TODAY
    )
    scores = [c.score for c in ranked]

    assert scores == sorted(scores, reverse=True)
    assert all(0.0 <= score <= 1.0 for score in scores)


def test_a_candidate_with_no_pictures_is_ranked_without_an_error():
    (empty,) = score_and_rank([film(CandidateCategory.ALBUM, pictures=0)], TODAY)

    assert empty.score >= 0.0


@pytest.mark.parametrize(
    ("category", "pictures", "days", "said"),
    [
        (CandidateCategory.BIRTHDAY, 200, 365, "first, while it is recent"),
        (CandidateCategory.EMERGENT_DAY, 63, 1, "now, it can't wait"),
        (CandidateCategory.ON_THIS_DAY, 20, 1, "once a week"),
        (CandidateCategory.TRIP, 200, 8, "about 2 min of film"),
        (CandidateCategory.ALBUM, 25, 1, "short, for a night with nothing bigger"),
    ],
)
def test_the_reason_says_why_a_film_has_its_place(category, pictures, days, said):
    (ranked,) = score_and_rank([film(category, pictures=pictures, days=days)], TODAY)

    assert ranked.reason == f"{pictures} assets across the year, never generated · {said}"


def test_one_key_is_ranked_once_with_its_better_score():
    twice = [film(CandidateCategory.TRIP, score=s) for s in (0.3, 0.6)]

    assert len(score_and_rank(twice, TODAY)) == 1


def test_each_kind_with_a_backlog_offers_one_a_night():
    kinds = (
        CandidateCategory.SEASON,
        CandidateCategory.HOLIDAY,
        CandidateCategory.ALBUM,
        CandidateCategory.BACKFILL,
        CandidateCategory.PERSON_MONTHLY,
    )
    ranked = order(*(film(kind, name=str(i)) for kind in kinds for i in range(3)))

    assert sorted(ranked) == sorted(kinds)
