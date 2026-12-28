"""What a surface is worth: rare and long, by the same measure for every one."""

import pytest

from immich_memories.route_map.surfaces import BAR, WORDS, bits_of, score_of


def test_the_rarer_a_surface_the_less_time_it_needs():
    assert score_of(bits_of("sett"), 5) < BAR < score_of(bits_of("sett"), 60)
    assert score_of(bits_of("gravel"), 60) < BAR < score_of(bits_of("gravel"), 240)


@pytest.mark.parametrize("rough", ["asphalt", "paved", "unpaved", "ground"])
def test_what_is_usual_or_could_be_anything_has_no_word(rough):
    assert rough not in WORDS
