"""A few long shots should not make a short outing spend as long again on its map."""

from dataclasses import replace

from immich_memories.analysis.clips.budget import MOTION_CAP_SECONDS, NOMINAL_STILL_SECONDS
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS, most_about_outing
from immich_memories.route_map.pace import MAP_SECONDS
from tests.test_route_passages import SHARES, film_of, outing, planned


def _long_clips(**options):
    cut = film_of(others=0, **options)
    return replace(
        cut,
        shots=tuple(replace(s, moving=True, seconds=MOTION_CAP_SECONDS) for s in cut.shots),
    )


def test_a_few_long_clips_leave_one_whole_map_without_speeding_it_up():
    cut = _long_clips()
    maps = planned(outing(3, SHARES), cut, one_event=True, automatic=True)

    [unit] = maps
    assert unit.options["whole"]
    assert (
        MAP_SECONDS
        <= unit.beats * PLANNED_BEAT_SECONDS
        <= len(cut.screens()) * NOMINAL_STILL_SECONDS
    )
    assert unit.options["about_outing"] == most_about_outing(cut.seconds)


def test_a_shared_screen_funds_one_stop_and_manual_length_keeps_the_spare_time():
    names = tuple("abcdefgh")
    day = outing(4, {key: i / (len(names) - 1) for i, key in enumerate(names)})
    pair = ("b", "c")
    clips = _long_clips(names=names)
    cut = replace(
        clips, shots=tuple(replace(s, moving=s.asset_id not in pair) for s in clips.shots)
    )
    separate = planned(day, cut, one_event=True, automatic=True)
    assert len(separate) > 1

    # The same two stills appear together, so there is one fewer screen to cut back to.
    shared = replace(
        cut,
        shots=tuple(replace(s, slot=pair) if s.asset_id in pair else s for s in cut.shots),
    )
    [whole] = planned(day, shared, one_event=True, automatic=True)
    assert whole.options["whole"]

    asked = replace(shared, allowed_seconds=shared.seconds + 55.0)
    pieces = planned(day, asked, one_event=True, automatic=False)
    assert len(pieces) > 1
    assert pieces[0].options["piece"]["since"] is None
    assert pieces[-1].options["piece"]["until"] is None
    assert (
        shared.seconds + sum(u.beats * PLANNED_BEAT_SECONDS for u in pieces)
        <= asked.allowed_seconds
    )
