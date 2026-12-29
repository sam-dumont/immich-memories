"""A film of a performance plays on what was recorded there, planned from times alone."""

from __future__ import annotations

from immich_memories.audio.recorded_soundtrack import (
    FilmShot,
    Piece,
    Recording,
    far_from_music,
    film_shots,
    lay_out_recordings,
)


def _recording(name: str, minute: float, seconds: float, *quiet: tuple[float, float]) -> Recording:
    """A recording started at this minute, all of it music but for these stretches."""
    edges = [0.0, *(edge for stretch in quiet for edge in stretch), seconds]
    music = [(a, b) for a, b in zip(edges[::2], edges[1::2], strict=True) if b > a]
    return Recording(name, minute * 60, tuple(music))


def _photo(minute: float) -> FilmShot:
    return FilmShot(f"photo-{minute}", minute * 60, 4.0)


def _video(recording: Recording, shows_from: float = 0.0) -> FilmShot:
    return FilmShot(recording.name, recording.taken, 6.0, shows_from=shows_from)


def _heard(pieces: list[Piece] | None) -> list[tuple[str, float, float]]:
    assert pieces is not None
    return [(piece.recording, round(piece.source, 3), piece.seconds) for piece in pieces]


def test_a_recording_plays_on_under_the_photos_after_its_video():
    band = _recording("band", 0, 30)

    pieces = lay_out_recordings([_video(band), _photo(1), _photo(2)], [band])

    assert _heard(pieces) == [("band", 0, 14)]


def test_the_recording_changes_where_the_next_video_starts():
    """Not at the photo before it, though that is nearer to the next video in time."""
    first, second = _recording("first", 0, 30), _recording("second", 60, 30)

    pieces = lay_out_recordings([_video(first), _photo(58), _video(second)], [first, second])

    assert _heard(pieces) == [("first", 0, 10), ("second", 0, 6)]


def test_photos_of_another_performance_get_a_recording_nobody_sees():
    first, unseen, last = (
        _recording(name, at, 30) for name, at in (("a", 0), ("b", 60), ("c", 90))
    )

    pieces = lay_out_recordings(
        [_video(first), _photo(2), _photo(61), _photo(62), _video(last)], [first, unseen, last]
    )

    assert _heard(pieces) == [("a", 0, 10), ("b", 21.7, 8), ("c", 0, 6)]


def test_a_photo_before_the_first_video_gets_another_recording_of_that_time():
    band, near = _recording("band", 10, 12), _recording("near", 20, 30)

    pieces = lay_out_recordings([_photo(9), _video(band), _photo(11)], [band, near])

    assert _heard(pieces) == [("near", 25.7, 4), ("band", 0, 10)]


def test_with_one_recording_the_first_photo_gets_a_part_nobody_hears_again():
    band = _recording("band", 10, 40)

    pieces = lay_out_recordings([_photo(9), _video(band), _photo(11)], [band])

    assert _heard(pieces) == [("band", 35.7, 4), ("band", 0, 10)]


def test_a_recording_that_runs_out_hands_over_where_a_photo_changes():
    short, other = _recording("short", 0, 11), _recording("other", 30, 30)

    pieces = lay_out_recordings([_video(short), _photo(1), _photo(2)], [short, other])

    assert _heard(pieces) == [("short", 0, 10), ("other", 25.7, 4)]


def test_talk_in_a_recording_is_not_used_under_photos():
    band = _recording("band", 0, 40, (8, 15))

    pieces = lay_out_recordings([_video(band), _photo(1)], [band])

    assert _heard(pieces) == [("band", 0, 6), ("band", 35.7, 4)]


def test_a_shout_does_not_cut_the_recording():
    band = _recording("band", 0, 40, (5, 7))

    pieces = lay_out_recordings([_video(band), _photo(1)], [band])

    assert _heard(pieces) == [("band", 0, 10)]


def test_photos_minutes_apart_do_not_change_the_recording_each_time():
    first, unseen = _recording("first", 0, 30), _recording("unseen", 3, 30)

    pieces = lay_out_recordings([_video(first), _photo(3), _photo(4)], [first, unseen])

    assert _heard(pieces) == [("first", 0, 14)]


def test_a_photo_hours_from_any_recording_asks_for_another():
    band = _recording("band", 0, 30)

    alone = far_from_music([_video(band), _photo(5), _photo(120)], [band])

    assert alone == [(120 * 60, 120 * 60)]


def test_a_quarter_of_the_film_may_be_heard_twice_but_no_more():
    band = _recording("band", 0, 14)
    film = [_video(band), _photo(1), _photo(2), _photo(3)]

    assert lay_out_recordings(film, [band], repeated_share=0) is None
    assert _heard(lay_out_recordings(film, [band])) == [("band", 0, 14), ("band", 0, 4)]
    assert lay_out_recordings([*film, _photo(4), _photo(5)], [band]) is None


def test_someone_talking_on_film_is_heard_but_does_not_run_on():
    speech, band = Recording("speech", 0, ()), _recording("band", 5, 30)

    pieces = lay_out_recordings([_video(speech), _photo(1)], [speech, band])

    assert _heard(pieces) == [("speech", 0, 6), ("band", 25.7, 4)]


def test_nothing_recorded_carries_nothing():
    assert lay_out_recordings([_photo(1)], []) is None


def test_the_title_and_the_ending_belong_to_the_shots_beside_them():
    shown = {"photo": (3.0, 4.0), "video": (7.0, 6.0)}

    shots = film_shots(shown, {"photo": 10, "video": 20}, {"video": 1.5}, 16.0)

    assert [(s.seconds, s.shows_from) for s in shots] == [(3, None), (4, None), (6, 1.5), (3, None)]
    assert sum(shot.seconds for shot in shots) == 16


def test_the_video_on_a_shared_screen_is_the_one_heard():
    shown = {"photo": (0.0, 5.0), "video": (0.0, 5.0)}

    shots = film_shots(shown, {"photo": 10, "video": 20}, {"video": 0.0}, 5.0)

    assert [(shot.name, shot.shows_from) for shot in shots] == [("video", 0.0)]
