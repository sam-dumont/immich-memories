"""The bar opens where the chords and the bass change, when the drums can't tell one from three."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.audio.beat_grid import attack_envelope
from immich_memories.audio.song_loop import find_loop
from immich_memories.audio.steady_beat import BeatGrid, beat_grid_of

RATE = 48_000
HOP = 512
BPM = 97.3
BEAT = 60 / BPM
FIRST = 0.21
# Four chords, each with the bass note under it.
ROUND = ((57, 60, 64, 33), (53, 57, 60, 29), (60, 64, 67, 36), (55, 59, 62, 31))
ONE_CHORD = (ROUND[0],)


def _hz(note: int) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def _song(
    kicks: tuple[float, float],
    *,
    chords: tuple[tuple[int, ...], ...] = (),
    chords_on: int = 0,
    bass_on: int | None = None,
    snare: float = 0.4,
    every_beat: bool = False,
    seconds: float = 70.0,
    seed: int = 1,
) -> np.ndarray:
    """A backbeat with kicks on one and three, or the same kick and clap on every beat.

    The chord changes once a bar, on the beat ``chords_on``, and its bass note on ``bass_on``.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    song = 0.002 * rng.standard_normal(t.size)
    beat = np.floor((t - FIRST) / BEAT)
    since = t - FIRST - beat * BEAT
    for voices, on in (
        (slice(0, 3), chords_on),
        (slice(3, 4), chords_on if bass_on is None else bass_on),
    ):
        bar = np.floor((beat - on) / 4).astype(int)
        for place, chord in enumerate(chords):
            # Struck again on every beat: only what is played says where the bar opens.
            playing = (bar % len(chords) == place) * np.exp(-2 * since)
            for note in chord[voices]:
                song += 0.05 * playing * np.sin(2 * np.pi * _hz(note) * t)
    drum = np.arange(int(0.12 * RATE)) / RATE
    kick = np.sin(2 * np.pi * 55 * drum) * np.exp(-drum * 25)
    clap = np.convolve(rng.standard_normal(drum.size) * np.exp(-drum * 40), np.ones(8) / 8, "same")
    for count in range(int((seconds - FIRST) / BEAT)):
        if every_beat:
            hit = snare * clap + kicks[0] * kick
        else:
            hit = snare * clap if count % 2 else kicks[count % 4 // 2] * kick
        at = int((FIRST + count * BEAT) * RATE)
        song[at : at + hit.size] += hit[: song.size - at]
    return song.astype(np.float32)


def _grid(song: np.ndarray) -> BeatGrid:
    return beat_grid_of(song, attack_envelope(song))


def _opens_on(song: np.ndarray) -> int:
    """The beat of the song's own bar, from 0, that the reader opens a bar on."""
    grid = _grid(song)
    return round((grid.beats[grid.downbeat] * HOP / RATE - FIRST) / BEAT) % 4


@pytest.mark.parametrize("kicks", [(0.5, 0.5), (0.5, 0.6), (0.4, 0.7)])
@pytest.mark.parametrize("chords_on", [0, 2])
def test_the_chords_say_which_half_opens_the_bar_when_the_kick_is_as_loud_on_three(
    kicks: tuple[float, float], chords_on: int
) -> None:
    assert _opens_on(_song(kicks, chords=ROUND, chords_on=chords_on)) == chords_on


@pytest.mark.parametrize(("chords_on", "bass_on"), [(0, 2), (2, 0)])
@pytest.mark.parametrize("kicks", [(0.7, 0.5), (0.5, 0.7)])
def test_chords_and_bass_that_disagree_leave_the_bar_to_the_drums(
    kicks: tuple[float, float], chords_on: int, bass_on: int
) -> None:
    song = _song(kicks, chords=ROUND, chords_on=chords_on, bass_on=bass_on)

    assert _opens_on(song) == 2 * int(np.argmax(kicks))


@pytest.mark.parametrize("chords", [(), ONE_CHORD])
@pytest.mark.parametrize("kicks", [(0.7, 0.5), (0.5, 0.7)])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_song_that_never_changes_chord_leaves_the_bar_to_the_drums(
    chords: tuple[tuple[int, ...], ...], kicks: tuple[float, float], seed: int
) -> None:
    song = _song(kicks, chords=chords, seed=seed)

    assert _opens_on(song) == 2 * int(np.argmax(kicks))


@pytest.mark.parametrize("chords_on", [0, 1, 2, 3])
def test_chords_open_the_bar_when_the_drums_play_every_beat(chords_on: int) -> None:
    song = _song((0.5, 0.5), chords=ROUND, chords_on=chords_on, every_beat=True)

    assert _opens_on(song) == chords_on


@pytest.mark.parametrize(("seed", "opening"), [(1, 3), (2, 3), (3, 1)])
def test_one_chord_leaves_the_bar_to_the_drums_on_every_beat(seed: int, opening: int) -> None:
    song = _song((0.5, 0.5), chords=ONE_CHORD, every_beat=True, seed=seed)

    assert _opens_on(song) == opening


@pytest.mark.parametrize("beat", [1, 3])
def test_chords_that_change_one_beat_off_do_not_move_the_bar_by_a_beat(beat: int) -> None:
    """Chords pushed ahead of their bar change on four: the snare knows better."""
    assert _opens_on(_song((0.7, 0.4), chords=ROUND, chords_on=beat)) in (0, 2)


def test_the_beats_are_the_same_whatever_the_chords_say(monkeypatch: pytest.MonkeyPatch) -> None:
    song = _song((0.5, 0.6), chords=ROUND)
    asked = _grid(song)
    # WHY: the reader as it was before the chords were asked.
    monkeypatch.setattr(
        "immich_memories.audio.steady_beat.bar_by_harmony", lambda *given: given[-1]
    )
    before = _grid(song)

    assert asked.downbeat != before.downbeat
    assert asked.beats.tobytes() == before.beats.tobytes()
    assert asked.clear.tobytes() == before.clear.tobytes()
    assert asked.period == before.period


def test_a_loop_starts_where_the_chord_changes_and_is_whole_bars_long() -> None:
    loop = find_loop(np.repeat(_song((0.5, 0.6), chords=ROUND)[:, None], 2, axis=1))

    bars = (loop.end - loop.start) / RATE / (4 * BEAT)
    assert bars == pytest.approx(round(bars), abs=0.005)
    into_bar = (loop.start / RATE - FIRST) / (4 * BEAT) % 1
    assert min(into_bar, 1 - into_bar) < 0.02


@pytest.mark.parametrize("kicks", [(0.1, 0.2), (0.2, 0.4)])
def test_a_song_without_a_clear_beat_keeps_its_bar_whatever_the_chords_say(
    kicks: tuple[float, float],
) -> None:
    song = _song(kicks, snare=0.0, chords=ROUND)

    assert not _grid(song).clear.any()
    assert _opens_on(song) == 2
