"""Course comparisons use the locally recorded length, independently of event identity."""

import pytest


@pytest.mark.parametrize(
    ("length", "options", "near", "confidence"),
    [
        (21080, [42195, 21097.5, 10000], 21097.5, "high"),
        (22200, [10000, 21097.5, 42195], 21097.5, "medium"),
        (83000, [40000, 80000, 130000], 80000, "high"),
        (8000, [42195], 42195, "low"),
        (81000, [80000, 82000], 80000, "low"),
        (80500, [80000, 82000], 80000, "low"),
    ],
)
def test_nearest_advertised_course_and_ambiguity(length, options, near, confidence):
    from immich_memories.analysis.events.course_distance import closest_course

    for courses in (options, list(reversed(options))):
        match = closest_course(length, courses)
        assert match and (match.metres, match.confidence) == (near, confidence)


def test_no_usable_recording_or_courses():
    from immich_memories.analysis.events.course_distance import closest_course

    for m in (None, 0, float("nan"), -200):
        assert closest_course(m, [20000]) is None
    assert closest_course(10000, [0, -1, float("inf")]) is None
